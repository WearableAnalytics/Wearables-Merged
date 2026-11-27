"""Publish typed telemetry after the existing mapper and journal outbox."""

import json
import logging
import os
import signal
from uuid import UUID

import psycopg
from confluent_kafka import KafkaError, KafkaException, Consumer, Producer

from .config import get_settings
from .telemetry_events import make_event, parse_point

logger = logging.getLogger(__name__)
SOURCE = "wearables-lp"
TARGET = "wearables-telemetry-v1"
REJECTS = "wearables-telemetry-rejected-v1"


class Catalog:
    def __init__(self, connection, scope_id, bucket):
        self.connection = connection
        self.scope_id = scope_id
        dataset = connection.execute(
            "SELECT dataset_id FROM telemetry.bucket_alias WHERE scope_id = %s AND alias = %s",
            (scope_id, bucket),
        ).fetchone()
        if not dataset:
            raise ValueError("Unknown telemetry bucket alias for scope")
        self.dataset = dataset[0]

    def resolve(self, point):
        references = [
            (authority, point.tags[authority])
            for authority in ("device-id-reference", "device-id")
            if authority in point.tags
        ]
        identities = set()
        for authority, alias in references:
            identity = self.connection.execute(
                "SELECT subject_key, case_key FROM telemetry.identity_alias "
                "WHERE scope_id = %s AND authority = %s AND alias = %s",
                (self.scope_id, authority, alias),
            ).fetchone()
            if identity:
                identities.add(identity)
        return next(iter(identities)) if len(identities) == 1 else None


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
    events = [
        make_event(
            point, scope=catalog.scope_id, dataset=catalog.dataset, identity=catalog.resolve(point),
            coordinate=coordinate, row=row, row_count=len(points), kafka_key=message.key(),
        )
        for row, point in enumerate(points)
    ]
    return [(event["point_id"], event) for event in events]


def assign_offsets(consumer, partitions, starting_offsets):
    committed = consumer.committed(partitions, timeout=10)
    for partition in committed:
        if partition.offset >= 0:
            continue
        if partition.partition not in starting_offsets:
            raise ValueError("Missing cutover offset for source partition")
        partition.offset = starting_offsets[partition.partition]
        low, high = consumer.get_watermark_offsets(partition, timeout=10)
        if not low <= partition.offset <= high:
            raise ValueError("Cutover offset is outside source retention")
    consumer.assign(committed)


def main():
    logging.basicConfig(level=logging.INFO)
    settings = get_settings()
    scope_id = UUID(os.environ["TELEMETRY_SCOPE_ID"])
    generation = os.environ["TELEMETRY_SOURCE_GENERATION"]
    if not generation or len(generation) > 128:
        raise ValueError("Invalid source generation")
    starting_offsets = {int(key): int(value) for key, value in json.loads(
        os.getenv("TELEMETRY_START_OFFSETS") or "{}"
    ).items()}
    common = {"bootstrap.servers": settings.kafka_bootstrap_servers, **json.loads(settings.kafka_security_json)}
    producer = Producer({
        **common, "enable.idempotence": True, "acks": "all", "partitioner": "murmur2",
        "message.timeout.ms": 10_000,
    })
    consumer = Consumer({
        **common, "group.id": os.environ["TELEMETRY_ADAPTER_GROUP"],
        "enable.auto.commit": False, "enable.auto.offset.store": False,
        "auto.offset.reset": "error", "allow.auto.create.topics": False,
    })
    consumer.subscribe([SOURCE], on_assign=lambda client, parts: assign_offsets(client, parts, starting_offsets))
    running = True

    def stop(_signum, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        with psycopg.connect(os.environ["TELEMETRY_CATALOG_DSN"], autocommit=True) as connection:
            catalog = Catalog(connection, scope_id, os.environ["TELEMETRY_BUCKET_ALIAS"])
            while running:
                message = consumer.poll(1)
                if message is None:
                    continue
                if message.error():
                    if message.error().code() == KafkaError._PARTITION_EOF:
                        continue
                    raise KafkaException(message.error())
                try:
                    events = translate(message, catalog, generation)
                except (UnicodeError, ValueError) as error:
                    # Recover the original from the shared topic while its retention permits.
                    coordinate = f"{generation}:{message.partition()}:{message.offset()}"
                    publish(producer, REJECTS, [(coordinate, {
                        "generation": generation, "topic": SOURCE, "partition": message.partition(),
                        "offset": message.offset(), "reason": (
                            "invalid UTF-8" if isinstance(error, UnicodeError) else str(error)
                        ),
                    })])
                    logger.warning("telemetry_adapter_rejected_point")
                else:
                    publish(producer, TARGET, events)
                for partition in consumer.commit(message=message, asynchronous=False):
                    if partition.error is not None:
                        raise KafkaException(partition.error)
    finally:
        consumer.close()


if __name__ == "__main__":
    main()
