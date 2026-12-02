"""Verify a synthetic research release and live consent in local Docker."""

import asyncio
import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
from app.db.postgres.engine import AsyncSessionLocal
from app.db.postgres.repos.research_release import (
    authorized_generation,
    fingerprint,
    publish_release,
)
from sqlalchemy import text


async def main():
    scope, study, operator, release, generation, late_generation, left, right = [
        uuid4() for _ in range(8)
    ]
    participant_a, participant_b, participant_c = [uuid4() for _ in range(3)]
    slices = [
        (left, participant_a, 1, 0, 60),
        (left, participant_a, 1, 1, 80),
        (left, participant_b, 1, 0, 90),
        (left, participant_c, 1, 0, 70),
        (left, participant_c, 1, 1, 90),
        (right, participant_a, 1, 0, 60),
        (right, participant_a, 1, 1, 80),
        (left, participant_a, 2, 0, 420),
        (left, participant_a, 2, 1, 430),
        (left, participant_a, 3, 0, 0),
    ]
    async with httpx.AsyncClient(
        base_url=os.getenv("CLICKHOUSE_URL", "http://clickhouse:8123"),
        auth=("telemetry_admin", os.environ["CLICKHOUSE_PASSWORD"]),
        timeout=20,
    ) as client:
        docs = Path(os.getenv("RESEARCH_QUERIES", "/fixtures/queries"))

        def row(current, cohort, participant, metric, day, value):
            return {
                "generation_id": str(current),
                "scope_id": str(scope),
                "cohort_id": str(cohort),
                "participant_key": str(participant),
                "metric_id": metric,
                "metric_version": 1,
                "source_policy_version": 1,
                "calendar_policy_version": 1,
                "relative_day": day,
                "calendar_day": f"2025-01-0{day + 1}",
                "numerator": value,
                "denominator": 1,
                "valid_samples": 1,
                "expected_samples": None,
                "excluded_samples": 0,
                "source_keys": [],
                "is_valid": True,
            }

        rows = [row(generation, *features) for features in slices]
        rows += [rows[0], row(late_generation, left, participant_b, 1, 1, 94)]
        response = await client.post(
            "/",
            params={
                "query": "INSERT INTO research_release.participant_day FORMAT JSONEachRow"
            },
            content="\n".join(map(json.dumps, rows)),
        )
        response.raise_for_status()
        count, digest = await fingerprint(client, generation)
        assert count == len(slices)
        params = {
            "scope": scope,
            "study": study,
            "operator": operator,
            "release": release,
            "generation": generation,
            "count": count,
            "digest": digest,
            "code": str(scope),
            "email": f"{operator}@example.test",
        }
        enrollments = {}
        async with AsyncSessionLocal.begin() as session:
            for sql in (
                "INSERT INTO telemetry.scope VALUES (:scope, :code)",
                "INSERT INTO research.study VALUES (:scope, :study, 'trial')",
                """INSERT INTO research.study_version
                    VALUES (:scope, :study, 1, '{}', 'UTC', 'fixture', interval '30 days')""",
                """INSERT INTO control_users (id, email, is_admin, roles, status,
                    auth_version, revision, request_state, created_at, updated_at)
                    VALUES (:operator, :email, false, '[]', 'approved', 1, 1, '{}', now(), now())""",
                """INSERT INTO research.access_grant
                    (scope_id, study_id, purpose, user_id, approved_by, validity)
                    VALUES (:scope, :study, 'fixture', :operator, :operator, tstzrange(now(), NULL))""",
                """INSERT INTO research.dataset_release (id, scope_id, study_id, study_version, purpose,
                    generation_id, expected_rows, content_sha256, expires_at, manifest)
                    VALUES (:release, :scope, :study, 1, 'fixture', :generation, :count, :digest,
                        now() + interval '1 day', '{"protocol": 1, "cutoff": "synthetic"}')""",
            ):
                await session.execute(text(sql), params)
            for participant in (participant_a, participant_b, participant_c):
                patient, subject, enrollment = [uuid4() for _ in range(3)]
                enrollments[participant] = enrollment
                for sql in (
                    "INSERT INTO patients (id, charite_id, name) VALUES (:patient, :patient, 'Synthetic fixture')",
                    "INSERT INTO telemetry.subject VALUES (:scope, :subject, :patient)",
                    """INSERT INTO research.enrollment (scope_id, study_id, id, subject_key, effective, status)
                        VALUES (:scope, :study, :enrollment, :subject, tstzrange(now(), NULL), 'active')""",
                    """INSERT INTO research.release_subject VALUES
                        (:scope, :study, :release, :enrollment, :participant)""",
                    """INSERT INTO research.consent_event
                        (scope_id, study_id, enrollment_id, purpose, allowed, effective_at, actor_id)
                        VALUES (:scope, :study, :enrollment, 'fixture', true, now(), :operator)""",
                ):
                    await session.execute(
                        text(sql),
                        {
                            **params,
                            "patient": patient,
                            "subject": subject,
                            "enrollment": enrollment,
                            "participant": participant,
                        },
                    )
            assert await authorized_generation(session, release, operator) is None

        async with AsyncSessionLocal() as session:
            abandoned_snapshot = await publish_release(session, client, release)
            await session.rollback()

        async with AsyncSessionLocal.begin() as session:
            assert await authorized_generation(session, release, operator) is None
            snapshot = await publish_release(session, client, release)
            assert snapshot != abandoned_snapshot

        async with AsyncSessionLocal.begin() as session:
            assert await authorized_generation(session, release, operator) == snapshot
            assert await authorized_generation(session, release, uuid4()) is None

        async def query(name, **extra):
            sql = (docs / f"{name}.sql").read_text().rstrip().rstrip(
                ";"
            ) + " FORMAT JSONEachRow"
            inputs = {
                "generation": str(snapshot),
                "source_policy": "1",
                "calendar_policy": "1",
                **extra,
            }
            response = await client.post(
                "/",
                params={f"param_{key}": str(value) for key, value in inputs.items()},
                content=sql,
            )
            response.raise_for_status()
            return [json.loads(line) for line in response.text.splitlines()]

        rate = await query(
            "resting_heart_rate", cohort=left, metric=1, metric_version=1
        )
        assert [int(row["contributing_participants"]) for row in rate] == [3, 2]
        staged_append = await client.post(
            "/",
            params={
                "query": "INSERT INTO research_release.participant_day FORMAT JSONEachRow"
            },
            content=json.dumps(row(generation, left, uuid4(), 1, 0, 140)),
        )
        staged_append.raise_for_status()
        assert (await fingerprint(client, generation))[0] == count + 1
        assert (
            await query("resting_heart_rate", cohort=left, metric=1, metric_version=1)
            == rate
        )
        compared = await query(
            "cohort_comparison",
            left=left,
            right=right,
            metric=1,
            metric_version=1,
            min_days=2,
        )
        by_cohort = {row["cohort_id"]: row for row in compared}
        assert by_cohort[str(left)]["mean_bpm"] == 75
        assert by_cohort[str(right)]["mean_bpm"] == 70
        assert all(int(row["eligible_overlap"]) == 1 for row in compared)
        sleep = await query(
            "sleep_activity",
            cohort=left,
            sleep=2,
            sleep_version=1,
            activity=3,
            activity_version=1,
        )
        assert [row["activity_count"] for row in sleep] == [0, None]

        async with AsyncSessionLocal.begin() as session:
            await session.execute(
                text("""
                INSERT INTO research.consent_event
                    (scope_id, study_id, enrollment_id, purpose, allowed, effective_at, actor_id)
                VALUES (:scope, :study, :enrollment, 'fixture', false, now(), :operator)
            """),
                {**params, "enrollment": enrollments[participant_a]},
            )
            assert await authorized_generation(session, release, operator) is None


if __name__ == "__main__":
    asyncio.run(main())
