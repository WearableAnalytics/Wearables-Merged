from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from src.app.fhir import ObservationBuilder, builtin_mapping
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
    assert builtin_mapping(point()).version.startswith("2.")


@pytest.mark.asyncio
@pytest.mark.parametrize("versions", [("1.0.0", "2.0.0"), ("2.0.0", "1.0.0")])
async def test_mixed_versions_each_use_their_own_mapping(versions):
    shared = ObservationBuilder(MissingMapping())
    for version in versions:
        reading = point(tags={"version": version}, fields={"source_name": "Watch"})
        alone = await ObservationBuilder(MissingMapping()).build(reading)
        assert await shared.build(reading) == alone
        assert ("Watch" in str(alone)) == (version == "2.0.0")


def test_default_mapping_resolves_to_canonical_file():
    from src.app.settings import settings

    assert settings.fhir_default_mapping_path.is_file()
    assert settings.fhir_default_mapping_path.name == "mapping.yaml"
