"""PostgreSQL upload archive, immutable identities and leased delivery journal."""

import json
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .contracts import INPUT_KIND, Conflict
from .crypto import sign
from .projection import prepare_projection


class QuotaExceeded(Exception):
    pass


class Repository:
    def __init__(self, settings, cipher):
        self.settings, self.cipher = settings, cipher
        self.pool = AsyncConnectionPool(
            settings.database_url,
            min_size=1,
            max_size=8,
            max_waiting=32,
            timeout=5,
            open=False,
            kwargs={
                "row_factory": dict_row,
                # Plan every statement for the current table sizes. A plan from when the queue was empty
                # is slow once a backlog builds up.
                "options": "-c statement_timeout=5000 -c lock_timeout=3000 -c plan_cache_mode=force_custom_plan",
            },
        )

    async def open(self):
        await self.pool.open(wait=True, timeout=10)
        async with self.pool.connection() as conn:
            await conn.execute("SELECT id FROM ingestion.uploads LIMIT 0")
            keys = await (
                await conn.execute(
                    "SELECT archive_key_id FROM ingestion.records UNION SELECT archive_key_id FROM ingestion.uploads"
                )
            ).fetchall()
            if any(row["archive_key_id"] not in self.cipher.keys for row in keys):
                raise ValueError("An archive decryption key is missing")

    async def close(self):
        await self.pool.close()

    async def check_ready(self):
        # A reachable database alone is insufficient: the runtime must be able
        # to retain uploads and update jobs, but not edit or delete the archive.
        async with self.pool.connection() as conn:
            row = await (
                await conn.execute(
                    "SELECT has_schema_privilege(current_user,'ingestion','USAGE') "
                    "AND NOT has_schema_privilege(current_user,'ingestion','CREATE') "
                    "AND has_table_privilege('ingestion.uploads','SELECT') "
                    "AND has_table_privilege('ingestion.uploads','INSERT') "
                    "AND NOT has_table_privilege('ingestion.uploads','UPDATE,DELETE,TRUNCATE') "
                    "AND has_table_privilege('ingestion.upload_records','SELECT') "
                    "AND has_table_privilege('ingestion.upload_records','INSERT') "
                    "AND has_table_privilege('ingestion.records','SELECT') "
                    "AND has_table_privilege('ingestion.records','INSERT') "
                    "AND has_table_privilege('ingestion.records','UPDATE') "
                    "AND has_table_privilege('ingestion.outbox','SELECT') "
                    "AND has_table_privilege('ingestion.outbox','INSERT') "
                    "AND has_table_privilege('ingestion.outbox','UPDATE') "
                    "AND has_table_privilege('ingestion.events','INSERT') "
                    "AND has_sequence_privilege('ingestion.events_id_seq','USAGE') AS ready"
                )
            ).fetchone()
            if not row["ready"]:
                raise RuntimeError("Ingestion runtime permissions are not ready")

    async def event(self, conn, code, record_id=None, upload_id=None, generation=None, mapper_version=None):
        await conn.execute(
            "INSERT INTO ingestion.events (code,record_id,upload_id,generation,mapper_version) VALUES (%s,%s,%s,%s,%s)",
            (code, record_id, upload_id, generation, mapper_version),
        )

    async def accept(self, upload):
        async with self.pool.connection() as conn, conn.transaction():
            # Serialize admission within a participant/case, including rate budgets.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                (upload["case_id"] + ":" + upload["participant_id"],),
            )
            existing = await (
                await conn.execute(
                    "SELECT id,raw_sha256 FROM ingestion.uploads WHERE case_id=%s AND participant_id=%s AND request_key=%s",
                    (upload["case_id"], upload["participant_id"], upload["request_key"]),
                )
            ).fetchone()
            if existing:
                if existing["raw_sha256"] != upload["raw_sha256"]:
                    raise Conflict("An idempotency key was reused with different bytes")
                return str(existing["id"]), True
            budget = await (
                await conn.execute(
                    "SELECT count(*) AS n,coalesce(sum(raw_size),0) AS bytes FROM ingestion.uploads "
                    "WHERE case_id=%s AND participant_id=%s AND created_at > clock_timestamp()-interval '1 hour'",
                    (upload["case_id"], upload["participant_id"]),
                )
            ).fetchone()
            if budget["n"] >= 1000 or budget["bytes"] + len(upload["raw"]) > 50_000_000:
                raise QuotaExceeded()
            key_id, ciphertext = self.cipher.seal(upload["raw"], "upload:" + upload["id"])
            await conn.execute(
                "INSERT INTO ingestion.uploads "
                "(id,case_id,participant_id,request_key,raw_sha256,raw_size,archive_key_id,raw_ciphertext,reading_count) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    upload["id"],
                    upload["case_id"],
                    upload["participant_id"],
                    upload["request_key"],
                    upload["raw_sha256"],
                    len(upload["raw"]),
                    key_id,
                    ciphertext,
                    upload["reading_count"],
                ),
            )
            await self._archive_records(conn, upload)
            await self.event(conn, "archived", upload_id=upload["id"])
        # No response is returned until the transaction has committed.
        return upload["id"], False

    async def _archive_records(self, conn, upload):
        # The same order in every upload, so that concurrent uploads of one record cannot deadlock.
        records = sorted(upload["records"], key=lambda r: r["record_key"])
        sealed = [self.cipher.seal(r["payload"], "record:" + r["id"]) for r in records]
        keys = [r["record_key"] for r in records]
        await conn.execute(
            "WITH added AS (INSERT INTO ingestion.records (id,first_upload_id,record_key,input_sha256,source_key,"
            "identity_mode,archive_key_id,payload_ciphertext) SELECT id,%s,record_key,input_sha256,source_key,"
            "identity_mode,key_id,payload FROM unnest(%s::uuid[],%s::text[],%s::text[],%s::text[],%s::text[],"
            "%s::text[],%s::bytea[]) AS t(id,record_key,input_sha256,source_key,identity_mode,key_id,payload) "
            "ON CONFLICT (record_key) DO NOTHING RETURNING id) "
            "INSERT INTO ingestion.outbox (record_id,generation,stage) SELECT id,1,'raw' FROM added",
            (
                upload["id"],
                [r["id"] for r in records],
                keys,
                [r["input_sha256"] for r in records],
                [r["source_key"] for r in records],
                [r["identity_mode"] for r in records],
                [key_id for key_id, _ in sealed],
                [ciphertext for _, ciphertext in sealed],
            ),
        )
        # A new statement, because the one above cannot see records that another upload committed meanwhile.
        rows = await (
            await conn.execute(
                "SELECT id,record_key,input_sha256 FROM ingestion.records WHERE record_key=ANY(%s)", (keys,)
            )
        ).fetchall()
        stored = {row["record_key"]: row for row in rows}
        if any(stored[r["record_key"]]["input_sha256"] != r["input_sha256"] for r in records):
            raise Conflict("An immutable source record changed")
        await conn.execute(
            "INSERT INTO ingestion.upload_records SELECT %s,unnest(%s::uuid[])",
            (upload["id"], [row["id"] for row in rows]),
        )

    async def receipt(self, upload_id, claims):
        async with self.pool.connection() as conn:
            upload = await (
                await conn.execute(
                    "SELECT id,raw_sha256,reading_count FROM ingestion.uploads WHERE id=%s AND case_id=%s AND participant_id=%s",
                    (upload_id, claims["caseId"], claims["patientId"]),
                )
            ).fetchone()
            if upload is None:
                return None
            counts = await (
                await conn.execute(
                    "SELECT count(*) AS records, count(*) FILTER (WHERE r.identity_mode='source-record') AS identified, "
                    "count(*) FILTER (WHERE r.outcome='normalized') AS normalized, "
                    "count(*) FILTER (WHERE r.outcome='rejected') AS rejected, "
                    "count(*) FILTER (WHERE r.confirmed_at IS NOT NULL) AS stored, "
                    "count(*) FILTER (WHERE r.result_conflict) AS conflicts, "
                    "count(*) FILTER (WHERE o.state='confirmed') AS broker, "
                    "count(*) FILTER (WHERE o.state='blocked' OR p.state='blocked') AS blocked "
                    "FROM ingestion.upload_records ur JOIN ingestion.records r ON r.id=ur.record_id "
                    "LEFT JOIN ingestion.outbox o ON o.record_id=r.id AND o.generation=r.generation AND o.stage='raw' "
                    "LEFT JOIN ingestion.outbox p ON p.record_id=r.id AND p.generation=r.generation AND p.stage='projection' "
                    "WHERE ur.upload_id=%s",
                    (upload_id,),
                )
            ).fetchone()
            if counts["conflicts"]:
                progress = "needs-review"
            elif counts["blocked"]:
                progress = "blocked"
            elif counts["stored"] == counts["records"]:
                progress = "storage-observed"
            elif counts["rejected"] + counts["stored"] == counts["records"]:
                progress = "partially-rejected" if counts["stored"] else "rejected"
            elif counts["normalized"]:
                progress = "awaiting-storage"
            else:
                progress = "awaiting-processing" if counts["broker"] else "awaiting-delivery"
            return {
                "processingState": progress,
                "acceptanceId": str(upload["id"]),
                "rawSha256": upload["raw_sha256"],
                "status": "archived",
                "readingCount": upload["reading_count"],
                "recordCount": counts["records"],
                "sourceIdentifiedCount": counts["identified"],
                "brokerConfirmedCount": counts["broker"],
                "normalizedCount": counts["normalized"],
                "rejectedCount": counts["rejected"],
                "storedConfirmedCount": counts["stored"],
                "blockedCount": counts["blocked"],
                "conflictCount": counts["conflicts"],
                "total_messages_produced": counts["broker"],
            }

    async def claim_batch(self, limit):
        """Lease the oldest due jobs and return them with the messages to publish.

        The message is None if the archived data cannot be read, for example because its key is missing.
        """
        lease = uuid4()
        async with self.pool.connection() as conn:
            rows = await (
                await conn.execute(
                    "WITH due AS (SELECT o.record_id,o.generation,o.stage,o.attempts FROM ingestion.outbox o "
                    "JOIN ingestion.records r ON r.id=o.record_id AND r.generation=o.generation "
                    "WHERE o.available_at<=now() AND (o.state='pending' OR "
                    "(o.state='leased' AND o.lease_until<now())) AND "
                    "((o.stage='raw' AND r.outcome='pending') OR "
                    "(o.stage='projection' AND r.outcome='normalized' AND r.confirmed_at IS NULL)) "
                    "ORDER BY o.available_at FOR UPDATE OF o SKIP LOCKED LIMIT %s), "
                    "leased AS (UPDATE ingestion.outbox o SET state='leased',lease_id=%s,"
                    "lease_until=clock_timestamp()+%s*interval '1 second',attempts=o.attempts+1,"
                    "updated_at=clock_timestamp() FROM due d "
                    "WHERE o.record_id=d.record_id AND o.generation=d.generation AND o.stage=d.stage "
                    "RETURNING o.record_id,o.generation,o.stage,d.attempts) "
                    "SELECT l.*,r.first_upload_id,r.input_sha256,r.source_key,r.identity_mode,r.archive_key_id,"
                    "CASE l.stage WHEN 'raw' THEN r.payload_ciphertext ELSE r.output_ciphertext END AS ciphertext,"
                    "u.raw_sha256 FROM leased l JOIN ingestion.records r ON r.id=l.record_id "
                    "JOIN ingestion.uploads u ON u.id=r.first_upload_id",
                    (limit, lease, self.settings.lease_seconds),
                )
            ).fetchall()
        return [self._job(row, lease) for row in rows]

    def _job(self, row, lease):
        job = {name: row[name] for name in ("record_id", "generation", "stage", "attempts")} | {"lease_id": lease}
        projection = row["stage"] == "projection"
        topic = self.settings.kafka_output_topic if projection else self.settings.kafka_topic
        try:
            wire = self._output(row) if projection else self._input(row)
        except (InvalidTag, KeyError, ValueError):
            wire = None
        return {**job, "wire": wire, "topic": topic}

    def _output(self, row):
        return self.cipher.open(row["archive_key_id"], row["ciphertext"], "output:" + str(row["record_id"]))

    def _input(self, row):
        record_id = str(row["record_id"])
        body = {
            "recordId": record_id,
            "uploadId": str(row["first_upload_id"]),
            "generation": row["generation"],
            "inputSha256": row["input_sha256"],
            "rawSha256": row["raw_sha256"],
            "sourceKey": row["source_key"],
            "identityMode": row["identity_mode"],
            "data": json.loads(self.cipher.open(row["archive_key_id"], row["ciphertext"], "record:" + record_id)),
        }
        return sign(body, self.settings.decode_key(self.settings.signing_key_b64), INPUT_KIND)

    async def finish_batch(self, jobs, brokers):
        """Record each job's broker position, or schedule a retry where it is None."""
        async with self.pool.connection() as conn:
            await conn.execute(
                "WITH sent AS (SELECT * FROM unnest(%s::uuid[],%s::int[],%s::text[],%s::uuid[],%s::int[],%s::int[],"
                "%s::bigint[],%s::text[]) AS t(record_id,generation,stage,lease_id,attempts,broker_partition,broker_offset,"
                "error_code)), "
                "changed AS (UPDATE ingestion.outbox o SET state=CASE WHEN s.broker_offset IS NOT NULL THEN 'confirmed' "
                "WHEN s.attempts>=%s THEN 'blocked' ELSE 'pending' END,"
                "broker_partition=s.broker_partition,broker_offset=s.broker_offset,"
                "error_code=CASE WHEN s.broker_offset IS NULL THEN s.error_code END,lease_until=NULL,"
                "available_at=clock_timestamp()+least(2^least(s.attempts,8),300)*interval '1 second',"
                "updated_at=clock_timestamp() FROM sent s WHERE o.record_id=s.record_id AND o.generation=s.generation "
                "AND o.stage=s.stage AND o.state='leased' AND o.lease_id=s.lease_id "
                "RETURNING o.record_id,o.generation,o.stage,o.state) "
                "INSERT INTO ingestion.events (code,record_id,generation) SELECT stage || "
                "CASE state WHEN 'confirmed' THEN '_broker_confirmed' ELSE '_delivery_failed' END,record_id,generation "
                "FROM changed",
                (
                    [job["record_id"] for job in jobs],
                    [job["generation"] for job in jobs],
                    [job["stage"] for job in jobs],
                    [job["lease_id"] for job in jobs],
                    [job["attempts"] + 1 for job in jobs],
                    [broker[0] if broker else None for broker in brokers],
                    [broker[1] if broker else None for broker in brokers],
                    ["archive_unreadable" if job["wire"] is None else "broker_delivery_failed" for job in jobs],
                    self.settings.max_attempts,
                ),
            )

    async def apply_results(self, results):
        """Apply mapper results in one transaction and return what happened to each."""
        async with self.pool.connection() as conn, conn.transaction():
            found = await (
                await conn.execute(
                    "SELECT r.*,u.raw_sha256,u.participant_id FROM ingestion.records r "
                    "JOIN ingestion.uploads u ON u.id=r.first_upload_id "
                    "WHERE r.id=ANY(%s::uuid[]) ORDER BY r.id FOR UPDATE OF r",
                    ([result["recordId"] for result in results],),
                )
            ).fetchall()
            rows = {str(row["id"]): row for row in found}
            projections = [self._projection(rows.get(result["recordId"]), result) for result in results]
            point_keys = [projection[0] for projection in projections if projection]
            # Serialize the owners of a final point, in one order so that batches cannot deadlock.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(key) FROM (SELECT DISTINCT hashtextextended(point,1) AS key "
                "FROM unnest(%s::text[]) AS point ORDER BY key) AS keys",
                (point_keys,),
            )
            taken = await (
                await conn.execute(
                    "SELECT projection_key,id FROM ingestion.records WHERE projection_key=ANY(%s)", (point_keys,)
                )
            ).fetchall()
            owners = {row["projection_key"]: row["id"] for row in taken}
            outcomes, events, changed, conflicts = [], [], {}, []
            for result, projection in zip(results, projections, strict=True):
                row = rows.get(result["recordId"])
                outcome, code = self._decide(row, result, projection, owners)
                outcomes.append(outcome)
                if code:
                    events.append((code, row["id"], row["generation"], result["mapperVersion"]))
                if outcome in ("normalized", "rejected"):
                    changed[row["id"]] = row
                elif code:
                    conflicts.append(row["id"])
            await self._store_results(conn, list(changed.values()), conflicts, events)
        return outcomes

    @staticmethod
    def _projection(row, result):
        if row is None or result["status"] != "normalized":
            return None
        try:
            return prepare_projection(result["lineProtocol"], row, result["mapperVersion"])
        except (ValueError, KeyError):
            return None

    def _decide(self, row, result, projection, owners):
        """Return the outcome of a result and its event code. Updates ``row`` and ``owners`` for later results."""
        if row is None or row["generation"] != result["generation"] or row["input_sha256"] != result["inputSha256"]:
            return "stale", None
        if row["outcome"] != "pending":
            conflicting = row["outcome"] != result["status"] or row["mapper_version"] != result["mapperVersion"]
            if not conflicting and result["status"] == "normalized":
                conflicting = projection is None or projection[1] != row["output_sha256"]
            if not conflicting:
                return "duplicate", None
            first = not row["result_conflict"]
            row["result_conflict"] = True
            return "conflict", "processing_result_conflict" if first else None
        error = result.get("errorCode")
        if result["status"] == "normalized":
            if projection is None:
                error = "invalid_projection"
            elif owners.setdefault(projection[0], row["id"]) != row["id"]:
                error = "projection_collision"
        row["mapper_version"] = result["mapperVersion"]
        if error:
            row |= {"outcome": "rejected", "error_code": error}
            return "rejected", "rejected_" + error
        point_key, output_hash, wire, timestamp = projection
        _, ciphertext = self.cipher.seal(wire, "output:" + str(row["id"]), row["archive_key_id"])
        row |= {"outcome": "normalized", "projection_key": point_key, "output_sha256": output_hash}
        row |= {"output_ciphertext": ciphertext, "timestamp_ns": timestamp}
        return "normalized", "normalized"

    @staticmethod
    async def _store_results(conn, changed, conflicts, events):
        columns = ("id", "outcome", "error_code", "mapper_version", "projection_key", "output_sha256")
        columns += ("output_ciphertext", "timestamp_ns")
        await conn.execute(
            "WITH result AS (SELECT * FROM unnest(%s::uuid[],%s::text[],%s::text[],%s::text[],%s::text[],%s::text[],"
            "%s::bytea[],%s::bigint[]) AS t(id,outcome,error_code,mapper_version,projection_key,output_sha256,"
            "output_ciphertext,timestamp_ns)), changed AS (UPDATE ingestion.records r SET outcome=t.outcome,"
            "error_code=t.error_code,mapper_version=t.mapper_version,projection_key=t.projection_key,"
            "output_sha256=t.output_sha256,output_ciphertext=t.output_ciphertext,timestamp_ns=t.timestamp_ns,"
            "updated_at=clock_timestamp() FROM result t WHERE r.id=t.id "
            "RETURNING r.id,r.generation,r.outcome,r.first_upload_id) "
            # Due since the upload, so that finishing old uploads comes before starting new ones.
            "INSERT INTO ingestion.outbox (record_id,generation,stage,available_at) "
            "SELECT c.id,c.generation,'projection',u.created_at FROM changed c "
            "JOIN ingestion.uploads u ON u.id=c.first_upload_id WHERE c.outcome='normalized'",
            [[row[column] for row in changed] for column in columns],
        )
        await conn.execute("UPDATE ingestion.records SET result_conflict=true WHERE id=ANY(%s)", (conflicts,))
        await conn.execute(
            "INSERT INTO ingestion.events (code,record_id,generation,mapper_version) "
            "SELECT * FROM unnest(%s::text[],%s::uuid[],%s::int[],%s::text[])",
            [[event[k] for event in events] for k in range(4)],
        )

    async def recover_stalled(self):
        async with self.pool.connection() as conn:
            # Replay original input when a processing result was lost; replay the exact
            # stored projection when the downstream point has not been observed. The wait doubles
            # each time, because a record can also just wait in Kafka behind many others.
            await conn.execute(
                "UPDATE ingestion.outbox o SET state=CASE WHEN attempts>=%s THEN 'blocked' ELSE 'pending' END,"
                "available_at=clock_timestamp(),updated_at=clock_timestamp() FROM ingestion.records r "
                "WHERE r.id=o.record_id AND r.generation=o.generation AND o.state='confirmed' "
                "AND o.updated_at<clock_timestamp()-%s*2^(o.attempts-1)*interval '1 second' AND "
                "((o.stage='raw' AND r.outcome='pending') OR "
                "(o.stage='projection' AND r.outcome='normalized' AND r.confirmed_at IS NULL))",
                (self.settings.max_attempts, self.settings.replay_seconds),
            )

    async def retry(self, upload_id, claims):
        async with self.pool.connection() as conn, conn.transaction():
            upload = await (
                await conn.execute(
                    # Upload identity is immutable. The ordered record locks
                    # below serialize retries without granting archive UPDATE.
                    "SELECT id FROM ingestion.uploads WHERE id=%s AND case_id=%s AND participant_id=%s",
                    (upload_id, claims["caseId"], claims["patientId"]),
                )
            ).fetchone()
            if upload is None:
                return None
            records = await (
                await conn.execute(
                    "SELECT r.id,r.generation,r.outcome FROM ingestion.upload_records ur JOIN ingestion.records r ON r.id=ur.record_id "
                    "WHERE ur.upload_id=%s ORDER BY r.id FOR UPDATE OF r",
                    (upload_id,),
                )
            ).fetchall()
            retried = 0
            for row in records:
                # The participant can retry failed work, not overwrite a successful result.
                if row["outcome"] == "rejected":
                    generation = row["generation"] + 1
                    if generation > 5:
                        continue
                    await conn.execute(
                        "UPDATE ingestion.records SET generation=%s,outcome='pending',error_code=NULL,"
                        "updated_at=clock_timestamp() WHERE id=%s",
                        (generation, row["id"]),
                    )
                    await conn.execute(
                        "INSERT INTO ingestion.outbox (record_id,generation,stage) VALUES (%s,%s,'raw')",
                        (row["id"], generation),
                    )
                    await self.event(conn, "owner_retry", row["id"], upload_id, generation)
                    retried += 1
                else:
                    changed = await conn.execute(
                        "UPDATE ingestion.outbox SET state='pending',attempts=0,available_at=clock_timestamp() "
                        "WHERE record_id=%s AND generation=%s AND state='blocked'",
                        (row["id"], row["generation"]),
                    )
                    retried += changed.rowcount
            return retried

    async def unconfirmed(self, limit=16, retry_seconds=10, max_retry_seconds=10):
        """Claim due records. Older records wait longer before the next check, up to the maximum."""
        async with self.pool.connection() as conn:
            return await (
                await conn.execute(
                    "WITH candidates AS (SELECT r.id FROM ingestion.records r JOIN ingestion.outbox o "
                    "ON o.record_id=r.id AND o.generation=r.generation AND o.stage='projection' "
                    "WHERE r.outcome='normalized' AND r.confirmed_at IS NULL AND o.state='confirmed' "
                    "AND r.next_observation_at<=clock_timestamp() ORDER BY r.next_observation_at "
                    "FOR UPDATE OF r SKIP LOCKED LIMIT %s) "
                    "UPDATE ingestion.records r SET next_observation_at=clock_timestamp()+make_interval(secs => "
                    "greatest(%s::float8, least(%s::float8, 0.25*extract(epoch FROM clock_timestamp()-r.updated_at)))) "
                    "FROM candidates c WHERE r.id=c.id RETURNING r.id,r.generation,r.output_sha256,r.timestamp_ns",
                    (limit, retry_seconds, max_retry_seconds),
                )
            ).fetchall()

    async def give_up_unverified(self, max_age_seconds, limit=500):
        """Stop checking records normalized longer ago than max_age_seconds and record why."""
        async with self.pool.connection() as conn, conn.transaction():
            cursor = await conn.execute(
                "WITH stale AS (SELECT id FROM ingestion.records WHERE outcome='normalized' "
                "AND confirmed_at IS NULL AND next_observation_at<>'infinity' "
                "AND updated_at<clock_timestamp()-make_interval(secs => %s::float8) "
                "FOR UPDATE SKIP LOCKED LIMIT %s), changed AS ("
                "UPDATE ingestion.records r SET next_observation_at='infinity' FROM stale s "
                "WHERE r.id=s.id RETURNING r.id, r.generation) "
                "INSERT INTO ingestion.events (code,record_id,generation) "
                "SELECT 'storage_unverified', id, generation FROM changed",
                (max_age_seconds, limit),
            )
            return cursor.rowcount

    async def confirm_storage_batch(self, rows):
        """Mark the observed rows as stored in one transaction and return how many changed."""
        if not rows:
            return 0
        async with self.pool.connection() as conn, conn.transaction():
            cursor = await conn.execute(
                "WITH observed AS (SELECT * FROM unnest(%s::uuid[], %s::int[], %s::text[]) "
                "AS t(id, generation, output_sha256)), changed AS ("
                "UPDATE ingestion.records r SET confirmed_at=clock_timestamp() FROM observed o "
                "WHERE r.id=o.id AND r.generation=o.generation AND r.output_sha256=o.output_sha256 "
                "AND r.confirmed_at IS NULL RETURNING r.id, r.generation) "
                "INSERT INTO ingestion.events (code,record_id,generation) "
                "SELECT 'storage_observed', id, generation FROM changed",
                ([r["id"] for r in rows], [r["generation"] for r in rows], [r["output_sha256"] for r in rows]),
            )
            return cursor.rowcount
