import asyncio
import copy
import json
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from psycopg import AsyncConnection

from app.contracts import INPUT_KIND, Conflict, parse_upload
from app.crypto import verify
from app.repository import Repository
from app.worker import Worker

pytestmark = pytest.mark.integration


async def accept(repo, batch, claims, key=None):
    return await repo.accept(parse_upload(json.dumps(batch).encode(), claims, key, repo.settings))


async def claim(repo):
    jobs = await repo.claim_batch(1)
    return jobs[0] if jobs else None


async def finish(repo, job, broker):
    await repo.finish_batch([job], [broker])


async def apply(repo, result):
    [outcome] = await repo.apply_results([result])
    return outcome


async def event_codes():
    """The runtime role cannot read the event log, so use the migration login."""
    async with await AsyncConnection.connect(os.environ["INGEST_TEST_DATABASE_URL"]) as conn:
        rows = await (await conn.execute("SELECT code FROM ingestion.events ORDER BY code")).fetchall()
    return [code for (code,) in rows]


async def result_for(repo, record_id, line=None, error=None):
    async with repo.pool.connection() as conn:
        row = await (
            await conn.execute(
                "SELECT r.*,u.participant_id FROM ingestion.records r "
                "JOIN ingestion.uploads u ON u.id=r.first_upload_id WHERE r.id=%s",
                (record_id,),
            )
        ).fetchone()
    body = {
        "recordId": str(record_id),
        "generation": row["generation"],
        "inputSha256": row["input_sha256"],
        "mapperVersion": "a" * 64,
        "status": "rejected" if error else "normalized",
    }
    if error:
        body["errorCode"] = error
    else:
        body["lineProtocol"] = (
            line
            or f"heart-rate,device-id-reference=Patient/{row['participant_id']} "
            "value=72.12345678901234 1793355300000000000"
        )
    return body


async def test_concurrent_owner_retries_advance_a_rejected_record_only_once(repository, batch, claims):
    upload_id, _ = await accept(repository, batch, claims)
    job = await claim(repository)
    await apply(repository, await result_for(repository, job["record_id"], error="synthetic_rejection"))
    results = await asyncio.gather(repository.retry(upload_id, claims), repository.retry(upload_id, claims))
    assert sorted(results) == [0, 1]
    async with repository.pool.connection() as conn:
        row = await (await conn.execute("SELECT generation,outcome FROM ingestion.records")).fetchone()
        assert row == {"generation": 2, "outcome": "pending"}


async def test_committed_archive_survives_repository_reopen(repository, batch, claims):
    raw = json.dumps(batch, indent=2).encode()
    upload_id, _ = await repository.accept(parse_upload(raw, claims, None, repository.settings))
    async with repository.pool.connection() as conn:
        row = await (await conn.execute("SELECT * FROM ingestion.uploads WHERE id=%s", (upload_id,))).fetchone()
        assert bytes(row["raw_ciphertext"]) != raw
        assert repository.cipher.open(row["archive_key_id"], row["raw_ciphertext"], "upload:" + upload_id) == raw
    await repository.close()
    reopened = Repository(repository.settings, repository.cipher)
    await reopened.open()
    try:
        receipt = await reopened.receipt(upload_id, claims)
        assert receipt["status"] == "archived" and receipt["brokerConfirmedCount"] == 0
        assert await claim(reopened) is not None
    finally:
        await reopened.close()


async def test_concurrent_same_key_produces_one_archive_and_one_job(repository, batch, claims):
    results = await asyncio.gather(*(accept(repository, batch, claims, "retry-42") for _ in range(6)))
    assert len({r[0] for r in results}) == 1
    assert sum(not r[1] for r in results) == 1
    assert await claim(repository) is not None
    assert await claim(repository) is None


async def test_changed_bytes_with_same_key_are_rejected(repository, batch, claims):
    upload_id, _ = await accept(repository, batch, claims, "retry-42")
    batch["timestamp"] = "2026-10-30T12:00:00Z"
    with pytest.raises(Conflict):
        await accept(repository, batch, claims, "retry-42")
    assert (await repository.receipt(upload_id, claims))["recordCount"] == 1


async def test_new_upload_reuses_source_record_but_keeps_both_archives(repository, batch, claims):
    first, _ = await accept(repository, batch, claims)
    batch["timestamp"] = "2026-10-30T12:00:00Z"
    second, _ = await accept(repository, batch, claims)
    assert first != second
    async with repository.pool.connection() as conn:
        assert (await (await conn.execute("SELECT count(*) AS n FROM ingestion.records")).fetchone())["n"] == 1
        assert (await (await conn.execute("SELECT count(*) AS n FROM ingestion.uploads")).fetchone())["n"] == 2


async def test_source_conflict_rolls_back_the_whole_batch(repository, batch, claims):
    await accept(repository, batch, claims)
    batch["measurements"]["instantaneous"][0]["value"] = 75
    other = copy.deepcopy(batch["measurements"]["instantaneous"][0])
    other["sourceRecordId"] = "new-reading"
    batch["measurements"]["instantaneous"].insert(0, other)
    with pytest.raises(Conflict):
        await accept(repository, batch, claims)
    async with repository.pool.connection() as conn:
        assert (await (await conn.execute("SELECT count(*) AS n FROM ingestion.records")).fetchone())["n"] == 1
        assert (await (await conn.execute("SELECT count(*) AS n FROM ingestion.uploads")).fetchone())["n"] == 1


async def test_case_and_participant_scope_cannot_read_or_retry_another_upload(repository, batch, claims):
    upload_id, _ = await accept(repository, batch, claims)
    for field in ("caseId", "patientId"):
        other = {**claims, field: str(uuid4())}
        assert await repository.receipt(upload_id, other) is None
        assert await repository.retry(upload_id, other) is None


async def test_worker_keeps_sender_and_attested_participant_separate(repository, batch, claims):
    await accept(repository, batch, claims)
    job = await claim(repository)
    body = verify(job["wire"], repository.settings.decode_key(repository.settings.signing_key_b64), INPUT_KIND)
    assert body["data"]["deviceInfo"]["deviceId"] == "phone-installation-9"
    assert body["data"]["participantId"] == claims["patientId"]
    assert body["identityMode"] == "source-record"


async def test_expired_lease_is_reclaimed_and_old_worker_cannot_confirm_it(repository, batch, claims):
    await accept(repository, batch, claims)
    first = await claim(repository)
    async with repository.pool.connection() as conn:
        await conn.execute("UPDATE ingestion.outbox SET lease_until=clock_timestamp()-interval '1 second'")
    second = await claim(repository)
    assert first["lease_id"] != second["lease_id"]
    await finish(repository, first, (0, 12))
    async with repository.pool.connection() as conn:
        row = await (await conn.execute("SELECT state,lease_id FROM ingestion.outbox")).fetchone()
        assert row["state"] == "leased" and row["lease_id"] == second["lease_id"]
    await finish(repository, second, (0, 13))


async def test_results_are_idempotent_and_publication_is_not_storage_proof(repository, batch, claims):
    upload_id, _ = await accept(repository, batch, claims)
    job = await claim(repository)
    await finish(repository, job, (0, 1))
    result = await result_for(repository, job["record_id"])
    assert await apply(repository, result) == "normalized"
    assert await apply(repository, result) == "duplicate"
    projection = await claim(repository)
    assert projection["stage"] == "projection"
    wire = projection["wire"].decode()
    prefix, rest = wire.split(" ", 1)
    assert "ingestion-source=" in prefix and "ingestion_record_id=" not in prefix
    assert 'ingestion_record_id="' in rest and 'ingestion_raw_sha256="' in rest
    await finish(repository, projection, (1, 2))
    receipt = await repository.receipt(upload_id, claims)
    assert receipt["normalizedCount"] == 1 and receipt["storedConfirmedCount"] == 0
    row = (await repository.unconfirmed())[0]
    assert await repository.confirm_storage_batch([row]) == 1
    assert (await repository.receipt(upload_id, claims))["storedConfirmedCount"] == 1


async def test_distinct_source_records_cannot_overwrite_the_same_database_point(repository, batch, claims):
    upload_id, _ = await accept(repository, batch, claims)
    batch["measurements"]["instantaneous"][0]["sourceRecordId"] = "different-record-same-instant"
    await accept(repository, batch, claims)
    first, second = await claim(repository), await claim(repository)
    assert await apply(repository, await result_for(repository, first["record_id"])) == "normalized"
    assert await apply(repository, await result_for(repository, second["record_id"])) == "rejected"
    async with repository.pool.connection() as conn:
        row = await (
            await conn.execute("SELECT error_code FROM ingestion.records WHERE id=%s", (second["record_id"],))
        ).fetchone()
        assert row["error_code"] == "projection_collision"


async def test_two_sources_can_report_the_same_time_without_overwriting(repository, batch, claims):
    await accept(repository, batch, claims)
    batch["sourceId"] = "provider-account-other"
    await accept(repository, batch, claims)
    first, second = await claim(repository), await claim(repository)
    assert await apply(repository, await result_for(repository, first["record_id"])) == "normalized"
    assert await apply(repository, await result_for(repository, second["record_id"])) == "normalized"


async def test_retry_fences_old_processing_generation(repository, batch, claims):
    upload_id, _ = await accept(repository, batch, claims)
    job = await claim(repository)
    old = await result_for(repository, job["record_id"])
    await apply(repository, await result_for(repository, job["record_id"], error="mapping_failed"))
    assert await repository.retry(upload_id, claims) == 1
    assert await apply(repository, old) == "stale"
    new = await claim(repository)
    assert new["generation"] == 2
    assert await apply(repository, await result_for(repository, new["record_id"])) == "normalized"
    assert await repository.retry(upload_id, claims) == 0


async def test_lost_processing_result_is_replayed_from_the_archive(repository, batch, claims):
    await accept(repository, batch, claims)
    job = await claim(repository)
    await finish(repository, job, (0, 10))
    async with repository.pool.connection() as conn:
        await conn.execute("UPDATE ingestion.outbox SET updated_at=clock_timestamp()-interval '1 hour'")
    await repository.recover_stalled()
    replay = await claim(repository)
    assert replay["wire"] == job["wire"]
    assert replay["record_id"] == job["record_id"] and replay["generation"] == job["generation"]


@pytest.mark.parametrize("stage", ["raw", "projection"])
async def test_unanswered_records_are_sent_again_at_growing_intervals(repository, batch, claims, stage):
    await accept(repository, batch, claims)
    job = await claim(repository)
    if stage == "projection":
        await finish(repository, job, (0, 0))
        await apply(repository, await result_for(repository, job["record_id"]))
        job = await claim(repository)

    async def recover_after(seconds):
        async with repository.pool.connection() as conn:
            await conn.execute(
                "UPDATE ingestion.outbox SET updated_at=clock_timestamp()-%s*interval '1 second' WHERE stage=%s",
                (seconds, stage),
            )
        await repository.recover_stalled()
        return await claim(repository)

    wait = repository.settings.replay_seconds
    for attempt in range(1, repository.settings.max_attempts):
        await finish(repository, job, (0, attempt))
        assert await recover_after(wait - 10) is None
        job = await recover_after(wait + 10)
        assert job["stage"] == stage
        wait *= 2
    await finish(repository, job, (0, attempt + 1))
    assert await recover_after(wait + 10) is None
    async with repository.pool.connection() as conn:
        row = await (await conn.execute("SELECT state FROM ingestion.outbox WHERE stage=%s", (stage,))).fetchone()
    assert row["state"] == "blocked"


async def test_conflicting_processor_version_is_visible_without_overwriting_a_result(repository, batch, claims):
    upload_id, _ = await accept(repository, batch, claims)
    job = await claim(repository)
    first = await result_for(repository, job["record_id"])
    await apply(repository, first)
    assert await apply(repository, {**first, "mapperVersion": "b" * 64}) == "conflict"
    assert (await repository.receipt(upload_id, claims))["conflictCount"] == 1
    async with repository.pool.connection() as conn:
        row = await (await conn.execute("SELECT mapper_version FROM ingestion.records")).fetchone()
        assert row["mapper_version"] == "a" * 64


async def test_normalized_projection_requires_the_accepted_patient(repository, batch, claims):
    upload_id, _ = await accept(repository, batch, claims)
    job = await claim(repository)
    result = await result_for(
        repository,
        job["record_id"],
        line=f"heart-rate,device-id-reference=Patient/{uuid4()} value=72 1793355300000000000",
    )
    await apply(repository, result)
    assert (await repository.receipt(upload_id, claims))["rejectedCount"] == 1
    assert await claim(repository) is None


async def test_missing_old_points_do_not_starve_new_storage_observations(repository, batch, claims):
    point = batch["measurements"]["instantaneous"][0]
    batch["measurements"]["instantaneous"] = [{**point, "sourceRecordId": f"reading-{i}"} for i in range(17)]
    await accept(repository, batch, claims)
    jobs = [await claim(repository) for _ in range(17)]
    for index, job in enumerate(jobs):
        await apply(
            repository,
            await result_for(
                repository,
                job["record_id"],
                line=f"heart-rate,device-id-reference=Patient/{claims['patientId']} value=72 {1793355300000000000 + index}",
            ),
        )
    for _ in range(17):
        await finish(repository, await claim(repository), (0, 42))
    first = await repository.unconfirmed()
    second = await repository.unconfirmed()
    assert len(first) == 16 and len(second) == 1
    assert {r["id"] for r in first}.isdisjoint({r["id"] for r in second})


async def _normalized_records(repository, batch, claims, count):
    point = batch["measurements"]["instantaneous"][0]
    batch["measurements"]["instantaneous"] = [{**point, "sourceRecordId": f"reading-{i}"} for i in range(count)]
    upload_id, _ = await accept(repository, batch, claims)
    jobs = [await claim(repository) for _ in range(count)]
    for index, job in enumerate(jobs):
        await apply(
            repository,
            await result_for(
                repository,
                job["record_id"],
                line=f"heart-rate,device-id-reference=Patient/{claims['patientId']} value=72 {1793355300000000000 + index}",
            ),
        )
    for _ in range(count):
        await finish(repository, await claim(repository), (0, 42))
    return upload_id


async def test_batch_confirmation_marks_every_observed_record_with_one_event_each(repository, batch, claims):
    upload_id = await _normalized_records(repository, batch, claims, 40)
    rows = await repository.unconfirmed(100, 60)
    assert len(rows) == 40
    assert await repository.confirm_storage_batch(rows) == 40
    assert await repository.confirm_storage_batch(rows) == 0
    assert (await repository.receipt(upload_id, claims))["storedConfirmedCount"] == 40
    # The runtime role cannot read the event log, so count with the migration login.
    async with await AsyncConnection.connect(os.environ["INGEST_TEST_DATABASE_URL"]) as conn:
        events = await (
            await conn.execute("SELECT count(*) FROM ingestion.events WHERE code='storage_observed'")
        ).fetchone()
    assert events[0] == 40


async def test_batch_confirmation_ignores_a_row_whose_hash_changed_and_an_empty_batch(repository, batch, claims):
    upload_id = await _normalized_records(repository, batch, claims, 3)
    rows = await repository.unconfirmed(10, 60)
    stale = {**rows[0], "output_sha256": "0" * 64}
    assert await repository.confirm_storage_batch([stale, *rows[1:]]) == 2
    assert await repository.confirm_storage_batch([]) == 0
    assert (await repository.receipt(upload_id, claims))["storedConfirmedCount"] == 2


async def test_unconfirmed_defers_rows_for_the_requested_interval_and_honours_the_limit(repository, batch, claims):
    await _normalized_records(repository, batch, claims, 5)
    assert len(await repository.unconfirmed(3, 60)) == 3
    assert len(await repository.unconfirmed(10, 60)) == 2
    assert await repository.unconfirmed(10, 60) == []
    async with repository.pool.connection() as conn:
        await conn.execute("UPDATE ingestion.records SET next_observation_at=clock_timestamp()-interval '1 second'")
    assert len(await repository.unconfirmed(10, 0.5)) == 5


async def test_older_records_wait_longer_between_checks_up_to_the_maximum(repository, batch, claims):
    await _normalized_records(repository, batch, claims, 3)
    async with repository.pool.connection() as conn:
        ages = {"1 second": 0, "40 seconds": 1, "1 hour": 2}
        ids = [r["id"] for r in await (await conn.execute("SELECT id FROM ingestion.records ORDER BY id")).fetchall()]
        for age, index in ages.items():
            await conn.execute(
                "UPDATE ingestion.records SET updated_at=clock_timestamp()-%s::interval WHERE id=%s", (age, ids[index])
            )
    assert len(await repository.unconfirmed(10, 1, 30)) == 3
    async with repository.pool.connection() as conn:
        rows = await (
            await conn.execute(
                "SELECT round(extract(epoch FROM next_observation_at - clock_timestamp())) AS wait "
                "FROM ingestion.records ORDER BY updated_at DESC"
            )
        ).fetchall()
    # Youngest waits the minimum, the 40 second record about a quarter of its age, the oldest the maximum.
    assert [row["wait"] for row in rows] == [1, 10, 30]


async def test_parallel_importers_never_claim_the_same_record(repository, batch, claims):
    await _normalized_records(repository, batch, claims, 60)
    second = Repository(repository.settings, repository.cipher)
    await second.open()
    try:
        claimed = []
        while True:
            pages = await asyncio.gather(*(repo.unconfirmed(7, 60) for repo in (repository, second) * 2))
            if not any(pages):
                break
            claimed.extend(row["id"] for page in pages for row in page)
    finally:
        await second.close()
    assert len(claimed) == 60
    assert len(set(claimed)) == 60, "a record was claimed by two importers"


async def test_records_past_the_give_up_age_are_no_longer_checked(repository, batch, claims):
    await _normalized_records(repository, batch, claims, 3)
    async with repository.pool.connection() as conn:
        ids = [r["id"] for r in await (await conn.execute("SELECT id FROM ingestion.records ORDER BY id")).fetchall()]
        await conn.execute(
            "UPDATE ingestion.records SET updated_at=clock_timestamp()-interval '8 days' WHERE id=ANY(%s)", (ids[:2],)
        )
    assert await repository.give_up_unverified(7 * 86400) == 2
    assert await repository.give_up_unverified(7 * 86400) == 0
    assert [r["id"] for r in await repository.unconfirmed(10, 60)] == [ids[2]]
    async with await AsyncConnection.connect(os.environ["INGEST_TEST_DATABASE_URL"]) as conn:
        events = await (
            await conn.execute("SELECT count(*) FROM ingestion.events WHERE code='storage_unverified'")
        ).fetchone()
    assert events[0] == 2


def _readings(batch, count):
    point = batch["measurements"]["instantaneous"][0]
    batch["measurements"]["instantaneous"] = [{**point, "sourceRecordId": f"reading-{i}"} for i in range(count)]


async def test_batches_are_claimed_once_and_finished_individually(repository, batch, claims):
    _readings(batch, 5)
    await accept(repository, batch, claims)
    first, second = await asyncio.gather(repository.claim_batch(3), repository.claim_batch(3))
    jobs = first + second
    assert len({job["record_id"] for job in jobs}) == len(jobs) == 5
    assert await repository.claim_batch(3) == []
    await repository.finish_batch(jobs, [(0, 7), None, (1, 0), None, (2, 3)])
    async with repository.pool.connection() as conn:
        rows = await (
            await conn.execute(
                "SELECT record_id,state,broker_offset,error_code,available_at>clock_timestamp() AS later "
                "FROM ingestion.outbox"
            )
        ).fetchall()
    stored = {row["record_id"]: row for row in rows}
    assert [stored[job["record_id"]]["state"] for job in jobs] == [
        "confirmed",
        "pending",
        "confirmed",
        "pending",
        "confirmed",
    ]
    assert stored[jobs[2]["record_id"]]["broker_offset"] == 0
    retry = stored[jobs[1]["record_id"]]
    assert retry["error_code"] == "broker_delivery_failed" and retry["later"]
    codes = await event_codes()
    assert codes.count("raw_broker_confirmed") == 3 and codes.count("raw_delivery_failed") == 2


async def test_a_job_is_blocked_after_its_last_attempt(repository, batch, claims):
    upload_id, _ = await accept(repository, batch, claims)
    job = await claim(repository)
    await repository.finish_batch([{**job, "attempts": repository.settings.max_attempts - 1}], [None])
    assert (await repository.receipt(upload_id, claims))["processingState"] == "blocked"


@pytest.mark.parametrize("stage", ["raw", "projection"])
async def test_an_unreadable_record_does_not_hold_back_its_batch(repository, batch, claims, caplog, stage):
    _readings(batch, 3)
    await accept(repository, batch, claims)
    column = "payload_ciphertext"
    if stage == "projection":
        column = "output_ciphertext"
        line = "heart-rate,device-id-reference=Patient/{} value=72 {}"
        jobs = await repository.claim_batch(3)
        results = [
            await result_for(repository, job["record_id"], line=line.format(claims["patientId"], 10**18 + index))
            for index, job in enumerate(jobs)
        ]
        assert await repository.apply_results(results) == ["normalized"] * 3
    # The runtime role cannot change the archive.
    async with await AsyncConnection.connect(os.environ["INGEST_TEST_DATABASE_URL"]) as conn:
        [broken] = await (
            await conn.execute(
                f"UPDATE ingestion.records SET {column}='\\x00'::bytea || {column} "
                "WHERE id=(SELECT min(id::text)::uuid FROM ingestion.records) RETURNING id"
            )
        ).fetchone()
    sent = []

    async def publish_batch(messages):
        sent.extend(record_id for _, record_id, _ in messages)
        return [(0, offset) for offset in range(len(messages))]

    worker = Worker(repository, SimpleNamespace(publish_batch=publish_batch), repository.settings)
    delivery = asyncio.create_task(worker.deliver())
    try:
        async with repository.pool.connection() as conn, asyncio.timeout(10):
            open_jobs = True
            while open_jobs:
                await asyncio.sleep(0.05)
                rows = await (
                    await conn.execute(
                        "SELECT record_id,state,error_code,attempts,available_at>clock_timestamp() AS later "
                        "FROM ingestion.outbox WHERE stage=%s",
                        (stage,),
                    )
                ).fetchall()
                await conn.commit()
                open_jobs = any(row["state"] == "leased" or not row["attempts"] for row in rows)
    finally:
        delivery.cancel()
        await asyncio.gather(delivery, return_exceptions=True)
        await worker.http.aclose()
    stored = {row.pop("record_id"): row for row in rows}
    failed = stored.pop(broken)
    assert failed == {"state": "pending", "error_code": "archive_unreadable", "attempts": 1, "later": True}
    assert [row["state"] for row in stored.values()] == ["confirmed"] * 2
    assert sorted(sent) == sorted(stored)
    assert "ingestion_archive_unreadable: 1" in caplog.text and str(broken) not in caplog.text


async def test_one_batch_of_results_can_hold_every_outcome(repository, batch, claims):
    _readings(batch, 4)
    upload_id, _ = await accept(repository, batch, claims)
    normalized, collision, rejected, stale = await repository.claim_batch(4)
    first = await result_for(repository, normalized["record_id"])
    outcomes = await repository.apply_results(
        [
            first,
            await result_for(repository, collision["record_id"]),
            await result_for(repository, rejected["record_id"], error="mapping_failed"),
            {**await result_for(repository, stale["record_id"]), "generation": 2},
            {**first, "recordId": str(uuid4())},
            first,
            {**first, "mapperVersion": "b" * 64},
            {**first, "mapperVersion": "c" * 64},
        ]
    )
    assert outcomes == ["normalized", "rejected", "rejected", "stale", "stale", "duplicate", "conflict", "conflict"]
    receipt = await repository.receipt(upload_id, claims)
    counts = [receipt[f"{name}Count"] for name in ("normalized", "rejected", "conflict")]
    assert counts == [1, 2, 1]
    assert await event_codes() == [
        "archived",
        "normalized",
        "processing_result_conflict",
        "rejected_mapping_failed",
        "rejected_projection_collision",
    ]
    assert [job["record_id"] for job in await repository.claim_batch(4)] == [normalized["record_id"]]


async def test_parallel_batches_give_a_point_to_one_record(repository, batch, claims):
    _readings(batch, 40)
    await accept(repository, batch, claims)
    jobs = await repository.claim_batch(40)
    line = "heart-rate,device-id-reference=Patient/{} value=72 {}"
    results = [
        await result_for(repository, job["record_id"], line=line.format(claims["patientId"], 10**18 + index % 20))
        for index, job in enumerate(jobs)
    ]
    outcomes = await asyncio.gather(repository.apply_results(results[:20]), repository.apply_results(results[:19:-1]))
    assert sorted(outcomes[0] + outcomes[1]) == ["normalized"] * 20 + ["rejected"] * 20


async def test_an_upload_can_mix_known_and_new_records(repository, batch, claims):
    _readings(batch, 3)
    await accept(repository, batch, claims)
    batch["timestamp"] = "2026-10-30T12:00:00Z"
    _readings(batch, 5)
    upload_id, replayed = await accept(repository, batch, claims)
    assert not replayed and (await repository.receipt(upload_id, claims))["recordCount"] == 5
    assert len(await repository.claim_batch(10)) == 5


async def test_finishing_an_old_upload_comes_before_starting_a_new_one(repository, batch, claims):
    _readings(batch, 1)
    await accept(repository, batch, claims)
    old = await claim(repository)
    _readings(batch, 3)
    await accept(repository, batch, claims)
    await apply(repository, await result_for(repository, old["record_id"]))
    assert [job["stage"] for job in await repository.claim_batch(1)] == ["projection"]
