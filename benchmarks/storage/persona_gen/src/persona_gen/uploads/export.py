"""Write the upload export of a dataset: ``readings/`` or ``bodies/`` per shard, plus a manifest."""

import json
import os
import shutil
import time
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from multiprocessing import get_context
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from ..dataset import Dataset, open_dataset
from .bodies import upload_bodies
from .readings import READING_SCHEMA, UploadPolicy, epoch, persona_readings

UPLOAD_SCHEMA = pa.schema(
    [
        ("patient_id", pa.dictionary(pa.int32(), pa.string())),
        ("sync_time", pa.timestamp("s", tz="UTC")),
        ("sequence", pa.int32()),  # order of the persona's requests
        ("upload_key", pa.string()),  # Idempotency-Key
        ("readings", pa.int32()),
        ("body", pa.binary()),
    ]
)
SCHEMAS = {"readings": READING_SCHEMA, "bodies": UPLOAD_SCHEMA}
OBSERVATION_COLUMNS = [
    *("record_id", "device_id", "source_name", "device_model", "platform", "metric", "value", "category"),
    *("start", "end", "start_offset_min", "created_at", "readable"),
]
WORKOUT_COLUMNS = [
    *("record_id", "device_id", "source_name", "platform", "activity", "start", "end"),
    *("start_offset_min", "created_at"),
]


@dataclass(frozen=True, slots=True)
class UploadExport:
    root: Path
    manifest: dict[str, Any]

    @property
    def files(self) -> list[Path]:
        return [self.root / shard["path"] for shard in self.manifest["shards"] if shard["rows"]]

    def batches(self, *, columns: list[str] | None = None, batch_size: int = 1_000) -> Iterator[pa.RecordBatch]:
        for path in self.files:
            yield from pq.ParquetFile(path).iter_batches(batch_size=batch_size, columns=columns)


def open_export(root: Path) -> UploadExport:
    root = Path(root)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("export") not in SCHEMAS:
        raise ValueError("Expected an upload export manifest")
    return UploadExport(root, manifest)


def _personas(dataset: Dataset, shard: int, policy: UploadPolicy) -> Iterator[tuple[pa.Table, Counter[str]]]:
    syncs = dataset.table("app_sync", shard=shard)
    workouts = dataset.table("workouts", shard=shard, columns=["patient_id", *WORKOUT_COLUMNS])
    for patient in sorted(dataset.table("personas", shard=shard, columns=["patient_id"])["patient_id"].to_pylist()):
        # Files are ordered by persona, so the filter reads only that persona's row groups.
        observations = dataset.table(
            "observations", shard=shard, columns=OBSERVATION_COLUMNS, filter=pc.field("patient_id") == patient
        )
        times = np.unique(epoch(syncs.filter(pc.field("patient_id") == patient)["time"]))
        own = workouts.filter(pc.field("patient_id") == patient)
        yield persona_readings(patient, observations, own, times, policy)


def _export_shard(root: str, shard: int, kind: str, policy: UploadPolicy, out: str) -> dict[str, Any]:
    dataset = open_dataset(Path(root))
    path = Path(out) / kind / f"shard={shard:05d}" / "part-0.parquet"
    path.parent.mkdir(parents=True)
    skipped: Counter[str] = Counter()
    rows = readings = resent = body_bytes = 0
    with pq.ParquetWriter(path, SCHEMAS[kind], compression="zstd") as writer:
        for table, left_out in _personas(dataset, shard, policy):
            skipped.update(left_out)
            readings += table.num_rows
            resent += int(np.count_nonzero(table["resent"].to_numpy()))
            if kind == "bodies":
                bodies = list(upload_bodies(table, policy))
                body_bytes += sum(len(row["body"]) for row in bodies)
                table = pa.Table.from_pylist(bodies, schema=UPLOAD_SCHEMA)
            rows += table.num_rows
            if table.num_rows:
                writer.write_table(table)
    return {
        "shard": shard,
        "path": path.relative_to(out).as_posix(),
        "rows": rows,
        "readings": readings,
        "resent": resent,
        "body_bytes": body_bytes,
        "skipped": dict(skipped),
    }


def export_uploads(
    dataset: Path, out: Path, *, kind: str = "bodies", workers: int = 1, **overrides: Any
) -> UploadExport:
    """Export a dataset as platform ``readings`` or as JSON upload ``bodies``.

    ``overrides`` replace fields of the dataset's ``UploadPolicy``. Records the platform or the app does not
    know, and records that never reach a sync, are left out and counted in the manifest.
    """
    if kind not in SCHEMAS:
        raise ValueError(f"Unknown export {kind!r}; use {' or '.join(SCHEMAS)}")
    source, out = open_dataset(dataset), Path(out)
    if out.exists():
        raise FileExistsError(out)
    policy = UploadPolicy(**{**source.manifest["upload"], **{k: v for k, v in overrides.items() if v is not None}})
    out.parent.mkdir(parents=True, exist_ok=True)
    temp = Path(mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    started = time.perf_counter()
    try:
        jobs = [(str(source.root), shard, kind, policy, str(temp)) for shard in source.shards()]
        if workers == 1 or len(jobs) == 1:
            shards = [_export_shard(*job) for job in jobs]
        else:
            with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
                shards = list(pool.map(_export_shard, *zip(*jobs, strict=True)))
        skipped: Counter[str] = Counter()
        for shard in shards:
            skipped.update(shard.pop("skipped"))
        totals = {key: sum(s[key] for s in shards) for key in ("rows", "readings", "resent", "body_bytes")}
        manifest = {
            "export": kind,
            "dataset": {key: source.manifest.get(key) for key in ("generator", "recipe", "scenario")}
            | {"params_sha256": source.manifest["params"]["sha256"]},
            "policy": asdict(policy),
            **totals,
            "skipped": dict(sorted((k, v) for k, v in skipped.items() if v)),
            "shards": shards,
            "run": {"seconds": round(time.perf_counter() - started, 3), "workers": workers},
        }
        (temp / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temp, out)
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise
    return open_export(out)
