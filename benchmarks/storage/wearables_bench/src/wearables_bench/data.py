"""Generated data for a run: cached datasets, bulk loading, and the uploads of a load."""

import asyncio
import hashlib
import math
import time
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from itertools import groupby
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import numpy as np
import orjson
import pyarrow as pa
import pyarrow.parquet as pq

from persona_gen import (
    GENERATOR_VERSION,
    UploadExport,
    export_uploads,
    generate_dataset,
    load_params,
    load_profile,
    open_export,
)
from persona_gen.uploads.readings import CUMULATIVE, INSTANTANEOUS, METRICS, SLEEP, WORKOUT

from .operations import Patient, Request
from .platform import GATEWAY, Platform
from .scenario import DataSpec

STAGING = """
DROP DATABASE IF EXISTS wearables_bench SYNC;
CREATE DATABASE wearables_bench;
CREATE TABLE wearables_bench.templates (
    type String, measurement String, factor Float64, scope_id UUID, dataset_id UUID,
    tags Map(String, String), strings Map(String, String)
) ENGINE = Memory;
CREATE TABLE wearables_bench.patients (
    persona String, patient String, shift Int64, part UInt32, parts UInt32, batch UInt32
) ENGINE = Memory;
CREATE TABLE wearables_bench.readings (
    patient_id LowCardinality(String), sync_time DateTime('UTC'), record_id String, type LowCardinality(String),
    value Float64, start DateTime64(3, 'UTC'), end DateTime64(3, 'UTC'), offset_min Int32,
    activity LowCardinality(String), source_platform LowCardinality(String), source_id LowCardinality(String),
    source_name LowCardinality(String), source_device_id LowCardinality(String), collector_id LowCardinality(String),
    number UInt64
) ENGINE = MergeTree ORDER BY (patient_id, type, start)
"""
STAGED = (
    *("patient_id", "sync_time", "record_id", "type", "value", "start", "end", "offset_min", "activity"),
    *("source_platform", "source_id", "source_name", "source_device_id", "collector_id"),
)
TEMPLATES = """
CREATE MATERIALIZED VIEW wearables_bench.templates_feed TO wearables_bench.templates AS
SELECT string_fields['source_record_id'] AS type, measurement,
       float_fields['value'] / float_fields['input_value'] AS factor,
       scope_id, dataset_id, tags, mapFilter((k, v) -> k != 'workout_activity_type', string_fields) AS strings
FROM analytics.telemetry_messages
"""
BATCH_ROWS = 500_000  # the rows are wide, so larger inserts need a lot of memory
BATCHES_AT_ONCE = 3
COPY_SHIFT = 61  # seconds between copies of a persona, so that copies do not share timestamps


def export(spec: DataSpec, kind: str, cache: Path, workers: int) -> UploadExport:
    """Generate and export the dataset of ``spec``, or reuse it when the cache already has it."""
    profile = load_profile(spec.profile)
    recipe = profile.recipe(personas=spec.personas, days=spec.days, seed=spec.seed)
    params = load_params(overlays=profile.overlays)
    key = hashlib.sha256(repr((GENERATOR_VERSION, recipe, params.digest)).encode()).hexdigest()[:12]
    dataset = cache / f"{profile.name}-{recipe.personas}x{recipe.days}-{key}"
    if not dataset.exists():
        shard = max(1, recipe.personas // (workers * 2))
        generate_dataset(
            dataset, recipe, overlays=profile.overlays, personas_per_shard=shard, workers=workers, scenario=profile.name
        )
    out = dataset.with_name(f"{dataset.name}-{kind}")
    return open_export(out) if out.exists() else export_uploads(dataset, out, kind=kind, workers=workers)


def _template_upload() -> bytes:
    """One upload with one reading of every type that the generator exports."""
    kinds = {(kind, category, unit) for metrics in METRICS.values() for kind, category, unit in metrics.values()}
    kinds |= {(kind, "duration", "MINUTE") for kind in (*SLEEP.values(), WORKOUT)}
    measurements: dict[str, list[dict[str, Any]]] = {"instantaneous": [], "cumulative": [], "duration": []}
    start, end = "2026-01-01T10:00:00.000Z", "2026-01-01T10:50:00.000Z"
    for kind, category, unit in sorted(kinds):
        reading: dict[str, Any] = {"type": kind, "value": 50.0, "unit": unit, "sourceRecordId": kind}
        reading |= {"sourceDeviceId": "template", "localUtcOffset": "+00:00"}
        if category == INSTANTANEOUS:
            reading["timestamp"] = start
        elif category == CUMULATIVE:
            reading |= {"periodStart": start, "periodEnd": end, "duration": 3000}
        else:
            reading |= {"startTime": start, "endTime": end, "durationMinutes": 50.0}
        measurements[category].append(reading)
    batch = {"batchId": "template", "collectionStart": start, "collectionEnd": end, "dataPointCount": len(kinds)}
    return orjson.dumps(
        {
            "contractVersion": "wearables-numeric/1",
            "deviceInfo": {"platform": "iOS", "deviceId": "template"},
            "batchInfo": batch,
            "measurements": measurements,
            "sourceName": "template",
            "sourcePlatform": "apple-health",
            "sourceId": "template",
            "timestamp": end,
        }
    )


async def _make_templates(platform: Platform) -> None:
    """Send one reading of every type through the real pipeline and keep the messages as templates."""
    await platform.store.command(TEMPLATES)
    [(patient, case)] = await platform.create_patients(["template"])
    headers = {**platform.upload_headers(patient, case), "Idempotency-Key": str(uuid5(NAMESPACE_URL, patient))}
    body = _template_upload()
    async with platform.session.post(f"{GATEWAY}/import/ingest", headers=headers, data=body) as response:
        receipt = await response.json()
        if response.status != 202:
            raise RuntimeError(f"Template upload: {response.status} {receipt}")
    sent = Sent({receipt["acceptanceId"]: headers})
    states = await sent.settle(platform, timeout=60)
    if [*states.values()] != ["storage-observed"]:
        raise RuntimeError(f"The platform did not store every type of the template upload: {states}")
    await platform.store.command("DROP VIEW wearables_bench.templates_feed SYNC")


async def bulk_load(
    platform: Platform, specs: tuple[DataSpec, ...], merged: bool, cache: Path, workers: int
) -> list[Patient]:
    """Fill the empty store with ``specs`` and return the stored patients.

    The rows skip the import service, so uploads have no receipts and same-time duplicates are not
    reported as conflicts. Everything that readers see is built like the rows of real uploads.
    """
    for statement in STAGING.split(";\n"):
        await platform.store.command(statement)
    await _make_templates(platform)
    for name in ("readings", "patient_measurements", "receipt_index"):
        await platform.store.command(f"TRUNCATE TABLE analytics.{name}")
    if not merged:
        # Until the next reset of the store.
        await platform.store.command("SYSTEM STOP MERGES analytics.readings")
    cases: dict[str, str] = {}
    sql = files(__package__).joinpath("bulk_load.sql").read_text(encoding="utf-8")
    for number, spec in enumerate(specs):
        await platform.store.command("TRUNCATE TABLE wearables_bench.readings")
        readings: Counter[str] = Counter()
        total = 0
        for path in export(spec, "readings", cache, workers).files:
            table = pq.read_table(path, filters=[("resent", "=", False)])
            readings.update({row["values"]: row["counts"] for row in table["patient_id"].value_counts().to_pylist()})
            numbers = pa.array(np.arange(total, total + table.num_rows, dtype=np.uint64))
            total += table.num_rows
            await _insert(platform, table.select(STAGED).append_column("number", numbers))
        copies = [(persona, copy) for persona in sorted(readings) for copy in range(spec.copies)]
        created = await platform.create_patients([f"stored/{number}/{persona}/{copy}" for persona, copy in copies])
        cases |= dict(created)
        rows, sizes = [], []
        for (persona, copy), (patient, _) in zip(copies, created, strict=True):
            # A persona with more readings than fit into one insert is split.
            parts = math.ceil(readings[persona] / BATCH_ROWS)
            row = {"persona": persona, "patient": patient, "shift": copy * COPY_SHIFT, "parts": parts}
            rows += [row | {"part": part} for part in range(parts)]
            sizes += [math.ceil(readings[persona] / parts)] * parts
        grouped = list(batches(rows, sizes))
        data = b"\n".join(orjson.dumps(row | {"batch": k}) for k, batch in enumerate(grouped) for row in batch)
        await platform.store.raw_insert("wearables_bench.patients", insert_block=data, fmt="JSONEachRow")
        limit = asyncio.Semaphore(BATCHES_AT_ONCE)
        await asyncio.gather(*(_store(platform, sql, batch, limit) for batch in range(len(grouped))))
    await platform.store.command("DROP DATABASE wearables_bench")
    # Reads get slower with every unmerged part, so most scenarios start from fully merged partitions.
    if merged:
        await platform.store.command("OPTIMIZE TABLE analytics.readings FINAL")
    rows = await platform.rows(
        "SELECT toString(patient_id) AS id, measurement, count() AS readings, "
        "toUnixTimestamp(min(started_at)) AS first, toUnixTimestamp(max(started_at)) AS last "
        "FROM analytics.readings GROUP BY id, measurement ORDER BY id, measurement"
    )
    patients = []
    for patient_id, group in groupby(rows, key=lambda row: row["id"]):
        types = list(group)
        first, last = min(row["first"] for row in types), max(row["last"] for row in types)
        counts = {row["measurement"]: row["readings"] for row in types}
        patients.append(Patient(patient_id, cases[patient_id], first, last, counts))
    return patients


def batches[T](items: Sequence[T], sizes: Sequence[int], limit: int = BATCH_ROWS) -> Iterator[list[T]]:
    """Group consecutive items into groups of at most ``limit`` rows. A larger item gets its own group."""
    batch: list[T] = []
    total = 0
    for item, count in zip(items, sizes, strict=True):
        if batch and total + count > limit:
            yield batch
            batch, total = [], 0
        batch.append(item)
        total += count
    if batch:
        yield batch


async def _store(platform: Platform, sql: str, batch: int, limit: asyncio.Semaphore) -> None:
    async with limit:
        await platform.store.command(sql, {"batch": batch})


async def _insert(platform: Platform, table: pa.Table) -> None:
    for start in range(0, table.num_rows, BATCH_ROWS):
        sink = pa.BufferOutputStream()
        pq.write_table(table.slice(start, BATCH_ROWS), sink, compression="lz4")
        data = sink.getvalue().to_pybytes()
        await platform.store.raw_insert("wearables_bench.readings", table.column_names, data, fmt="Parquet")


@dataclass(slots=True)
class Sent:
    """Accepted uploads whose readings may not be stored yet: {acceptance id: headers of the patient}."""

    pending: dict[str, Mapping[str, str]]

    FINAL = frozenset({"storage-observed", "partially-rejected", "rejected", "needs-review", "blocked"})

    async def settle(self, platform: Platform, timeout: float) -> dict[str, str]:
        """Wait until the platform has finished every upload. Return the last state of each."""
        states: dict[str, str] = {}
        deadline = time.monotonic() + timeout
        while self.pending:
            unfinished = 0
            for acceptance_id, headers in list(self.pending.items()):
                state = (await platform.receipt(acceptance_id, headers))["processingState"]
                late = time.monotonic() > deadline
                if state in self.FINAL or late:
                    states[acceptance_id] = state
                    del self.pending[acceptance_id]
                elif (unfinished := unfinished + 1) == 5:
                    break  # Uploads finish roughly in order, so the rest is not done either.
            if self.pending:
                await asyncio.sleep(0.5)
        return states


@dataclass(frozen=True, slots=True)
class Uploads:
    """The uploads of a cohort in the order of their sync times, for newly created patients."""

    sync_time: np.ndarray
    readings: np.ndarray
    requests: list[Request]
    patients: tuple[str, ...]


async def prepare_uploads(
    platform: Platform, spec: DataSpec, label: str, count: int | None, cache: Path, workers: int
) -> Uploads:
    """Create fresh patients and build the first ``count`` uploads of the dataset for them."""
    tables = [pq.read_table(path) for path in export(spec, "bodies", cache, workers).files]
    table = (
        pa.concat_tables(tables).unify_dictionaries().sort_by([("sync_time", "ascending"), ("sequence", "ascending")])
    )
    names = sorted(table["patient_id"].unique().to_pylist())
    pairs = [(name, copy) for copy in range(spec.copies) for name in names]
    created = await platform.create_patients([f"{label}/{name}/{copy}" for name, copy in pairs])
    headers = {
        pair: platform.upload_headers(patient, case) for pair, (patient, case) in zip(pairs, created, strict=True)
    }
    needed = table.num_rows if count is None else min(table.num_rows, -(-count // spec.copies))
    table = table.slice(0, needed)
    url = f"{GATEWAY}/import/ingest"
    requests, picked = [], []
    for k, row in enumerate(table.select(["patient_id", "upload_key", "body"]).to_pylist()):
        for copy in range(spec.copies):
            sender = {**headers[row["patient_id"], copy], "Idempotency-Key": row["upload_key"]}
            requests.append(Request(url, "POST", sender, row["body"], True, sender["Authorization"]))
            picked.append(k)
    sync = table["sync_time"].cast(pa.timestamp("s", tz="UTC")).cast(pa.int64()).to_numpy()
    kept = picked[:count]
    readings = table["readings"].to_numpy()[kept]
    return Uploads(sync[kept], readings, requests[:count], tuple(patient for patient, _ in created))
