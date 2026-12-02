"""Publish a staged generation only after verifying its frozen feature slice."""

import hashlib
import json
from uuid import UUID, uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def fingerprint(
    client: httpx.AsyncClient,
    generation: UUID,
    allowed_participants: set[str] | None = None,
    *,
    snapshot_id: UUID | None = None,
) -> tuple[int, str]:
    digest = hashlib.sha256()
    rows = 0
    if snapshot_id is None:
        source = """
            SELECT DISTINCT * FROM research_release.participant_day
            WHERE generation_id = {id:UUID}
        """
    else:
        source = """
            SELECT * EXCEPT(snapshot_id) FROM research_release.participant_day_snapshot
            WHERE snapshot_id = {id:UUID}
        """
    sql = (
        source
        + """
        ORDER BY generation_id, scope_id, cohort_id, participant_key, metric_id, metric_version,
            source_policy_version, calendar_policy_version, relative_day, calendar_day,
            numerator, denominator, valid_samples, expected_samples, excluded_samples, source_keys, is_valid
        FORMAT JSONEachRow
    """
    )
    previous_key = None
    params = {"param_id": str(snapshot_id or generation)}

    async with client.stream("POST", "/", params=params, content=sql) as response:
        response.raise_for_status()
        async for line in response.aiter_lines():
            row = json.loads(line)
            if allowed_participants is not None and row["participant_key"] not in allowed_participants:
                raise ValueError("Staged participant is missing from the release membership")
            key = tuple(
                row[column]
                for column in (
                    "scope_id",
                    "cohort_id",
                    "participant_key",
                    "metric_id",
                    "metric_version",
                    "source_policy_version",
                    "calendar_policy_version",
                    "relative_day",
                )
            )
            if key == previous_key:
                raise ValueError("Conflicting participant-day revisions in a staged generation")
            previous_key = key
            digest.update(line.encode())
            digest.update(b"\n")
            rows += 1
    return rows, digest.hexdigest()


async def publish_release(session: AsyncSession, client: httpx.AsyncClient, release_id: UUID) -> UUID:
    """Verify a snapshot and return its query ID within the publisher's transaction."""
    current = (
        await session.execute(
            text("""
            SELECT generation_id, expected_rows, content_sha256
            FROM research.dataset_release
            WHERE id = :release AND snapshot_id IS NULL AND revoked_at IS NULL
                AND expires_at > statement_timestamp()
            FOR UPDATE
        """),
            {"release": release_id},
        )
    ).one_or_none()
    if current is None:
        raise ValueError("Release is unavailable for publication")
    generation, expected_rows, expected_digest = current
    participants = await session.scalars(
        text("SELECT participant_key FROM research.release_subject WHERE release_id = :release"),
        {"release": release_id},
    )
    # Give each attempt its own ID so that a timed-out insert or rolled-back transaction
    # cannot write into the snapshot authorized by a later attempt.
    snapshot_id = uuid4()
    copied = await client.post(
        "/",
        params={"param_snapshot": str(snapshot_id), "param_generation": str(generation), "wait_end_of_query": 1},
        content="""
            INSERT INTO research_release.participant_day_snapshot
            SELECT DISTINCT {snapshot:UUID}, *
            FROM research_release.participant_day
            WHERE generation_id = {generation:UUID}
        """,
    )
    copied.raise_for_status()
    if await fingerprint(client, generation, set(map(str, participants)), snapshot_id=snapshot_id) != (
        expected_rows,
        expected_digest,
    ):
        raise ValueError("The copied generation does not match the release manifest")
    result = await session.execute(
        text("""
            UPDATE research.dataset_release
            SET snapshot_id = :snapshot,
                verified_at = CASE WHEN published_at IS NULL THEN statement_timestamp() ELSE verified_at END,
                published_at = COALESCE(published_at, statement_timestamp())
            WHERE id = :release AND expires_at > statement_timestamp()
            RETURNING snapshot_id
        """),
        {"release": release_id, "snapshot": snapshot_id},
    )
    if result.scalar_one_or_none() is None:
        raise ValueError("Release expired during verification")
    return snapshot_id


async def authorized_generation(session: AsyncSession, release_id: UUID, authenticated_user: UUID) -> UUID | None:
    return await session.scalar(
        text("SELECT research.authorized_generation(:release, :actor)"),
        {"release": release_id, "actor": authenticated_user},
    )
