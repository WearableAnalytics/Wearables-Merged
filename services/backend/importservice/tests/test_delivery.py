import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import pytest
from confluent_kafka import KafkaException

from app.contracts import RESULT_KIND
from app.crypto import sign
from app.pipeline import KafkaGateway
from app.worker import Worker


def test_producer_waits_for_the_delivery_callback(settings):
    class Producer:
        polls = 0
        callback = None

        def produce(self, topic, key, value, on_delivery):
            self.callback = on_delivery

        def poll(self, _timeout):
            self.polls += 1
            if self.polls == 3:
                self.callback(None, SimpleNamespace(partition=lambda: 2, offset=lambda: 42))

    gateway = KafkaGateway.__new__(KafkaGateway)
    gateway.settings, gateway.producer = settings, Producer()
    assert gateway._publish([("test", "record", b"message")]) == [(2, 42)]
    assert gateway.producer.polls == 3


class FaultyProducer:
    """Its queue holds two messages. It refuses b"huge" and the broker rejects b"lost"."""

    def __init__(self):
        self.queue, self.offset = [], 0

    def produce(self, topic, key, value, on_delivery):
        if value == b"huge":
            raise KafkaException("message too large")
        if len(self.queue) == 2:
            raise BufferError
        self.queue.append((value, on_delivery))

    def poll(self, _timeout):
        for value, on_delivery in self.queue:
            position = SimpleNamespace(partition=lambda: 0, offset=lambda offset=self.offset: offset)
            on_delivery("delivery failed" if value == b"lost" else None, position)
            self.offset += 1
        self.queue = []


async def test_each_message_of_a_batch_reports_its_own_delivery(settings):
    gateway = KafkaGateway.__new__(KafkaGateway)
    gateway.settings, gateway.producer = settings, FaultyProducer()
    with ThreadPoolExecutor(1) as gateway.writer:
        wires = [b"a", b"lost", b"huge", b"b", b"c"]
        positions = await gateway.publish_batch([("test", "record", wire) for wire in wires])
        assert positions == [(0, 0), None, None, (0, 2), (0, 3)]
        with pytest.raises(TimeoutError):
            await gateway.publish("test", "record", b"lost")


async def test_commit_covers_every_partition_of_the_batch():
    committed = []
    gateway = KafkaGateway.__new__(KafkaGateway)
    gateway.consumer = SimpleNamespace(commit=lambda offsets, asynchronous: committed.extend(offsets))
    batch = [
        SimpleNamespace(topic=lambda: "results", partition=lambda p=p: p, offset=lambda o=o: o)
        for p, o in ((0, 4), (1, 9), (0, 5))
    ]
    with ThreadPoolExecutor(1) as gateway.reader:
        await gateway.commit(batch)
    assert sorted((offset.partition, offset.offset) for offset in committed) == [(0, 6), (1, 10)]


async def test_database_failure_does_not_skip_a_result_by_committing_a_later_offset(settings):
    key = settings.decode_key(settings.signing_key_b64)
    bodies = [
        {
            "recordId": str(uuid4()),
            "generation": 1,
            "inputSha256": "a" * 64,
            "mapperVersion": "b" * 64,
            "status": "rejected",
            "errorCode": "mapping_failed",
        }
        for _ in range(2)
    ]
    messages = [SimpleNamespace(value=lambda body=body: sign(body, key, RESULT_KIND)) for body in bodies]
    commits, applied = [], []

    messages.insert(1, SimpleNamespace(value=lambda: b"not signed"))
    pending = [messages[:2], messages[2:]]

    async def poll_batch(_limit):
        return pending.pop(0) if pending else []

    async def commit(batch):
        commits.append(batch)

    async def apply_results(results):
        applied.append([result["recordId"] for result in results])
        if len(applied) == 1:
            raise OSError("simulated database interruption")

    gateway = SimpleNamespace(poll_batch=poll_batch, commit=commit)
    worker = Worker(SimpleNamespace(apply_results=apply_results), gateway, settings)
    task = asyncio.create_task(worker.results())
    try:
        async with asyncio.timeout(4):
            while len(commits) < 2:
                await asyncio.sleep(0.01)
        assert applied == [[bodies[0]["recordId"]], [bodies[0]["recordId"]], [bodies[1]["recordId"]]]
        assert commits == [messages[:2], messages[2:]]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await worker.http.aclose()
