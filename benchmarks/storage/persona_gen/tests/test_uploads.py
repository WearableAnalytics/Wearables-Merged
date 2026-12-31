import json
from datetime import date
from pathlib import Path

import numpy as np
import orjson
import pytest
import yaml

from persona_gen import (
    SyntheticRecipe,
    UploadPolicy,
    export_uploads,
    generate_dataset,
    list_profiles,
    load_params,
    load_profile,
    open_dataset,
)
from persona_gen.config import ParameterError
from persona_gen.timeutil import DAY, HOUR
from persona_gen.uploads.readings import METRICS, SLEEP, WORKOUT, schedule

MAPPING = Path(__file__).parents[4] / "services/backend/fhir-mapper-validator/config/mapping.yaml"
APP = UploadPolicy("app", 6, 30, 1000, 500_000)
COMPLETE = UploadPolicy("complete", 6, 30, 1000, 500_000)


@pytest.fixture(scope="module")
def dataset(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("uploads") / "dataset"
    generate_dataset(out, load_profile("smoke").recipe(), personas_per_shard=2)
    return out


def _sends(start: list[float], created: list[float], syncs: list[float], ios: bool, policy: UploadPolicy):
    record, sync = schedule(np.array(start), np.array(created), np.array(syncs), np.full(len(start), ios), policy)
    return list(zip(record.tolist(), sync.tolist(), strict=True))


def test_ios_sends_recent_records_again_and_misses_late_ones() -> None:
    syncs = [0, 4 * HOUR, 8 * HOUR, 12 * HOUR, 40 * HOUR]
    # Measured at hour 3, written at once: in the lookback of the syncs up to 6 hours after a previous sync.
    assert _sends([3 * HOUR], [3 * HOUR], syncs, True, APP) == [(0, 1), (0, 2), (0, 3)]
    # Measured at hour 1, written at hour 20: the next sync starts reading at hour 6.
    assert _sends([1 * HOUR], [20 * HOUR], syncs, True, APP) == []
    assert _sends([1 * HOUR], [20 * HOUR], syncs, True, COMPLETE) == [(0, 4)]


def test_android_sends_late_records_once() -> None:
    syncs = [0, 4 * HOUR, 40 * HOUR]
    assert _sends([1 * HOUR, 3 * HOUR], [20 * HOUR, 3 * HOUR], syncs, False, APP) == [(0, 2), (1, 1)]


@pytest.mark.parametrize("ios", [True, False])
def test_first_sync_is_limited_and_later_records_wait(ios: bool) -> None:
    syncs = [100 * DAY, 101 * DAY]
    start = [60 * DAY, 80 * DAY, 102 * DAY]
    assert _sends(start, start, syncs, ios, APP) == [(1, 0)]
    assert _sends(start, start, syncs, ios, COMPLETE) == [(0, 0), (1, 0)]
    assert _sends(start, start, [], ios, APP) == []


def test_bodies_hold_the_same_readings_within_the_limits(dataset: Path, tmp_path: Path) -> None:
    readings = export_uploads(dataset, tmp_path / "readings", kind="readings")
    bodies = export_uploads(dataset, tmp_path / "bodies", max_readings=200, max_body_bytes=30_000)
    assert bodies.manifest["readings"] == readings.manifest["readings"] > 10_000
    assert bodies.manifest["resent"] == readings.manifest["resent"] > 0

    seen: list[tuple[str, str, float]] = []
    last: dict[str, tuple] = {}
    for batch in bodies.batches():
        for row in batch.to_pylist():
            body = orjson.loads(row["body"])
            items = [r for group in body["measurements"].values() for r in group]
            assert len(items) == row["readings"] == body["batchInfo"]["dataPointCount"] <= 200
            assert len(row["body"]) <= 30_000
            assert body["contractVersion"] == "wearables-numeric/1"
            assert body["batchInfo"]["collectionStart"] <= body["batchInfo"]["collectionEnd"]
            assert last.get(row["patient_id"], (row["sync_time"], -1)) < (row["sync_time"], row["sequence"])
            last[row["patient_id"]] = (row["sync_time"], row["sequence"])
            seen += [(r["sourceRecordId"], r["type"], r["value"]) for r in items]
    expected = [
        row
        for batch in readings.batches(columns=["record_id", "type", "value"])
        for row in zip(*(column.to_pylist() for column in batch.columns), strict=True)
    ]
    assert sorted(seen) == sorted(expected)


def test_export_is_deterministic_and_counts_what_it_leaves_out(dataset: Path, tmp_path: Path) -> None:
    first = export_uploads(dataset, tmp_path / "a", kind="readings", mode="complete")
    second = export_uploads(dataset, tmp_path / "b", kind="readings", mode="complete", workers=2)
    for a, b in zip(first.files, second.files, strict=True):
        assert a.read_bytes() == b.read_bytes()
    manifest = first.manifest
    source = open_dataset(dataset)
    available = source.table("observations", columns=["readable"])["readable"].to_pylist().count(True)
    available += source.table("workouts").num_rows
    assert manifest["readings"] + sum(manifest["skipped"].values()) == available
    assert "missed by the app" not in manifest["skipped"]
    with pytest.raises(FileExistsError):
        export_uploads(dataset, tmp_path / "a")
    with pytest.raises(ValueError, match="mode"):
        export_uploads(dataset, tmp_path / "c", mode="other")


def test_platform_mapping_stores_every_exported_type() -> None:
    paths = yaml.safe_load(MAPPING.read_text(encoding="utf-8"))["measurement"]["paths"]
    stored = {
        path["path"].removeprefix("measurements."): {
            entry["key"]
            for mapping in path["mappings"]
            if mapping["fieldName"] == "codeCodingCodeZero"
            for entry in mapping["map"]
        }
        for path in paths
    }
    kinds = {(kind, category) for metrics in METRICS.values() for kind, category, _ in metrics.values()}
    kinds |= {(kind, "duration") for kind in (*SLEEP.values(), WORKOUT)}
    for kind, category in kinds:
        assert kind.lower().replace("_", "-") in stored[category], (kind, category)


@pytest.mark.parametrize("profile", list_profiles(), ids=lambda p: p.name)
def test_bundled_profiles_generate(profile, tmp_path: Path) -> None:
    assert profile.description
    recipe = profile.recipe(personas=2, days=3)
    assert recipe.start == profile.defaults["start"]
    manifest = generate_dataset(tmp_path / "out", recipe, overlays=profile.overlays, scenario=profile.name)
    assert open_dataset(manifest).manifest["scenario"] == profile.name


def test_dense_profile_has_more_heart_rate_than_phones(tmp_path: Path) -> None:
    rows = {}
    for name in ("dense_watch", "phone_only"):
        profile = load_profile(name)
        out = generate_dataset(tmp_path / name, profile.recipe(personas=2, days=2), overlays=profile.overlays)
        metrics = open_dataset(out).table("observations", columns=["metric"])["metric"]
        rows[name] = metrics.to_pylist().count("heart_rate")
    assert rows["dense_watch"] > 2 * 10_000
    assert rows["phone_only"] == 0


def test_profile_errors(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="bundled: dense_watch"):
        load_profile("nope")
    path = tmp_path / "own.toml"
    path.write_text("[recipe]\nstart = 2026-01-01\ndays = 1\npersonas = 1\nseed = 1\nspeed = 2\n")
    with pytest.raises(ValueError, match="speed"):
        load_profile(path)


def test_metric_whitelist(tmp_path: Path) -> None:
    profile, wanted = load_profile("dense_watch"), ("resting_heart_rate", "steps", "hrv_sdnn")
    recipe = profile.recipe(personas=2, days=3, metrics=wanted)
    out = open_dataset(generate_dataset(tmp_path / "some", recipe, overlays=profile.overlays))
    assert set(out.table("observations")["metric"].to_pylist()) == {*wanted}
    with pytest.raises(ValueError, match="Unknown metrics: pulse"):
        generate_dataset(tmp_path / "bad", SyntheticRecipe(date(2026, 1, 5), 1, 1, 42, metrics=("pulse",)))


def test_overlay_for_several_files(tmp_path: Path) -> None:
    text = (
        '[meta]\nversion = "7"\nreplace = ["devices.ownership.ios_wearables"]\n'
        '[params.devices.ownership]\nsource = "assumption"\nios_wearables = { garmin = 1.0 }\n'
        '[params.delivery.upload]\nsource = "assumption"\nmode = "complete"\n'
    )
    unix, windows = tmp_path / "unix" / "o.toml", tmp_path / "windows" / "o.toml"
    for path, newline in ((unix, "\n"), (windows, "\r\n")):
        path.parent.mkdir()
        path.write_text(text, encoding="utf-8", newline=newline)
    params = load_params(overlays=[unix])
    assert params["devices"]["ownership"]["ios_wearables"] == {"garmin": 1.0}
    assert params["delivery"]["upload"]["mode"] == "complete"
    assert params["devices"]["ownership"]["ios_share"] == load_params()["devices"]["ownership"]["ios_share"]
    assert params.digest == load_params(overlays=[windows]).digest != load_params().digest
    assert json.dumps(params.describe())
    unix.write_text('[params.nothing]\nsource = "assumption"\n')
    with pytest.raises(ParameterError, match="nothing"):
        load_params(overlays=[unix])
