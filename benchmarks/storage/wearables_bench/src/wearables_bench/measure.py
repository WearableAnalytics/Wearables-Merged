"""What the platform did during a step: container load, ClickHouse queries, stored data."""

import asyncio
import json
import re
import time
from collections.abc import Mapping, Sequence
from typing import Any

from .platform import Platform

UNITS = {"B": 1, "KIB": 2**10, "MIB": 2**20, "GIB": 2**30, "KB": 10**3, "MB": 10**6, "GB": 10**9}


def parse_size(text: str) -> float:
    match = re.fullmatch(r"\s*([\d.]+)\s*([A-Za-z]+)\s*", text)
    if not match:
        raise ValueError(f"Not a size: {text!r}")
    return float(match[1]) * UNITS[match[2].upper()]


class ContainerSampler:
    """Read ``docker stats`` until stopped; one reading takes one to two seconds."""

    def __init__(self, containers: Mapping[str, str]) -> None:
        self.containers = containers
        self.samples: dict[str, list[tuple[float, float]]] = {}
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> ContainerSampler:
        self._task = asyncio.create_task(self._loop())
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            process = await asyncio.create_subprocess_exec(
                *("docker", "stats", "--no-stream", "--format", "{{json .}}", *self.containers),
                stdout=asyncio.subprocess.PIPE,
            )
            output, _ = await process.communicate()
            for line in output.splitlines():
                row = json.loads(line)
                if row["CPUPerc"] == "--":
                    continue
                reading = (float(row["CPUPerc"].rstrip("%")), parse_size(row["MemUsage"].split("/")[0]))
                self.samples.setdefault(self.containers[row["Name"]], []).append(reading)

    def summary(self) -> dict[str, dict[str, float]]:
        """CPU in percent of one core, memory in bytes."""
        return {
            service: {
                "cpu_mean": round(sum(cpu for cpu, _ in values) / len(values), 1),
                "cpu_max": max(cpu for cpu, _ in values),
                "memory_max": max(memory for _, memory in values),
            }
            for service, values in sorted(self.samples.items())
        }


async def clock_offset(platform: Platform) -> float:
    """Seconds that the ClickHouse clock is ahead of this process."""
    before = time.time()
    [row] = await platform.clickhouse("SELECT toUnixTimestamp64Micro(now64(6)) AS now")
    return row["now"] / 1e6 - (before + time.time()) / 2


QUERIES = """
SELECT
    user, query_kind AS kind, count() AS queries,
    countIf(type != 'QueryFinish') AS failed,
    round(quantile(0.5)(query_duration_ms)) AS p50_ms, round(quantile(0.95)(query_duration_ms)) AS p95_ms,
    sum(query_duration_ms) AS total_ms, sum(read_rows) AS read_rows, sum(read_bytes) AS read_bytes,
    sum(result_rows) AS result_rows, max(memory_usage) AS memory_max,
    any(substring(replaceRegexpAll(query, '\\\\s+', ' '), 1, 300)) AS example
FROM system.query_log
WHERE type != 'QueryStart' AND is_initial_query AND user NOT IN ('telemetry_admin', '')
  AND event_date >= toDate(fromUnixTimestamp64Micro({since:Int64})) - 1
  AND query_start_time_microseconds >= fromUnixTimestamp64Micro({since:Int64})
  AND query_start_time_microseconds < fromUnixTimestamp64Micro({until:Int64})
GROUP BY user, normalized_query_hash, kind
ORDER BY total_ms DESC LIMIT 12
"""


async def queries(platform: Platform, begin: float, end: float, offset: float) -> list[dict[str, Any]]:
    """The most expensive ClickHouse queries of the platform between two moments, grouped by shape."""
    await platform.clickhouse("SYSTEM FLUSH LOGS query_log")
    since, until = int((begin + offset) * 1e6), int((end + offset) * 1e6)
    return await platform.clickhouse(QUERIES, since=since, until=until)


async def storage(platform: Platform) -> list[dict[str, Any]]:
    return await platform.clickhouse(
        "SELECT table, sum(rows) AS rows, sum(bytes_on_disk) AS bytes, "
        "sum(data_uncompressed_bytes) AS uncompressed, count() AS parts, uniqExact(partition) AS partitions "
        "FROM system.parts WHERE active AND database = 'analytics' GROUP BY table ORDER BY table"
    )


async def query_memory(platform: Platform) -> int | None:
    """Bytes that all ClickHouse queries of the services may use together."""
    rows = await platform.clickhouse(
        "SELECT toUInt64(value) AS bytes FROM system.settings_profile_elements "
        "WHERE setting_name = 'max_memory_usage_for_user'"
    )
    return rows[0]["bytes"] if rows else None


async def quiet(platform: Platform, timeout: float = 120) -> None:
    """Wait until ClickHouse has finished merges and abandoned queries, so that every step starts alike."""
    idle = 0
    for _ in range(int(timeout * 2)):
        [row] = await platform.clickhouse(
            "SELECT (SELECT count() FROM system.merges WHERE database = 'analytics') + "
            "(SELECT count() FROM system.processes WHERE user = 'telemetry_reader') AS running"
        )
        idle = 0 if row["running"] else idle + 1
        if idle == 4:
            return
        await asyncio.sleep(0.5)


async def landed(platform: Platform, patients: Sequence[str]) -> dict[str, tuple[int, float]]:
    """{upload id: (stored readings, time of the last one)}. A repeated reading counts for its first upload."""
    rows = await platform.clickhouse(
        "SELECT string_fields['ingestion_upload_id'] AS upload, count() AS readings, "
        "toUnixTimestamp64Micro(max(landed_at)) AS at FROM analytics.telemetry_events "
        "WHERE patient_id IN {patients:Array(UUID)} GROUP BY upload",
        patients=f"[{','.join(repr(p) for p in patients)}]",
    )
    return {row["upload"]: (row["readings"], row["at"] / 1e6) for row in rows}
