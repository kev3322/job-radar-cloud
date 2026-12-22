"""The saver service: validating messages, saving batches, the dead-letter topic and the read loop.

Unit tests use fake Kafka objects; the database tests use this test's throwaway schema; the last test
runs the whole chain (collector -> Kafka -> saver -> PostgreSQL) through throwaway topics.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime

import psycopg
import pytest
from confluent_kafka import Consumer, KafkaException

from factories import make_job
from jobradar_db import collector, kafka_servers, saver
from jobradar_db.messages import to_message
from jobradar_db.search import SearchResult


class FakeMessage:
    """Stands in for confluent_kafka.Message."""

    def __init__(self, key: bytes | None, value: bytes | None, offset: int = 0, error=None):
        self._key, self._value, self._offset, self._error = key, value, offset, error

    def key(self):
        return self._key

    def value(self):
        return self._value

    def error(self):
        return self._error

    def topic(self):
        return "jobs.raw"

    def partition(self):
        return 0

    def offset(self):
        return self._offset


class FakeDLQ:
    """Stands in for the dead-letter producer: records what was rejected."""

    def __init__(self):
        self.messages, self.flushed = [], False

    def produce(self, topic, value, key, headers):
        self.messages.append((topic, key, value, headers))

    def flush(self, timeout):
        self.flushed = True
        return 0


def good(id_: str = "1", **kw) -> FakeMessage:
    key, value = to_message(make_job(id_, **kw), passed=True, fx_to_usd={})
    return FakeMessage(key, value)


def edited(**changes) -> FakeMessage:
    """A valid message with some JSON fields replaced (or removed, with the value REMOVE)."""
    msg = good()
    data = json.loads(msg.value())
    for field, value in changes.items():
        if value is REMOVE:
            del data[field]
        else:
            data[field] = value
    return FakeMessage(msg.key(), json.dumps(data).encode())


REMOVE = object()


# ---------- Validation (parse) ----------

def test_parse_accepts_a_collector_message():
    row = saver.parse(good("9", posted_at=datetime(2026, 12, 1, tzinfo=UTC)))
    assert row["job_key"] == "getonbrd:9"
    assert row["posted_at"] == datetime(2026, 12, 1, tzinfo=UTC)
    assert row["matched_skills"] == ["Python", "SQL"]


def test_parse_cleans_url_and_modality():
    row = saver.parse(edited(url="javascript:alert(1)", modality="moon"))
    assert row["url"] == "" and row["modality"] == "unknown"


@pytest.mark.parametrize(("msg", "reason"), [
    (FakeMessage(None, b'{"title": "Backend Engineer"}'), "no key"),       # the hand-written test message
    (FakeMessage(b"k", b"not json"), "invalid message"),
    (FakeMessage(b"k", None), "invalid message"),
    (FakeMessage(b"k", b"[1, 2]"), "invalid message"),                     # JSON, but not an object
    (FakeMessage(b"k", b'{"v": 2}'), "invalid message"),                   # unknown contract version
    (FakeMessage(b"k", b'{"v": 1}'), "invalid message"),                   # no posted_at
    (FakeMessage(b"other:1", good().value()), "key does not match"),
    (edited(job_key=""), "key does not match"),
    (edited(title=None), "title must be text"),
    (edited(title="a\x00b"), "NUL"),                                       # F2 again, now through Kafka
    (edited(countries="Peru"), "countries must be a list"),
    (edited(countries=[1]), "countries must be text"),
    (edited(salary_min="1000"), "salary_min must be a number"),
    (edited(salary_max=-1), "salary_max must be a number"),
    (edited(salary_min=True), "salary_min must be a number"),
    (edited(salary_max=10**12), "salary_max must be a number"),
    (edited(score=101), "score must be"),
    (edited(score=True), "score must be"),
    (edited(score=5.5), "score must be"),
    (edited(passed="yes"), "passed must be"),
    (edited(missing_skills=REMOVE), "missing_skills must be a list"),
    (edited(matched_skills=[None]), "matched_skills must be text"),
])
def test_parse_rejects_messages_that_break_the_contract(msg, reason):
    with pytest.raises(ValueError, match=reason):
        saver.parse(msg)


def test_parse_accepts_missing_salary():
    assert saver.parse(edited(salary_min=None, salary_max=2500))["salary_max"] == 2500.0


# ---------- One batch, against the test database ----------

def count(conn, table: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608 (fixed table names)


def test_batch_saves_good_messages_and_rejects_poison(conn):
    dlq = FakeDLQ()
    poison = FakeMessage(None, b'{"title": "QA Engineer"}', offset=1)
    res = saver.handle_batch(conn, [good("1"), poison, good("2")], dlq, "dlq")
    assert res == saver.BatchResult(saved=2, rejected=1)
    assert count(conn, "jobs") == 2
    topic, key, value, headers = dlq.messages[0]
    assert (topic, key, value) == ("dlq", None, b'{"title": "QA Engineer"}')  # the original, untouched
    assert headers == {"error": "message has no key", "source": "jobs.raw:0:1"}
    assert dlq.flushed


def test_batch_is_idempotent(conn):
    """At-least-once delivery: the same batch read twice must not duplicate anything."""
    batch = [good("1"), good("2")]
    saver.handle_batch(conn, batch, FakeDLQ())
    saver.handle_batch(conn, batch, FakeDLQ())
    assert count(conn, "jobs") == 2 and count(conn, "job_skills") == 6


def test_batch_skips_kafka_errors(conn):
    res = saver.handle_batch(conn, [FakeMessage(None, None, error="broker hiccup"), good()], FakeDLQ())
    assert res == saver.BatchResult(saved=1, rejected=0)


def test_batch_falls_back_to_one_by_one_when_the_database_rejects_a_row(conn, monkeypatch):
    real_save = saver.save_rows

    def picky_save(c, rows):
        if any(r["title"] == "Bad Row" for r in rows):
            raise psycopg.errors.CheckViolation("rejected by a constraint")
        return real_save(c, rows)

    monkeypatch.setattr(saver, "save_rows", picky_save)
    dlq = FakeDLQ()
    res = saver.handle_batch(conn, [good("1"), good("2", title="Bad Row"), good("3")], dlq)
    assert res == saver.BatchResult(saved=2, rejected=1)
    assert count(conn, "jobs") == 2
    assert dlq.messages[0][1] == b"getonbrd:2"
    assert dlq.messages[0][3]["error"].startswith("database rejected it")


def test_batch_with_the_database_down_is_not_swallowed(conn, monkeypatch):
    """A database outage must stop the saver: the batch stays unread in Kafka and is retried later."""
    def down(c, rows):
        raise psycopg.OperationalError("connection lost")

    monkeypatch.setattr(saver, "save_rows", down)
    with pytest.raises(psycopg.OperationalError):
        saver.handle_batch(conn, [good()], FakeDLQ())


# ---------- The read loop, with a fake consumer ----------

class FakeConsumer:
    def __init__(self, batches, assigns=True):
        self.batches, self.events, self.assigns = list(batches), [], assigns
        self.down = False

    def subscribe(self, topics, on_assign):
        self.events.append(("subscribe", topics))
        if self.assigns:
            on_assign(self, [])

    def consume(self, num_messages, timeout):
        self.events.append("consume")
        return self.batches.pop(0) if self.batches else []

    def commit(self, asynchronous):
        self.events.append("commit")

    def close(self):
        self.events.append("close")

    def list_topics(self, topic, timeout):
        self.events.append("list_topics")
        if self.down:
            raise KafkaException("broker down")


def test_run_commits_only_after_each_saved_batch(conn):
    consumer = FakeConsumer([[good("1")], [good("2"), FakeMessage(None, b"x")]])
    res = saver.run(consumer, conn, FakeDLQ(), "jobs.raw", once=True)
    assert res == saver.BatchResult(saved=2, rejected=1)
    assert consumer.events == [("subscribe", ["jobs.raw"]), "consume", "commit", "consume", "commit",
                               "consume", "close"]


def test_run_does_not_commit_a_batch_that_failed(conn, monkeypatch):
    def down(c, rows):
        raise psycopg.OperationalError("connection lost")

    monkeypatch.setattr(saver, "save_rows", down)
    consumer = FakeConsumer([[good()]])
    with pytest.raises(psycopg.OperationalError):
        saver.run(consumer, conn, FakeDLQ(), once=True)
    assert "commit" not in consumer.events and consumer.events[-1] == "close"


def test_run_once_waits_for_the_group_to_be_assigned(conn, monkeypatch):
    """Empty answers while joining the group do not end a --once run; the timeout does, if it never joins."""
    clock = iter([0, 10, 31])
    monkeypatch.setattr(saver.time, "monotonic", lambda: next(clock))
    consumer = FakeConsumer([[], []], assigns=False)
    saver.run(consumer, conn, FakeDLQ(), once=True)
    assert consumer.events.count("consume") == 2


def test_run_keeps_waiting_until_asked_to_stop(conn):
    consumer = FakeConsumer([[], [good()], []])
    calls = iter([False, False, False, True])
    res = saver.run(consumer, conn, FakeDLQ(), should_stop=lambda: next(calls))
    assert res.saved == 1 and consumer.events.count("consume") == 3


def test_main_stops_cleanly_on_ctrl_c(test_db_url, monkeypatch, capsys):
    """Ctrl+C or `docker stop` sets a flag: the current batch finishes and the saver exits with 0."""
    consumer = FakeConsumer([[good()]])
    monkeypatch.setattr(saver, "make_consumer", lambda servers, group: consumer)
    monkeypatch.setattr(saver, "make_dlq_producer", lambda servers: FakeDLQ())
    monkeypatch.setattr(saver.signal, "signal", lambda signum, handler: handler(signum, None))  # "press" it
    assert saver.main([]) == 0
    assert "0 jobs saved" in capsys.readouterr().out
    assert consumer.events[-1] == "close"


def test_consumer_settings_commit_by_hand():
    consumer = saver.make_consumer("127.0.0.1:1", "g")  # creating it needs no running broker
    consumer.close()
    assert saver.make_dlq_producer("127.0.0.1:1") is not None


# ---------- The whole chain, with real Kafka and PostgreSQL ----------

def test_collector_to_saver_end_to_end(test_db_url, new_topic, monkeypatch, capsys):
    topic, dlq_topic, group = new_topic(), new_topic(), f"test-{uuid.uuid4().hex[:8]}"
    jobs = [make_job("1"), make_job("2", title="QA Tester")]
    monkeypatch.setattr(collector, "find_jobs", lambda c, p: SearchResult(jobs, {"getonbrd:1"}, {}))
    assert collector.main(["--topic", topic]) == 0

    bad = collector.make_producer(kafka_servers())  # a hand-written message, like the one in lesson 6.1
    bad.produce(topic, value=b'{"title": "Backend Engineer"}')
    bad.flush(10)

    args = ["--topic", topic, "--dlq-topic", dlq_topic, "--group", group, "--once", "--idle-seconds", "1"]
    assert saver.main(args) == 0
    assert "2 jobs saved, 1 messages sent to" in capsys.readouterr().out
    assert test_db_url.execute("SELECT job_key, passed_filters FROM jobs ORDER BY job_key").fetchall() == [
        ("getonbrd:1", True), ("getonbrd:2", False)]

    assert saver.main(args) == 0  # same group again: Kafka remembers where it stopped, nothing new to read
    assert "0 jobs saved" in capsys.readouterr().out

    reader = Consumer({"bootstrap.servers": kafka_servers(), "group.id": f"dlq-{group}",
                       "auto.offset.reset": "earliest"})
    reader.subscribe([dlq_topic])
    try:
        polled = (reader.poll(1) for _ in range(30))  # at most ~30 s, never hangs
        msg = next(m for m in polled if m is not None and m.error() is None)
    finally:
        reader.close()
    assert msg.value() == b'{"title": "Backend Engineer"}'
    assert dict(msg.headers())["error"] == b"message has no key"


def test_batch_of_only_poison_touches_no_table(conn):
    dlq = FakeDLQ()
    assert saver.handle_batch(conn, [FakeMessage(None, b"x")], dlq) == saver.BatchResult(saved=0, rejected=1)
    assert count(conn, "jobs") == 0 and dlq.flushed


# ---------- Heartbeat (container healthcheck) ----------

def test_heartbeat_is_written_on_every_loop(conn, tmp_path):
    beats = []
    saver.run(FakeConsumer([[good()]]), conn, FakeDLQ(), once=True, heartbeat=lambda: beats.append(1))
    assert len(beats) == 2  # one per consume call


def test_heartbeat_check(tmp_path, monkeypatch):
    beat = tmp_path / "beat"
    assert saver.main(["--check-heartbeat", str(beat)]) == 1        # no file yet
    saver.write_heartbeat(beat)
    assert saver.main(["--check-heartbeat", str(beat)]) == 0        # fresh
    monkeypatch.setattr(saver.time, "time", lambda: 10**10)
    assert saver.main(["--check-heartbeat", str(beat)]) == 1        # stale: the loop is stuck
    beat.write_text("garbage", encoding="ascii")
    assert saver.heartbeat_is_fresh(beat) is False


def test_main_writes_the_heartbeat_file(test_db_url, tmp_path, monkeypatch):
    beat = tmp_path / "beat"
    monkeypatch.setattr(saver, "make_consumer", lambda servers, group: FakeConsumer([]))
    monkeypatch.setattr(saver, "make_dlq_producer", lambda servers: FakeDLQ())
    assert saver.main(["--once", "--heartbeat-file", str(beat)]) == 0
    assert saver.heartbeat_is_fresh(beat)


def test_heartbeat_stops_while_kafka_is_down_and_comes_back(tmp_path, monkeypatch, caplog):
    """Regression: Kafka was off for 5 days while the saver container still said "healthy"."""
    clock = {"now": 0.0}
    monkeypatch.setattr(saver.time, "monotonic", lambda: clock["now"])
    consumer, path = FakeConsumer([]), tmp_path / "beat"
    beat = saver.Heartbeat(path, consumer, "jobs.raw")

    def beats_after(seconds: float) -> bool:
        path.unlink(missing_ok=True)
        clock["now"] += seconds
        beat()
        return path.exists()

    assert beats_after(0)
    assert beats_after(1) and consumer.events.count("list_topics") == 1  # Kafka is not asked on every loop
    consumer.down = True
    assert not beats_after(saver.KAFKA_CHECK_SECONDS)
    assert not beats_after(1)
    assert not beats_after(saver.KAFKA_CHECK_SECONDS)
    consumer.down = False
    assert beats_after(saver.KAFKA_CHECK_SECONDS)
    assert [r.message for r in caplog.records] == ["Kafka does not answer: nothing can be saved", "Kafka answers again"]


def test_heartbeat_notices_a_real_broker_that_is_not_there(tmp_path, monkeypatch):
    monkeypatch.setattr(saver, "KAFKA_CHECK_TIMEOUT", 1)
    consumer = saver.make_consumer("127.0.0.1:1", "g")
    try:
        saver.Heartbeat(tmp_path / "beat", consumer, "jobs.raw")()
    finally:
        consumer.close()
    assert not (tmp_path / "beat").exists()


# ---------- Security: a message is untrusted input ----------

def test_sql_injection_in_a_message_is_stored_as_plain_text(conn):
    payload = "x'); DROP TABLE jobs; --"
    res = saver.handle_batch(conn, [good("1", title=payload, company="' OR '1'='1",
                                         matched_skills=["Python'; DELETE FROM skills; --"])], FakeDLQ())
    assert res.saved == 1
    assert conn.execute("SELECT title, company FROM jobs").fetchone() == (payload, "' OR '1'='1")
    # nothing deleted or dropped: every value is a bound query parameter, stored literally
    assert sorted(r[0] for r in conn.execute("SELECT name FROM skills")) == ["AWS", "Python'; DELETE FROM skills; --"]


def test_script_in_a_message_is_kept_as_data_and_its_link_dropped(conn):
    saver.handle_batch(conn, [edited(title="<script>alert(1)</script>", url="data:text/html,<script>x</script>")],
                       FakeDLQ())
    assert conn.execute("SELECT title, url FROM jobs").fetchone() == ("<script>alert(1)</script>", "")


# ---------- Degree and deadline ----------

def test_degree_and_deadline_travel_in_the_message():
    row = saver.parse(good(study="Titulado en Contabilidad", closes_on=date(2026, 12, 31)))
    assert (row["study"], row["closes_on"]) == ("Titulado en Contabilidad", date(2026, 12, 31))


def test_messages_written_before_those_fields_are_still_read():
    row = saver.parse(edited(study=REMOVE, closes_on=REMOVE))
    assert (row["study"], row["closes_on"]) == ("", None)


@pytest.mark.parametrize("changes", [{"closes_on": "soon"}, {"closes_on": 5}, {"study": ["x"]}, {"study": "a\x00b"}])
def test_bad_degree_or_deadline_is_rejected(changes):
    with pytest.raises(ValueError):
        saver.parse(edited(**changes))
