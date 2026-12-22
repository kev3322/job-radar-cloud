"""Saver service: reads jobs from Kafka and stores them in PostgreSQL.

    python -m jobradar_db.saver            # keeps running, waiting for new messages (Ctrl+C to stop)
    python -m jobradar_db.saver --once     # stops when there is nothing left to read

Delivery is "at least once": Kafka is told a batch was read (offsets committed) only after the batch is
saved. If the saver stops in between, the batch is read again next time, and the upsert makes saving the
same job twice harmless. A message that does not follow the contract (a "poison message") is copied to
the dead-letter topic jobs.dlq with the reason, so it never blocks the rest.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import psycopg
from confluent_kafka import Consumer, KafkaException, Message, Producer

from jobradar_db import database_url, kafka_servers
from jobradar_db.messages import TOPIC, from_message
from jobradar_db.store import MODALITIES, safe_url, save_rows

log = logging.getLogger("saver")

DLQ_TOPIC = "jobs.dlq"
GROUP_ID = "jobradar-saver"  # Kafka remembers per group how far it has read
BATCH_SIZE = 500             # green code: one transaction per batch instead of one per job
ASSIGN_TIMEOUT = 30          # seconds --once waits to join the group before giving up
KAFKA_CHECK_SECONDS = 20     # how often the heartbeat asks Kafka whether it is there
KAFKA_CHECK_TIMEOUT = 5
TEXT_FIELDS = ("job_key", "source", "title", "company", "url", "location", "study")
SKILL_FIELDS = ("matched_skills", "missing_skills")


def make_consumer(servers: str, group_id: str = GROUP_ID) -> Consumer:
    return Consumer({
        "bootstrap.servers": servers,
        "group.id": group_id,
        "client.id": "jobradar-saver",
        "auto.offset.reset": "earliest",  # a new group starts from the first message, not only new ones
        "enable.auto.commit": False,      # commit by hand, only after the database has the batch
    })


def make_dlq_producer(servers: str) -> Producer:
    return Producer({"bootstrap.servers": servers, "client.id": "jobradar-saver-dlq",
                     "acks": "all", "enable.idempotence": True})


def _text(value, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    if "\x00" in value:  # PostgreSQL rejects NUL in text: one such message would fail the whole batch
        raise ValueError(f"{field} contains a NUL character")
    return value


def _number(value, field: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value < 10**10:
        raise ValueError(f"{field} must be a number between 0 and 10^10")
    return float(value)


def parse(msg: Message) -> dict:
    """The job row from a message, checked field by field, or ValueError if it breaks the contract.

    A message is untrusted input (anyone with access to the topic can write one), so every value is
    validated here, before it can reach the database.
    """
    if msg.key() is None:
        raise ValueError("message has no key")
    try:
        data = from_message(msg.value())
    except (ValueError, TypeError, KeyError, AttributeError) as e:  # bad JSON, wrong version, not an object...
        raise ValueError(f"invalid message: {e}") from e

    row = {field: _text(data.get(field), field) for field in TEXT_FIELDS}
    if not row["job_key"] or row["job_key"].encode() != msg.key():
        raise ValueError("key does not match job_key")
    row["url"] = safe_url(row["url"])  # defense in depth: the same rule as when job-radar data is saved (F4)

    countries = data.get("countries")
    if not isinstance(countries, list):
        raise ValueError("countries must be a list")
    row["countries"] = [_text(c, "countries") for c in countries]

    row["modality"] = data.get("modality") if data.get("modality") in MODALITIES else "unknown"
    row["salary_min"] = _number(data.get("salary_min"), "salary_min")
    row["salary_max"] = _number(data.get("salary_max"), "salary_max")

    score = data.get("score")
    if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 100:
        raise ValueError("score must be an integer from 0 to 100")
    row["score"] = score
    if not isinstance(data.get("passed"), bool):
        raise ValueError("passed must be true or false")
    row["passed"] = data["passed"]
    row["posted_at"] = data["posted_at"]  # already a datetime or None (from_message)
    row["closes_on"] = data["closes_on"]  # already a date or None

    for field in SKILL_FIELDS:
        skills = data.get(field)
        if not isinstance(skills, list):
            raise ValueError(f"{field} must be a list")
        row[field] = [_text(name, field) for name in skills]
    return row


@dataclass
class BatchResult:
    saved: int = 0
    rejected: int = 0


def reject(dlq: Producer, msg: Message, reason: str, result: BatchResult, dlq_topic: str = DLQ_TOPIC) -> None:
    """Copies the message to the dead-letter topic, with the reason and where it came from."""
    result.rejected += 1
    log.warning("message at %s[%s]@%s rejected: %s", msg.topic(), msg.partition(), msg.offset(), reason)
    dlq.produce(dlq_topic, value=msg.value(), key=msg.key(),
                headers={"error": reason[:500], "source": f"{msg.topic()}:{msg.partition()}:{msg.offset()}"})


def handle_batch(conn, messages: list[Message], dlq: Producer, dlq_topic: str = DLQ_TOPIC) -> BatchResult:
    """Saves the valid messages in one transaction and sends the rest to the dead-letter topic."""
    valid: list[tuple[Message, dict]] = []
    result = BatchResult()
    for msg in messages:
        if msg.error():
            log.warning("Kafka error: %s", msg.error())
            continue
        try:
            valid.append((msg, parse(msg)))
        except ValueError as e:
            reject(dlq, msg, str(e), result, dlq_topic)

    if valid:
        try:
            save_rows(conn, [row for _, row in valid])
            result.saved += len(valid)
        except (psycopg.DataError, psycopg.IntegrityError):
            # Plan B: one bad row broke the batch transaction. Save one by one, so only that row is rejected.
            # Other errors (database down...) are not caught: the batch is not committed and is read again.
            for msg, row in valid:
                try:
                    save_rows(conn, [row])
                    result.saved += 1
                except (psycopg.DataError, psycopg.IntegrityError) as e:
                    reject(dlq, msg, f"database rejected it: {e}", result, dlq_topic)
    dlq.flush(30)  # the rejected copies must be stored before the batch is marked as read
    return result


def run(consumer: Consumer, conn, dlq: Producer, topic: str = TOPIC, dlq_topic: str = DLQ_TOPIC,
        once: bool = False, idle_seconds: float = 5,
        should_stop: Callable[[], bool] = lambda: False,
        heartbeat: Callable[[], None] = lambda: None) -> BatchResult:
    """Reads batches until stopped (or, with once=True, until nothing new arrives for idle_seconds).

    Joining the group takes a few seconds; "nothing new" only counts once Kafka has assigned the topic's
    partitions to this saver (or after ASSIGN_TIMEOUT, if it never does).
    """
    total = BatchResult()
    assigned = {"done": False}
    consumer.subscribe([topic], on_assign=lambda c, partitions: assigned.update(done=True))
    started = time.monotonic()
    try:
        while not should_stop():
            heartbeat()  # "still alive": the container's healthcheck reads it
            messages = consumer.consume(BATCH_SIZE, timeout=idle_seconds if once else 1)
            if not messages:
                if once and (assigned["done"] or time.monotonic() - started > ASSIGN_TIMEOUT):
                    break
                continue
            res = handle_batch(conn, messages, dlq, dlq_topic)
            consumer.commit(asynchronous=False)  # only now: the batch is safe in PostgreSQL
            total.saved += res.saved
            total.rejected += res.rejected
            log.info("batch: %d saved, %d rejected", res.saved, res.rejected)
    finally:
        consumer.close()  # leaves the group cleanly, so another saver can take over at once
    return total


def write_heartbeat(path: Path) -> None:
    path.write_text(str(time.time()), encoding="ascii")


class Heartbeat:
    """Writes the heartbeat file only while Kafka answers.

    With Kafka down, consume() just returns nothing, exactly like a quiet topic: the loop keeps turning while
    nothing can be saved. So the loop alone does not prove the saver works; Kafka has to answer too.
    """

    def __init__(self, path: Path, consumer: Consumer, topic: str):
        self.path, self.consumer, self.topic = path, consumer, topic
        self.answers = True
        self.checked_at: float | None = None

    def __call__(self) -> None:
        now = time.monotonic()
        if self.checked_at is None or now - self.checked_at >= KAFKA_CHECK_SECONDS:
            self.checked_at = now
            answers = self._kafka_answers()
            if answers != self.answers:  # log the change, not every check
                log.warning("Kafka answers again" if answers else "Kafka does not answer: nothing can be saved")
            self.answers = answers
        if self.answers:
            write_heartbeat(self.path)

    def _kafka_answers(self) -> bool:
        try:
            self.consumer.list_topics(self.topic, timeout=KAFKA_CHECK_TIMEOUT)
        except KafkaException:
            return False
        return True


def heartbeat_is_fresh(path: Path, max_age: float = 60) -> bool:
    """For the container healthcheck: did the loop run, with Kafka answering, in the last max_age seconds?"""
    try:
        return time.time() - float(path.read_text(encoding="ascii")) < max_age
    except (OSError, ValueError):
        return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Read jobs from Kafka and save them in PostgreSQL.")
    ap.add_argument("--bootstrap-servers", default=kafka_servers(),
                    help="default: $KAFKA_BOOTSTRAP_SERVERS or the local Docker one")
    ap.add_argument("--database-url", default=database_url(), help="default: $DATABASE_URL or the local Docker one")
    ap.add_argument("--topic", default=TOPIC)
    ap.add_argument("--dlq-topic", default=DLQ_TOPIC, help="where rejected messages go")
    ap.add_argument("--group", default=GROUP_ID, help="consumer group (Kafka remembers its position)")
    ap.add_argument("--once", action="store_true", help="stop when there are no new messages")
    ap.add_argument("--idle-seconds", type=float, default=5, help="with --once: how long 'no new messages' lasts")
    ap.add_argument("--heartbeat-file", type=Path,
                    help="file touched on every loop while Kafka answers (container healthcheck)")
    ap.add_argument("--check-heartbeat", type=Path, metavar="FILE",
                    help="only check that FILE is fresh, exit 0 or 1 (used by the healthcheck)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    if args.check_heartbeat:
        return 0 if heartbeat_is_fresh(args.check_heartbeat) else 1
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    stop = {"now": False}

    def request_stop(signum, frame) -> None:  # Ctrl+C or `docker stop`: finish the current batch, then exit
        stop["now"] = True

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)

    consumer = make_consumer(args.bootstrap_servers, args.group)
    with psycopg.connect(args.database_url) as conn:
        print(f"Reading {args.topic!r} as group {args.group!r}...", file=sys.stderr)
        res = run(consumer, conn, make_dlq_producer(args.bootstrap_servers), args.topic, args.dlq_topic,
                  once=args.once, idle_seconds=args.idle_seconds, should_stop=lambda: stop["now"],
                  heartbeat=Heartbeat(args.heartbeat_file, consumer, args.topic) if args.heartbeat_file
                  else lambda: None)
    print(f"{res.saved} jobs saved, {res.rejected} messages sent to {args.dlq_topic!r}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
