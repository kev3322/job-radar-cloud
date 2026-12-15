"""Collector service: finds jobs with job-radar and publishes one message per job to Kafka.

    python -m jobradar_db.collector --config config.yaml --profile profile.yaml

It does not touch the database: the saver service reads the messages and stores them. If the saver is
down, the messages wait in Kafka and nothing is lost.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Iterable
from dataclasses import dataclass

from confluent_kafka import KafkaException, Producer

from jobradar_db import kafka_servers
from jobradar_db.messages import TOPIC, to_message
from jobradar_db.search import find_jobs

log = logging.getLogger("collector")


PRODUCER_SETTINGS = {
    "client.id": "jobradar-collector",
    "acks": "all",                 # Kafka confirms only once the message is safely stored
    "enable.idempotence": True,    # a retry after a network error never writes the message twice
    "compression.type": "zstd",    # green code: JSON compresses well, less network and disk
    "linger.ms": 50,               # wait up to 50 ms to send messages in batches instead of one by one
    "message.timeout.ms": 30_000,  # give up on a message after 30 s instead of the default 5 min
}


def make_producer(servers: str) -> Producer:
    return Producer({"bootstrap.servers": servers, **PRODUCER_SETTINGS})


@dataclass
class PublishResult:
    sent: int = 0
    failed: int = 0


def topic_exists(producer: Producer, topic: str, timeout: float = 10) -> bool:
    """Fails fast with a clear message instead of retrying for 30 s per message (topics are not auto-created)."""
    try:
        meta = producer.list_topics(topic, timeout=timeout)
    except KafkaException as e:
        log.error("Kafka not reachable: %s", e)
        return False
    found = meta.topics.get(topic)
    return found is not None and found.error is None


def publish(producer: Producer, topic: str, messages: Iterable[tuple[bytes, bytes]],
            flush_timeout: float = 60) -> PublishResult:
    """Sends every (key, value) and waits until Kafka confirms or rejects each one."""
    result = PublishResult()

    def on_delivery(err, msg) -> None:
        if err is None:
            result.sent += 1
        else:
            result.failed += 1
            log.warning("message %s not delivered: %s", msg.key(), err)

    for key, value in messages:
        while True:
            try:
                producer.produce(topic, value=value, key=key, on_delivery=on_delivery)
                break
            except BufferError:        # local send queue full: let it drain, then try again
                producer.poll(1)
        producer.poll(0)               # runs the delivery callbacks of messages already confirmed

    result.failed += producer.flush(flush_timeout)  # messages still unconfirmed after the timeout
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Find jobs with job-radar and publish them to Kafka.")
    ap.add_argument("--config", default="config.yaml", help="job-radar config.yaml (filters, sources)")
    ap.add_argument("--profile", default="profile.yaml", help="job-radar profile.yaml (skills)")
    ap.add_argument("--bootstrap-servers", default=kafka_servers(),
                    help="default: $KAFKA_BOOTSTRAP_SERVERS or the local Docker one")
    ap.add_argument("--topic", default=TOPIC)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    producer = make_producer(args.bootstrap_servers)
    if not topic_exists(producer, args.topic):
        print(f"Topic {args.topic!r} not found on {args.bootstrap_servers}: is Kafka running, "
              "and was the topic created?", file=sys.stderr)
        return 2

    print("Searching jobs (this can take a minute)...", file=sys.stderr)
    found = find_jobs(args.config, args.profile)
    messages = (to_message(j, j.key in found.passed_keys, found.fx_to_usd) for j in found.jobs)
    res = publish(producer, args.topic, messages)
    print(f"Found {len(found.jobs)} jobs ({len(found.passed_keys)} pass the filters): "
          f"{res.sent} published to {args.topic!r}, {res.failed} failed.")
    return 0 if res.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
