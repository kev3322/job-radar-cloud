"""The collector service and the jobs.raw message contract.

Most tests use a fake producer (no Kafka needed). The last one sends and reads real messages: it needs
Kafka running (`docker compose up -d`) and is skipped without it, unless REQUIRE_KAFKA is set (as in CI).
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from confluent_kafka import Consumer, KafkaException
from confluent_kafka.admin import AdminClient, NewTopic

from factories import make_job
from jobradar_db import collector, kafka_servers
from jobradar_db.messages import SCHEMA_VERSION, from_message, to_message
from jobradar_db.search import SearchResult

ROOT = Path(__file__).resolve().parent.parent
ARGS = ["--config", str(ROOT / "config.yaml"), "--profile", str(ROOT / "profile.yaml")]


# ---------- Message contract ----------

def test_message_key_is_the_job_key():
    key, _ = to_message(make_job("7"), passed=True, fx_to_usd={})
    assert key == b"getonbrd:7"


def test_message_has_database_ready_values():
    job = make_job("1", url="javascript:alert(1)", score=250, modality="moon", salary_min=1000,
                   salary_currency="USD", salary_period="month",
                   posted_at=datetime(2026, 12, 1, 9, 30, tzinfo=UTC),
                   matched_skills=["Python", "Python", ""], missing_skills=["AWS"])
    data = json.loads(to_message(job, passed=False, fx_to_usd={})[1])
    assert data["v"] == SCHEMA_VERSION
    assert data["url"] == ""                  # unsafe link dropped (F4), same as the database
    assert data["score"] == 100               # clamped to 0-100
    assert data["modality"] == "unknown"
    assert data["salary_min"] == 1000.0
    assert data["passed"] is False
    assert data["posted_at"] == "2026-12-01T09:30:00+00:00"
    assert data["matched_skills"] == ["Python"]  # unique, no blanks
    assert data["missing_skills"] == ["AWS"]


def test_message_round_trip():
    job = make_job("2", posted_at=datetime(2026, 12, 1, tzinfo=UTC))
    data = from_message(to_message(job, passed=True, fx_to_usd={})[1])
    assert data["job_key"] == "getonbrd:2"
    assert data["posted_at"] == datetime(2026, 12, 1, tzinfo=UTC)
    assert from_message(to_message(make_job("3"), True, {})[1])["posted_at"] is None


def test_message_with_unknown_version_is_rejected():
    with pytest.raises(ValueError, match="unsupported message version"):
        from_message(b'{"v": 999}')


# ---------- Publishing, with a fake producer ----------

class FakeProducer:
    """Stands in for confluent_kafka.Producer: records messages and reports their delivery."""

    def __init__(self, fail_keys=(), full_once=False, unconfirmed=0, topics=("jobs.raw",)):
        self.sent, self.pending = [], []
        self.fail_keys, self.full_once, self.unconfirmed, self.topics = set(fail_keys), full_once, unconfirmed, topics

    def produce(self, topic, value, key, on_delivery):
        if self.full_once:
            self.full_once = False
            raise BufferError("queue full")
        self.sent.append((topic, key, value))
        err = "broker said no" if key in self.fail_keys else None
        self.pending.append((on_delivery, err, SimpleNamespace(key=lambda: key)))

    def poll(self, timeout):
        while self.pending:
            callback, err, msg = self.pending.pop(0)
            callback(err, msg)

    def flush(self, timeout):
        self.poll(0)
        return self.unconfirmed

    def list_topics(self, topic, timeout):
        if self.topics is None:
            raise KafkaException("broker unreachable")
        found = {topic: SimpleNamespace(error=None)} if topic in self.topics else {}
        return SimpleNamespace(topics=found)


MESSAGES = [(b"a:1", b"{}"), (b"a:2", b"{}"), (b"a:3", b"{}")]


def test_publish_counts_confirmed_messages():
    producer = FakeProducer()
    assert collector.publish(producer, "jobs.raw", MESSAGES) == collector.PublishResult(sent=3, failed=0)
    assert [key for _, key, _ in producer.sent] == [b"a:1", b"a:2", b"a:3"]


def test_publish_counts_rejected_and_unconfirmed_messages():
    producer = FakeProducer(fail_keys={b"a:2"}, unconfirmed=1)
    assert collector.publish(producer, "jobs.raw", MESSAGES) == collector.PublishResult(sent=2, failed=2)


def test_publish_waits_when_the_local_queue_is_full():
    producer = FakeProducer(full_once=True)
    assert collector.publish(producer, "jobs.raw", MESSAGES).sent == 3  # no message lost


@pytest.mark.parametrize(("topics", "expected"), [(("jobs.raw",), True), ((), False), (None, False)])
def test_topic_exists(topics, expected):
    assert collector.topic_exists(FakeProducer(topics=topics), "jobs.raw") is expected


def test_producer_is_safe_and_compressed():
    settings = collector.PRODUCER_SETTINGS
    assert settings["acks"] == "all" and settings["enable.idempotence"] is True  # no lost or doubled messages
    assert settings["compression.type"] == "zstd"
    assert collector.make_producer("127.0.0.1:1") is not None  # creating it needs no running broker


# ---------- The command, end to end with fakes ----------

@pytest.fixture
def fake_search(monkeypatch):
    jobs = [make_job("1"), make_job("2")]
    monkeypatch.setattr(collector, "find_jobs", lambda c, p: SearchResult(jobs, {"getonbrd:1"}, {}))


def test_main_publishes_every_job(fake_search, monkeypatch, capsys):
    producer = FakeProducer()
    monkeypatch.setattr(collector, "make_producer", lambda servers: producer)
    assert collector.main(ARGS) == 0
    assert "2 published to 'jobs.raw', 0 failed" in capsys.readouterr().out
    passed = {json.loads(v)["job_key"]: json.loads(v)["passed"] for _, _, v in producer.sent}
    assert passed == {"getonbrd:1": True, "getonbrd:2": False}


def test_main_fails_when_a_message_is_lost(fake_search, monkeypatch):
    monkeypatch.setattr(collector, "make_producer", lambda servers: FakeProducer(fail_keys={b"getonbrd:2"}))
    assert collector.main(ARGS) == 1


def test_main_stops_before_searching_if_the_topic_is_missing(monkeypatch, capsys):
    monkeypatch.setattr(collector, "make_producer", lambda servers: FakeProducer(topics=()))
    monkeypatch.setattr(collector, "find_jobs", lambda c, p: pytest.fail("searched without a topic"))
    assert collector.main([*ARGS, "--topic", "nope"]) == 2
    assert "Topic 'nope' not found" in capsys.readouterr().err


# ---------- Real Kafka ----------

@pytest.fixture
def kafka_topic():
    """A throwaway topic on the local Kafka, deleted afterwards."""
    admin = AdminClient({"bootstrap.servers": kafka_servers()})
    try:
        admin.list_topics(timeout=3)
    except KafkaException as e:
        if os.environ.get("REQUIRE_KAFKA"):  # set in CI: a green run must mean this test really ran
            raise
        pytest.skip(f"Kafka not available ({e}): run `docker compose up -d`")
    name = f"test.{uuid.uuid4().hex[:12]}"
    admin.create_topics([NewTopic(name, num_partitions=1, replication_factor=1)])[name].result(timeout=10)
    yield name
    admin.delete_topics([name])[name].result(timeout=10)


def test_real_kafka_round_trip(kafka_topic, fake_search, capsys):
    assert collector.main([*ARGS, "--topic", kafka_topic]) == 0
    assert "2 published" in capsys.readouterr().out

    consumer = Consumer({"bootstrap.servers": kafka_servers(), "group.id": f"test-{uuid.uuid4().hex[:8]}",
                         "auto.offset.reset": "earliest"})
    consumer.subscribe([kafka_topic])
    received = {}
    try:
        for _ in range(30):
            msg = consumer.poll(1)
            if msg is not None and msg.error() is None:
                received[msg.key()] = from_message(msg.value())
            if len(received) == 2:
                break
    finally:
        consumer.close()
    assert set(received) == {b"getonbrd:1", b"getonbrd:2"}
    assert received[b"getonbrd:1"]["passed"] is True
