from types import SimpleNamespace
from uuid import uuid4

import pytest
from confluent_kafka import TopicPartition

from app import telemetry_adapter
from app.telemetry_adapter import REJECTS, SOURCE, TARGET, assign_offsets, process_batch


class FakeConsumer:
    def __init__(self, committed=None, watermarks=(0, 50)):
        self.committed_offsets = committed or {}
        self.watermarks = watermarks
        self.assigned = None
        self.commits = []

    def committed(self, partitions, timeout):
        return [
            TopicPartition(p.topic, p.partition, self.committed_offsets.get(p.partition, -1001)) for p in partitions
        ]

    def get_watermark_offsets(self, partition, timeout):
        return self.watermarks

    def assign(self, partitions):
        self.assigned = {p.partition: p.offset for p in partitions}

    def commit(self, offsets, asynchronous):
        assert not asynchronous
        self.commits.append({(p.topic, p.partition): p.offset for p in offsets})
        return [SimpleNamespace(error=None) for _ in offsets]


def partitions(*numbers):
    return [TopicPartition(SOURCE, number) for number in numbers]


def test_a_new_group_starts_at_the_end_and_commits_it():
    consumer = FakeConsumer(committed={1: 7})
    assign_offsets(consumer, partitions(0, 1))
    assert consumer.assigned == {0: 50, 1: 7}
    assert consumer.commits == [{(SOURCE, 0): 50}]


class Message:
    def __init__(self, partition, offset, valid=True):
        self._partition, self._offset, self.valid = partition, offset, valid

    def error(self):
        return None

    def topic(self):
        return SOURCE

    def partition(self):
        return self._partition

    def offset(self):
        return self._offset


def test_phone_and_cloud_points_get_the_same_canonical_patient_without_a_journal():
    patient, receipt = uuid4(), uuid4()
    catalog = SimpleNamespace(scope_id=uuid4(), dataset=uuid4())
    raw = f"heart-rate,device-id-reference=Patient/{patient} value=70"
    proof = f'ingestion_record_id="{receipt}",ingestion_output_sha256="{"a" * 64}"'

    def translate(offset, line, key):
        msg = Message(0, offset)
        msg.value = lambda: f"{line} 1735689600000000000".encode()
        msg.key = lambda: str(key).encode()
        [(_, event)] = telemetry_adapter.translate(msg, catalog, "generation")
        return event

    phone = translate(1, f"{raw},{proof}", receipt)
    replay = translate(2, f"{raw},{proof}", receipt)
    cloud = translate(3, raw, patient)
    assert phone["patient_id"] == cloud["patient_id"] == str(patient)
    assert phone["tags"]["device-id"] == cloud["tags"]["device-id"] == str(patient)
    assert phone["delivery_id"] == replay["delivery_id"]
    assert phone["receipt_id"] == str(receipt) and cloud["receipt_id"] is None

    with pytest.raises(ValueError, match="patient tags"):
        translate(4, f"heart-rate,device-id-reference=Patient/{patient},device-id={uuid4()} value=70", patient)


def test_a_batch_publishes_once_per_topic_and_commits_the_next_offsets(monkeypatch):
    published = []

    def translate(message, catalog, generation):
        if not message.valid:
            raise ValueError("bad line")
        return [(f"key-{message.offset()}", {"offset": message.offset()})]

    monkeypatch.setattr(telemetry_adapter, "translate", translate)
    monkeypatch.setattr(telemetry_adapter, "publish", lambda producer, topic, items: published.append((topic, items)))
    consumer = FakeConsumer()
    batch = [Message(0, 4), Message(0, 5, valid=False), Message(2, 9), Message(0, 6)]
    process_batch(batch, None, "generation", None, consumer)
    assert [topic for topic, _ in published] == [REJECTS, TARGET]
    assert [key for key, _ in published[1][1]] == ["key-4", "key-9", "key-6"]
    assert published[0][1][0][0] == "generation:0:5"
    assert consumer.commits == [{(SOURCE, 0): 7, (SOURCE, 2): 10}]


def test_a_failed_publish_commits_nothing(monkeypatch):
    def fail(producer, topic, items):
        raise TimeoutError("Typed Kafka delivery was not acknowledged")

    monkeypatch.setattr(telemetry_adapter, "translate", lambda message, catalog, generation: [("k", {})])
    monkeypatch.setattr(telemetry_adapter, "publish", fail)
    consumer = FakeConsumer()
    with pytest.raises(TimeoutError):
        process_batch([Message(0, 1)], None, "generation", None, consumer)
    assert consumer.commits == []
