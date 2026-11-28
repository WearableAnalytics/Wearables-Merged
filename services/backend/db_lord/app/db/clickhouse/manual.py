"""Publish validated manual points in the typed topic's compatibility order."""

import asyncio
import json
import math
import time
from uuid import UUID, uuid4, uuid5

from confluent_kafka import KafkaException, Producer
from influxdb_client.rest import ApiException
from sqlalchemy import text

from app.core.config import settings
from app.core.exceptions import BadRequestError
from app.db.clickhouse.telemetry import ns
from app.db.postgres.engine import AsyncSessionLocal
from app.telemetry.constants import TELEMETRY_TAG_NAMES

# The v1 topic contract shares this namespace and canonical key with the LP adapter.
NAMESPACE = UUID("576cc95f-960f-4fb2-afda-1f585eb999a5")
TOPIC = "wearables-telemetry-v1"


class ManualWriter:
    def __init__(self):
        self.producer = Producer(
            {
                **settings.TELEMETRY_KAFKA_SECURITY_JSON,
                "bootstrap.servers": settings.TELEMETRY_KAFKA_BROKERS,
                "enable.idempotence": True,
                "acks": "all",
                "partitioner": "murmur2",
                "message.timeout.ms": min(10_000, settings.INFLUX_TIMEOUT_MS or 60_000),
            }
        )
        self.lock = asyncio.Lock()

    def publish(self, events):
        results = []

        for key, wire in events:
            self.producer.produce(TOPIC, key=key, value=wire, callback=lambda error, _message: results.append(error))
        if self.producer.flush(10.5) or len(results) != len(events) or any(results):
            raise ApiException(status=503, reason="Kafka did not acknowledge telemetry")

    async def __call__(self, repo, dataset, points):
        events = []
        ids = []
        async with AsyncSessionLocal.begin() as session:
            for point in points:
                params = {"scope": repo.scope_id, "patient": point.patient_id, "case": point.case_id}
                lookup = (
                    "SELECT subject_key, case_key FROM telemetry.register_case_identity(:scope, :patient, :case)"
                    if settings.TELEMETRY_AUTO_REGISTER_CASES
                    else "SELECT subject_key, case_key FROM telemetry.case_identity "
                    "WHERE scope_id = :scope AND patient_id = :patient AND case_id = :case"
                )
                identity = (await session.execute(text(lookup), params)).one_or_none()
                if identity is None:
                    raise BadRequestError("Telemetry point case and patient are not linked in the catalog")
                event = make_event(point, repo.scope_id, dataset, *identity)
                ids.append(event["delivery_id"])
                wire = json.dumps(event, allow_nan=False)
                if len(wire.encode()) > 900_000:
                    raise BadRequestError("Telemetry point is too large")
                events.append((event["point_id"], wire))
        timeout = (settings.INFLUX_TIMEOUT_MS or 60_000) / 1_000
        try:
            async with asyncio.timeout(timeout):
                async with self.lock:
                    await asyncio.to_thread(self.publish, events)
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    async for row in repo.query(
                        """
                        SELECT uniqExact(delivery_id) AS landed FROM analytics.manual_deliveries
                        WHERE scope_id = {scope:UUID} AND dataset_id = {dataset:UUID}
                            AND has(JSONExtract({delivery_ids:String}, 'Array(UUID)'), delivery_id)
                        """,
                        scope=repo.scope_id,
                        dataset=dataset,
                        delivery_ids=json.dumps(ids),
                    ):
                        if int(row["landed"]) == len(ids):
                            return
                    await asyncio.sleep(0.2)
        except (TimeoutError, BufferError, KafkaException) as error:
            raise ApiException(status=503, reason="Manual telemetry delivery timed out or failed") from error
        raise ApiException(status=503, reason="Manual telemetry did not become visible")


def make_event(point, scope, dataset, subject, case):
    tags = {key: str(value) for key in TELEMETRY_TAG_NAMES if (value := getattr(point, key)) is not None}
    tags.update(point.other_tags)
    tags = {key: value for key, value in tags.items() if key and value}
    storage_ns = ns(point.timestamp) if point.timestamp else time.time_ns()
    if not -2208988800000000000 <= storage_ns < 2**63:
        raise BadRequestError("Telemetry timestamp is outside the supported range")
    measurement = point.measurement
    if not measurement:
        raise BadRequestError("Telemetry measurement is required")
    key = json.dumps((str(dataset), measurement, tags, storage_ns), sort_keys=True, separators=(",", ":"))
    point_id = str(uuid5(NAMESPACE, key))
    fields = {
        kind: {}
        for kind in (
            "integer_fields",
            "unsigned_fields",
            "float_fields",
            "boolean_fields",
            "string_fields",
        )
    }
    for name, value in point.fields.items():
        if value is None:
            continue
        if isinstance(value, bool):
            kind = "boolean_fields"
        elif isinstance(value, int) and -(2**63) <= value < 2**63:
            kind = "integer_fields"
        elif isinstance(value, float) and math.isfinite(value):
            kind = "float_fields"
        elif isinstance(value, str):
            kind = "string_fields"
        else:
            raise BadRequestError("Unsupported telemetry field value")
        if name:
            fields[kind][name] = value
    if not any(fields.values()):
        raise BadRequestError("Point must contain at least one field")
    return {
        "schema_version": 1,
        "delivery_id": str(uuid4()),
        "observation_id": point_id,
        "point_id": point_id,
        "scope_id": str(scope),
        "dataset_id": str(dataset),
        "subject_key": str(subject),
        "case_key": str(case),
        "event_time_ns": storage_ns,
        "storage_time_ns": storage_ns,
        "time_precision": "us" if point.timestamp else "ns",
        "identity_quality": "resolved",
        "measurement": measurement,
        "tags": tags,
        **fields,
        "source_row": 0,
        "source_row_count": 1,
    }
