"""Replay from the durable journal; never treat publication as storage proof."""

import asyncio
import csv
import io
import json
import logging
import time
from urllib.parse import urlsplit

import httpx
from clickhouse_connect import get_async_client
from clickhouse_connect.driver.external import ExternalData

from .contracts import RESULT_KIND
from .crypto import verify
from .metrics import STORAGE_UNVERIFIED
from .pipeline import ProcessingResult

logger = logging.getLogger(__name__)

# Server-side limit for one receipt batch query. The client waits slightly longer so
# ClickHouse, not the client, ends a slow query and reports why.
RECEIPT_QUERY_SECONDS = 8
RECEIPT_CLIENT_SECONDS = RECEIPT_QUERY_SECONDS + 2
INFLUXDB_POLL_SECONDS = 5
# Jobs or results per database transaction.
BATCH_SIZE = 200


class Worker:
    def __init__(self, repository, gateway, settings):
        self.repo, self.gateway, self.settings = repository, gateway, settings
        self.key = settings.decode_key(settings.signing_key_b64)
        self.stop = asyncio.Event()
        self.http = httpx.AsyncClient(timeout=3, follow_redirects=False)
        self.clickhouse = None

    async def run(self):
        tasks = [asyncio.create_task(fn()) for fn in (self.deliver, self.results, self.observe)]
        try:
            await self.stop.wait()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.http.aclose()
            if self.clickhouse:
                await self.clickhouse.close()

    async def deliver(self):
        next_sweep = 0
        while True:
            try:
                if time.monotonic() >= next_sweep:
                    await self.repo.recover_stalled()
                    next_sweep = time.monotonic() + 15
                jobs = await self.repo.claim_batch(BATCH_SIZE)
                if not jobs:
                    await asyncio.sleep(0.2)
                    continue
                unreadable = [job for job in jobs if job["wire"] is None]
                if unreadable:
                    logger.warning("ingestion_archive_unreadable: %d", len(unreadable))
                    await self.repo.finish_batch(unreadable, [None] * len(unreadable))
                    jobs = [job for job in jobs if job["wire"] is not None]
                brokers = [None] * len(jobs)
                try:
                    brokers = await self.gateway.publish_batch(
                        [(job["topic"], job["record_id"], job["wire"]) for job in jobs]
                    )
                except Exception as error:
                    logger.warning("ingestion_broker_delivery_failed: %s", type(error).__name__)
                else:
                    if failed := brokers.count(None):
                        logger.warning("ingestion_broker_delivery_failed: %d", failed)
                await self.repo.finish_batch(jobs, brokers)
            except Exception as error:
                logger.warning("ingestion_delivery_worker_unavailable: %s", type(error).__name__)
                await asyncio.sleep(1)

    def trusted_result(self, message):
        try:
            result = ProcessingResult.model_validate(verify(message.value(), self.key, RESULT_KIND))
        except (ValueError, KeyError, TypeError):
            # Poison messages must not stop this consumer. Log no health payload.
            logger.warning("ingestion_untrusted_result")
            return None
        return result.model_dump(mode="json", exclude_none=True)

    async def results(self):
        messages = []
        while True:
            try:
                if not messages:
                    messages = await self.gateway.poll_batch(BATCH_SIZE)
                if not messages:
                    await asyncio.sleep(0.05)
                    continue
                results = [result for message in messages if (result := self.trusted_result(message))]
                if results:
                    await self.repo.apply_results(results)
                # Commit only after the database transaction, or deliberate rejection.
                try:
                    await self.gateway.commit(messages)
                finally:
                    # A failed commit after a database commit can be replayed safely.
                    messages = []
            except Exception as error:
                logger.warning("ingestion_result_worker_unavailable: %s", type(error).__name__)
                await asyncio.sleep(1)

    async def storage_observed(self, row):
        timestamp = row["timestamp_ns"]
        query = (
            f"from(bucket: {json.dumps(self.settings.influxdb_bucket)}) "
            f"|> range(start: time(v: {timestamp}), stop: time(v: {timestamp + 1})) "
            '|> filter(fn: (r) => r._field == "ingestion_output_sha256" '
            f'and r._value == "{row["output_sha256"]}") |> limit(n: 1)'
        )
        async with self.http.stream(
            "POST",
            self.settings.influxdb_url.rstrip("/") + "/api/v2/query",
            params={"org": self.settings.influxdb_org},
            headers={"Authorization": "Token " + self.settings.influxdb_token, "Accept": "application/csv"},
            json={"query": query},
        ) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > 64_000:
                    raise ValueError("Storage observation response is too large")
        lines = (line for line in io.StringIO(body.decode()) if not line.startswith("#"))
        return any(record.get("_value") == row["output_sha256"] for record in csv.DictReader(lines))

    async def connect_clickhouse(self):
        """Connect on first use; a failed attempt is repeated with the next batch."""
        if self.clickhouse is None:
            url = self.settings.clickhouse_receipt_url
            self.clickhouse = await get_async_client(
                dsn=url,
                interface=urlsplit(url).scheme,
                username=self.settings.clickhouse_receipt_user,
                password=self.settings.clickhouse_receipt_password,
                connect_timeout=3,
                send_receive_timeout=RECEIPT_CLIENT_SECONDS,
                settings={"max_execution_time": RECEIPT_QUERY_SECONDS},
                autogenerate_session_id=False,
            )
        return self.clickhouse

    async def clickhouse_observed_batch(self, rows):
        """Return the ids of rows whose single delivery is stored with the expected hash and time.

        One request covers the whole batch. The rows travel as an external table so the
        request size does not depend on the URL length limit.
        """
        wanted = "".join(f"{row['id']}\t{row['output_sha256']}\t{row['timestamp_ns']}\n" for row in rows)
        query = """
            SELECT receipt_id
            FROM analytics.receipt_index
            WHERE receipt_id IN (SELECT receipt_id FROM wanted)
            GROUP BY receipt_id
            HAVING uniqExact(delivery_id) = 1
                AND countIf(
                    (receipt_id, output_sha256, storage_time_ns) NOT IN (SELECT receipt_id, toFixedString(unhex(hash), 32), ts FROM wanted)
                    OR source_row != 0 OR source_row_count != 1
                ) = 0
        """
        client = await self.connect_clickhouse()
        result = await client.query(
            query,
            external_data=ExternalData(
                file_name="wanted",
                data=wanted.encode(),
                fmt="TabSeparated",
                structure="receipt_id UUID, hash String, ts Int64",
            ),
        )
        return {receipt_id for (receipt_id,) in result.result_rows}

    async def observed_rows(self, rows):
        found = await self.clickhouse_observed_batch(rows)
        return [row for row in rows if row["id"] in found]

    async def observe(self):
        if self.settings.telemetry_storage_backend == "clickhouse":
            await self.observe_clickhouse()
        else:
            await self.observe_influxdb()

    async def observe_influxdb(self):
        while True:
            try:
                if self.settings.influxdb_token:
                    for row in await self.repo.unconfirmed():
                        if await self.storage_observed(row):
                            await self.repo.confirm_storage_batch([row])
            except Exception as error:
                # Exception messages can contain query text or row values.
                logger.warning("ingestion_storage_observation_unavailable: %s", type(error).__name__)
            await asyncio.sleep(INFLUXDB_POLL_SECONDS)

    async def observe_clickhouse(self):
        batch_size = self.settings.observation_batch_size
        while True:
            full = False
            try:
                expired = await self.repo.give_up_unverified(self.settings.observation_give_up_seconds)
                if expired:
                    STORAGE_UNVERIFIED.inc(expired)
                    logger.warning("ingestion_storage_unverified: %d", expired)
                rows = await self.repo.unconfirmed(
                    batch_size, self.settings.observation_retry_seconds, self.settings.observation_retry_max_seconds
                )
                if rows:
                    await self.repo.confirm_storage_batch(await self.observed_rows(rows))
                # Set only after a successful pass, so a failure always waits for the poll interval.
                full = len(rows) == batch_size
            except Exception as error:
                # Exception messages can contain query text or row values.
                logger.warning("ingestion_storage_observation_unavailable: %s", type(error).__name__)
            await asyncio.sleep(0 if full else self.settings.observation_poll_seconds)
