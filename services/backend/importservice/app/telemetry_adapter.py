"""Publish typed telemetry after the existing mapper and journal outbox."""

import json
import logging
import os
import signal
from uuid import UUID

import psycopg
from confluent_kafka import Consumer, KafkaError, KafkaException, Producer, TopicPartition

from .config import get_settings
from .telemetry_events import make_event, parse_point

logger = logging.getLogger(__name__)
SOURCE = "wearables-lp"
TARGET = "wearables-telemetry-v1"
REJECTS = "wearables-telemetry-rejected-v1"


class Catalog:
    def __init__(self, connection, scope_id, bucket):
        self.scope_id = scope_id
        dataset = connection.execute(
            "SELECT dataset_id FROM telemetry.bucket_alias WHERE scope_id = %s AND alias = %s",
            (scope_id, bucket),
        ).fetchone()
        if not dataset:
            raise ValueError("Unknown telemetry bucket alias for scope")
        self.dataset = dataset[0]


def publish(producer, topic, messages):
    results = []

    def delivered(error, _message):
        results.append(error)

    for key, payload in messages:
        producer.produce(topic, key=key, value=json.dumps(payload, allow_nan=False), on_delivery=delivered)
    if producer.flush(15) or len(results) != len(messages) or any(results):
        raise TimeoutError("Typed Kafka delivery was not acknowledged")


def translate(message, catalog, generation):
    wire = message.value()
    if not wire or len(wire) > 900_000:
        raise ValueError("invalid Kafka payload length")
    lines = wire.decode().split("\n")
    if lines[-1] == "":
        lines.pop()
    if not 1 <= len(lines) <= 1_000:
        raise ValueError("invalid Kafka point count")
    points = [parse_point(line) for line in lines]
    coordinate = (generation, message.partition(), message.offset())
    events = []
    for row, point in enumerate(points):
        event = make_event(
            point,
            scope=catalog.scope_id,
            dataset=catalog.dataset,
            coordinate=coordinate,
            row=row,
            row_count=len(points),
            kafka_key=message.key(),
        )
        events.append((event["point_id"], event))
    return events


def assign_offsets(consumer, partitions):
    """Resume from committed offsets; a new group starts at the end.

    A start at the end is committed at once, so a restart before the first batch does not
    move the start past messages that arrived meanwhile.
    """
    committed = consumer.committed(partitions, timeout=10)
    started = []
    for partition in committed:
        if partition.offset >= 0:
            continue
        _, partition.offset = consumer.get_watermark_offsets(partition, timeout=10)
        started.append(TopicPartition(partition.topic, partition.partition, partition.offset))
    consumer.assign(committed)
    if started:
        commit(consumer, started)


def commit(consumer, offsets):
    for partition in consumer.commit(offsets=offsets, asynchronous=False):
        if partition.error is not None:
            raise KafkaException(partition.error)


def reject(generation, message, error):
    # Recover the original from the shared topic while its retention permits.
    coordinate = f"{generation}:{message.partition()}:{message.offset()}"
    return (
        coordinate,
        {
            "generation": generation,
            "topic": SOURCE,
            "partition": message.partition(),
            "offset": message.offset(),
            "reason": ("invalid UTF-8" if isinstance(error, UnicodeError) else str(error)),
        },
    )


def process_batch(messages, catalog, generation, producer, consumer):
    """Publish a batch with one flush per topic, then commit each partition's next offset once."""
    events, rejects, next_offsets = [], [], {}
    for message in messages:
        if message.error():
            if message.error().code() == KafkaError._PARTITION_EOF:
                continue
            raise KafkaException(message.error())
        try:
            events.extend(translate(message, catalog, generation))
        except (UnicodeError, ValueError) as error:
            rejects.append(reject(generation, message, error))
            logger.warning("telemetry_adapter_rejected_point")
        key = (message.topic(), message.partition())
        next_offsets[key] = max(next_offsets.get(key, 0), message.offset() + 1)
    if rejects:
        publish(producer, REJECTS, rejects)
    if events:
        publish(producer, TARGET, events)
    if next_offsets:
        commit(
            consumer, [TopicPartition(topic, partition, offset) for (topic, partition), offset in next_offsets.items()]
        )


def main():
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    scope_id = UUID(os.environ["TELEMETRY_SCOPE_ID"])
    generation = os.environ["TELEMETRY_SOURCE_GENERATION"]
    if not generation or len(generation) > 128:
        raise ValueError("Invalid source generation")
    batch_size = int(os.getenv("TELEMETRY_ADAPTER_BATCH") or 500)
    common = {"bootstrap.servers": settings.kafka_bootstrap_servers, **json.loads(settings.kafka_security_json)}
    producer = Producer(
        {
            **common,
            "enable.idempotence": True,
            "acks": "all",
            "partitioner": "murmur2",
            "message.timeout.ms": 10_000,
        }
    )
    consumer = Consumer(
        {
            **common,
            "group.id": os.environ["TELEMETRY_ADAPTER_GROUP"],
            "enable.auto.commit": False,
            "enable.auto.offset.store": False,
            "auto.offset.reset": "error",
            "allow.auto.create.topics": False,
        }
    )
    consumer.subscribe([SOURCE], on_assign=assign_offsets)
    running = True

    def stop(_signum, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        with psycopg.connect(
            os.environ["TELEMETRY_CATALOG_DSN"], autocommit=True, connect_timeout=10
        ) as connection:
            catalog = Catalog(connection, scope_id, os.environ["TELEMETRY_BUCKET_ALIAS"])
        while running:
            messages = consumer.consume(num_messages=batch_size, timeout=1)
            if messages:
                process_batch(messages, catalog, generation, producer, consumer)
    finally:
        consumer.close()


if __name__ == "__main__":
    main()
