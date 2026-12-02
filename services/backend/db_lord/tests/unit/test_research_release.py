import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest

from app.db.postgres.repos.research_release import fingerprint, publish_release

pytestmark = pytest.mark.anyio

GENERATION = UUID("60000000-0000-0000-0000-000000000000")


def row(participant, day=0, **overrides):
    return {
        "generation_id": str(GENERATION),
        "scope_id": "50000000-0000-0000-0000-000000000000",
        "cohort_id": "c0000000-0000-0000-0000-000000000000",
        "participant_key": participant,
        "metric_id": 1,
        "metric_version": 1,
        "source_policy_version": 1,
        "calendar_policy_version": 1,
        "relative_day": day,
        "calendar_day": "2025-01-01",
        "numerator": 1.0,
        "denominator": 1.0,
        "valid_samples": 1,
        "expected_samples": 1,
        "excluded_samples": 0,
        "source_keys": [],
        "is_valid": True,
        **overrides,
    }


def clickhouse(rows, requests=None):
    def handle(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        if request.content.decode().lstrip().startswith("INSERT"):
            return httpx.Response(200)
        return httpx.Response(200, text="".join(json.dumps(r) + "\n" for r in rows))

    return httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="http://clickhouse")


async def test_fingerprint_is_stable_and_counts_rows():
    rows = [row("p1"), row("p2")]
    async with clickhouse(rows) as client:
        first = await fingerprint(client, GENERATION)
        second = await fingerprint(client, GENERATION, {"p1", "p2"})
    assert first == second and first[0] == 2


async def test_fingerprint_changes_with_content():
    async with clickhouse([row("p1")]) as client:
        original = await fingerprint(client, GENERATION)
    async with clickhouse([row("p1", numerator=2.0)]) as client:
        changed = await fingerprint(client, GENERATION)
    assert original[1] != changed[1]


async def test_rows_outside_the_release_membership_are_rejected():
    async with clickhouse([row("p1"), row("p3")]) as client:
        with pytest.raises(ValueError, match="membership"):
            await fingerprint(client, GENERATION, {"p1", "p2"})


async def test_conflicting_participant_day_revisions_are_rejected():
    async with clickhouse([row("p1"), row("p1", numerator=2.0)]) as client:
        with pytest.raises(ValueError, match="Conflicting"):
            await fingerprint(client, GENERATION)


class Session:
    """Answers publish_release's three statements: the release, its members and the update."""

    def __init__(self, release, members):
        self.release = release
        self.members = members
        self.updated = None

    async def execute(self, statement, params):
        if "UPDATE research.dataset_release" in str(statement):
            self.updated = params
            return SimpleNamespace(scalar_one_or_none=lambda: params["snapshot"])
        return SimpleNamespace(one_or_none=lambda: self.release)

    async def scalars(self, statement, params):
        return list(self.members)


async def test_publish_rejects_a_snapshot_that_differs_from_the_manifest():
    async with clickhouse([row("p1")]) as client:
        session = Session((GENERATION, 1, "0" * 64), ["p1"])
        with pytest.raises(ValueError, match="does not match"):
            await publish_release(session, client, uuid4())
    assert session.updated is None


async def test_publish_records_a_verified_snapshot():
    requests = []
    async with clickhouse([row("p1")], requests) as client:
        expected = await fingerprint(client, GENERATION)
        session = Session((GENERATION, *expected), ["p1"])
        snapshot = await publish_release(session, client, uuid4())
    assert session.updated["snapshot"] == snapshot
    copied = next(r for r in requests if r.content.decode().lstrip().startswith("INSERT"))
    assert copied.url.params["param_snapshot"] == str(snapshot)
    assert copied.url.params["param_generation"] == str(GENERATION)


async def test_publish_requires_an_available_release():
    async with clickhouse([]) as client:
        with pytest.raises(ValueError, match="unavailable"):
            await publish_release(Session(None, []), client, uuid4())
