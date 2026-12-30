"""Receipt lookup against a real ClickHouse server.

Set INGEST_TEST_CLICKHOUSE_URL, INGEST_TEST_CLICKHOUSE_USER and INGEST_TEST_CLICKHOUSE_PASSWORD
to an isolated server whose `analytics` database may be dropped. The user needs access management;
the lookups run as a temporary login that holds only the `telemetry_receipt` role.
"""

import hashlib
import os
import secrets
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest

from app.worker import Worker

SQL = Path(__file__).parents[4] / "gitops/apps/platform/clickhouse-telemetry/sql/init"
URL = os.getenv("INGEST_TEST_CLICKHOUSE_URL")
AUTH = (os.getenv("INGEST_TEST_CLICKHOUSE_USER", ""), os.getenv("INGEST_TEST_CLICKHOUSE_PASSWORD", ""))
pytestmark = pytest.mark.skipif(not URL, reason="Set INGEST_TEST_CLICKHOUSE_URL to an isolated ClickHouse server")
SCOPE, DATASET, PATIENT = uuid4(), uuid4(), uuid4()


def run(query, **params):
    response = httpx.post(URL, auth=AUTH, content=query, params=params, timeout=60)
    assert response.status_code == 200, response.text
    return response.text


def script(path):
    for statement in (SQL / path).read_text().split(";\n"):
        if statement.strip():
            run(statement)


def sha(index):
    return hashlib.sha256(str(index).encode()).hexdigest()


def land(receipt, index, delivery=None, source_row=0, source_row_count=1, hash_=None, ts=None):
    run(
        "INSERT INTO analytics.telemetry_messages (schema_version, delivery_id, observation_id, point_id, scope_id, "
        "dataset_id, patient_id, event_time_ns, storage_time_ns, time_precision, measurement, "
        "receipt_id, output_sha256, source_row, source_row_count, typed_partition, typed_offset) VALUES "
        f"(1, '{delivery or uuid4()}', '{uuid4()}', '{uuid4()}', '{SCOPE}', '{DATASET}', '{PATIENT}', "
        f"{ts or 1000 + index}, {ts or 1000 + index}, 'ns', 'heart-rate', '{receipt}', "
        f"unhex('{hash_ or sha(index)}'), {source_row}, {source_row_count}, 0, {index})"
    )


@pytest.fixture(scope="module", autouse=True)
def analytics():
    run("DROP DATABASE IF EXISTS analytics SYNC")
    script("001_telemetry.sql")


@pytest.fixture(scope="module")
def verifier(analytics):
    """A login that holds only the telemetry_receipt role, as in the deployment."""
    user, password = "receipt_test_" + uuid4().hex, secrets.token_urlsafe(24)
    run(f"CREATE USER {user} IDENTIFIED WITH sha256_password BY {{password:String}}", param_password=password)
    run(f"GRANT telemetry_receipt TO {user}")
    run(f"ALTER USER {user} DEFAULT ROLE telemetry_receipt")
    try:
        yield user, password
    finally:
        run(f"DROP USER IF EXISTS {user}")


@pytest.fixture
async def worker(settings, verifier):
    settings.telemetry_storage_backend = "clickhouse"
    settings.clickhouse_receipt_url = URL
    settings.clickhouse_receipt_user, settings.clickhouse_receipt_password = verifier
    worker = Worker(SimpleNamespace(), SimpleNamespace(), settings)
    yield worker
    if worker.clickhouse:
        await worker.clickhouse.close()


async def test_the_receipt_role_cannot_read_events(verifier):
    response = httpx.post(URL, auth=verifier, content="SELECT count() FROM analytics.telemetry_messages", timeout=60)
    assert response.status_code != 200
    assert "ACCESS_DENIED" in response.text or "Not enough privileges" in response.text


def entry(receipt, index, hash_=None, ts=None):
    return {"id": receipt, "generation": 1, "output_sha256": hash_ or sha(index), "timestamp_ns": ts or 1000 + index}


async def test_single_delivery_is_observed_and_mismatches_are_not(worker):
    receipts = [uuid4() for _ in range(5)]
    for index in range(4):
        land(receipts[index], index)
    rows = [
        entry(receipts[0], 0),
        entry(receipts[1], 1, hash_=sha(99)),  # wrong hash
        entry(receipts[2], 2, ts=5),  # wrong time
        entry(receipts[3], 3),
        entry(receipts[4], 4),  # not landed
    ]
    assert [r["id"] for r in await worker.observed_rows(rows)] == [receipts[0], receipts[3]]


async def test_a_redelivered_message_is_one_delivery(worker):
    receipt, delivery = uuid4(), uuid4()
    land(receipt, 10, delivery=delivery)
    land(receipt, 10, delivery=delivery)
    assert [r["id"] for r in await worker.observed_rows([entry(receipt, 10)])] == [receipt]


async def test_a_second_delivery_with_another_output_hides_the_matching_one(worker):
    receipt = uuid4()
    land(receipt, 20)
    land(receipt, 21)
    assert await worker.observed_rows([entry(receipt, 20)]) == []


async def test_malformed_sink_rows_are_not_observed(worker):
    """Defensive: the adapter sends one point per receipt and derives the delivery ID from its hash."""
    several_points, two_deliveries, two_hashes = uuid4(), uuid4(), uuid4()
    land(several_points, 30, source_row=1, source_row_count=2)
    land(two_deliveries, 31)
    land(two_deliveries, 31)
    delivery = uuid4()
    land(two_hashes, 32, delivery=delivery)
    land(two_hashes, 33, delivery=delivery)
    rows = [entry(several_points, 30), entry(two_deliveries, 31), entry(two_hashes, 32)]
    assert await worker.observed_rows(rows) == []


async def test_a_batch_lookup_reads_a_small_part_of_the_receipt_index(worker):
    total, batch = 200_000, 1_000
    run(
        "INSERT INTO analytics.telemetry_messages (schema_version, delivery_id, observation_id, point_id, scope_id, "
        "dataset_id, patient_id, event_time_ns, storage_time_ns, time_precision, measurement, "
        "receipt_id, output_sha256, source_row, source_row_count, typed_partition, typed_offset) "
        f"SELECT 1, generateUUIDv4(), generateUUIDv4(), generateUUIDv4(), '{SCOPE}', '{DATASET}', '{PATIENT}', "
        "number, number, 'ns', 'heart-rate', toUUID(concat('00000000-0000-0000-0000-', lpad(hex(number + 5000000), 12, '0'))), "
        f"SHA256(toString(number)), 0, 1, 0, number FROM numbers({total})"
    )
    client = await worker.connect_clickhouse()
    query, summaries = client.query, []

    async def record(*args, **kwargs):
        result = await query(*args, **kwargs)
        summaries.append(result.summary)
        return result

    client.query = record
    rows = [entry(UUID(int=n + 5000000), n, ts=n) for n in range(1, batch + 1)]
    assert len(await worker.observed_rows(rows)) == batch
    assert [int(s["read_rows"]) < total // 10 for s in summaries] == [True], summaries
