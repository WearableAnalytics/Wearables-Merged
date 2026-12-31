from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
import yaml

from src.app.db_lord_api import DbLordApi
from src.app.fhir import ObservationBuilder, builtin_mapping, make_parser
from src.app.schemas import TelemetryPoint


def point(**kwargs):
    return TelemetryPoint(
        measurement="sleep-light",
        timestamp=datetime(2026, 11, 12, 9, tzinfo=UTC),
        tags={"device-id": "p1", "version": "2.0.0", "category": "measurements.duration", **kwargs.pop("tags", {})},
        fields={
            "value": 1.5041666666666667,
            "period_start": "2026-11-12T09:00:00Z",
            "period_end": "2026-11-12T09:01:30.250000Z",
            **kwargs.pop("fields", {}),
        },
        **kwargs,
    )


class MissingMapping:
    async def get_fhir_mapping(self, mapping_id):
        raise ConnectionError("mapping service unavailable")


@pytest.mark.asyncio
async def test_roundtrip_preserves_period_precision_and_light_sleep():
    observation = await ObservationBuilder(MissingMapping()).build(point())
    assert observation["valueQuantity"]["value"] == pytest.approx(90.25 / 60)
    assert observation["code"]["coding"][0]["code"] == "93830-8"
    assert observation["effectivePeriod"]["end"] == "2026-11-12T09:01:30.250000Z"
    assert "effectiveDateTime" not in observation
    assert observation["meta"]["profile"] == ["http://hl7.org/fhir/StructureDefinition/Observation"]
    assert observation["category"][0]["coding"][0]["code"] == "activity"


@pytest.mark.asyncio
async def test_stored_code_and_unit_override_newer_mapping():
    observation = await ObservationBuilder(MissingMapping()).build(
        point(
            tags={
                "valueUnit": "s",
                "valueCode": "s",
                "valueSystem": "http://unitsofmeasure.org",
                "codeCodingCodeZero": "stored-code",
                "codeCodingSystemZero": "urn:test:codes",
            }
        )
    )
    assert observation["valueQuantity"]["code"] == "s"
    assert observation["code"]["coding"][0]["code"] == "stored-code"


@pytest.mark.asyncio
async def test_mapping_outage_cannot_reinterpret_versioned_record():
    with pytest.raises(ConnectionError):
        await ObservationBuilder(MissingMapping()).build(point(tags={"mapping_id": "saved-mapping"}))


def test_legacy_points_keep_legacy_mapping():
    old = point(tags={"version": "1.0.0"})
    assert builtin_mapping(old).version == "1.0.0"
    assert builtin_mapping(point()).version.startswith("sha256:")
    hashed = point(tags={"version": "sha256:" + "a" * 64})
    assert builtin_mapping(hashed).version.startswith("sha256:")


@pytest.mark.asyncio
@pytest.mark.parametrize("versions", [("1.0.0", "2.0.0"), ("2.0.0", "1.0.0")])
async def test_mixed_versions_each_use_their_own_mapping(versions):
    shared = ObservationBuilder(cast(DbLordApi, MissingMapping()))
    for version in versions:
        reading = point(tags={"version": version}, fields={"source_name": "Watch"})
        alone = await ObservationBuilder(cast(DbLordApi, MissingMapping())).build(reading)
        assert await shared.build(reading) == alone
        assert ("Watch" in str(alone)) == (version == "2.0.0")


@pytest.mark.parametrize("category", ["instantaneous", "cumulative", "duration"])
@pytest.mark.parametrize("version", ["1.0.0", "2.0.0"])
def test_reused_parts_match_a_full_build_with_the_real_mappings(version, category):
    config = builtin_mapping(point(tags={"version": version}))
    path = next(path for path in config.measurement.paths if path.path == f"measurements.{category}")
    types = sorted({entry.key for mapping in path.mappings or [] for entry in mapping.map})
    shared, full = make_parser(config, path.path), make_parser(config, path.path)
    source = {"source_name": "Watch", "source_record_id": "r1", "local_utc_offset": "+01:00", "input_value": 2}
    variants = [
        {"value": 1.5},
        {"value": 2, **source},
        {"value": 3.25, **source, "source_name": "Phone", "source_record_id": "r2"},
        {"value": 4, "period_start": "2026-11-12T09:00:00Z", "period_end": "2026-11-12T09:01:30Z"},
        {"value": True},
        {},
    ]
    results = []
    # Every type comes back after the others, so later readings reuse what earlier ones built.
    for number, (fields, measurement) in enumerate((f, m) for f in variants * 2 for m in types):
        tags = {"device-id": f"p{number}", "device-id-reference": f"Patient/p{number}", "version": version}
        timestamp = f"2026-11-12T09:00:00.{number:06}Z"
        built = shared.build_fhir_from_telemetry(fields=fields, tags=tags, measurement=measurement, timestamp=timestamp)
        raw = {**tags, **fields, "__measurement__": measurement, "__timestamp__": timestamp}
        results.append((built, full._build_from_raw(raw)))
        # Changing a result must not reach the readings after it.
        for result in results[-1]:
            result.setdefault("valueQuantity", {})["unit"] = f"changed-{number}"
    # Compared at the end, so that a later reading must not have changed an earlier one.
    assert all(built == expected for built, expected in results)
    assert 0 < len(shared._templates) < len(results)


def test_default_mapping_resolves_to_canonical_file():
    from src.app.settings import settings

    assert settings.fhir_default_mapping_path.is_file()
    assert settings.fhir_default_mapping_path.name == "mapping.yaml"
