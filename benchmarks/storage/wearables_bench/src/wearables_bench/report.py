"""Results as Markdown: one run, or two runs side by side."""

from collections.abc import Iterable, Sequence
from pathlib import Path
from statistics import median
from typing import Any

import orjson

NOTICE = (
    "Measured on one computer that ran the platform, its databases and the load generator together. "
    "Use the numbers to compare versions and to find weak spots, not to predict production."
)
UNITS = {"rate": "/s", "clients": " clients", "speed": "x"}


def read_result(path: Path) -> dict[str, Any]:
    path = path / "result.json" if path.is_dir() else path
    result = orjson.loads(path.read_bytes())
    if result.get("format") != 1:
        raise ValueError(f"{path}: not a benchmark result")
    return result


def table(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join("| " + " | ".join(str(cell).replace("|", "\\|") for cell in line) + " |" for line in lines)


def number(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:,.0f}" if abs(value) >= 100 or value == int(value) else f"{value:,.1f}"


def size(value: float) -> str:
    for unit in ("B", "KB", "MB"):
        if value < 1000:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1000
    return f"{value:.2f} GB"


def _median(values: Iterable[float | None]) -> float | None:
    known = [value for value in values if value is not None]
    return median(known) if known else None


def _settings(load: dict[str, Any]) -> str:
    if data := load.get("data"):
        return " ".join(f"{key}={value}" for key, value in data.items() if value is not None and value != 1)
    return " ".join(f"{key}={value}" for key, value in load["params"].items() if value != "")


def _limit(platform: dict[str, Any]) -> str:
    return size(platform["query_memory"]) if platform.get("query_memory") else "no limit found"


def points(result: dict[str, Any]) -> dict[tuple[Any, ...], dict[str, Any]]:
    """Every load at every swept amount, with the median over the rounds."""
    grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for step in result["steps"]:
        for position, load in enumerate(step["loads"]):
            key = (step["name"], step["step"], position)
            grouped.setdefault(key, []).append(load)
    merged = {}
    for (name, _, position), loads in grouped.items():
        first = loads[0]
        amount = f"{first['amount']:g}{UNITS[first['arrival']]}"
        # The step number would change when a scenario grows, so points are matched by what they do.
        key = (name, position, first["operation"], amount, _settings(first))
        merged[key] = {
            "requests": sum(load["requests"] for load in loads),
            "failed": sum(load["requests"] - load["ok"] + load["dropped"] for load in loads),
            "answered": _median(load["answered_per_second"] for load in loads),
            **{p: _median(load["latency_ms"].get(p) for load in loads) for p in ("p50", "p95", "p99", "max")},
            "first_byte": _median(load["first_byte_ms"].get("p50") for load in loads),
            "send_delay": _median(load["send_delay_ms"].get("p95") for load in loads),
            "bytes": _median(load["bytes_median"] for load in loads),
            "behind": first["arrival"] == "rate"
            and any(load["answered_per_second"] < 0.8 * load["offered_per_second"] for load in loads),
            "uploads": [load["uploads"] for load in loads if "uploads" in load],
            "ran_out": any(load.get("ran_out") and load["arrival"] != "speed" for load in loads),
        }
    return merged


def _notes(point: dict[str, Any]) -> str:
    notes = []
    if point["failed"]:
        notes.append(f"{point['failed']} failed")
    if point["behind"]:
        notes.append("slower than the load")
    if (point["send_delay"] or 0) > 50:
        notes.append("load generator was late")
    if point["ran_out"]:
        notes.append("ran out of uploads")
    return ", ".join(notes)


def render(result: dict[str, Any]) -> str:
    platform, host, data = result["platform"], result["host"], result["data"]
    changed = " with local changes" if platform["changed"] else ""
    parts = [
        f"# {result['scenario']['name']}",
        result["scenario"]["description"],
        f"> {NOTICE}",
        f"- Platform: `{platform['commit'][:10]}` ({platform['ref']}){changed}\n"
        f"- Started: {result['started']}, {result['repeat']} round(s), seed {result['seed']}\n"
        f"- Host: {host['system']}, Docker {host['docker']} with {host['docker_cpus']} CPUs and "
        f"{size(host['docker_memory'] or 0)}\n"
        f"- ClickHouse memory for all queries of the services: {_limit(platform)}",
    ]
    if "stopped" in result:
        parts.append(f"**{result['stopped']}.**")
    if data["patients"]:
        rows = [
            (t["table"], number(t["rows"]), size(t["bytes"]), size(t["uncompressed"]), t["parts"], t["partitions"])
            for t in data["tables"]
        ]
        parts += [
            f"## Stored data\n\n{data['patients']} patients, loaded in {data['load_seconds']} s.",
            table(("Table", "Rows", "On disk", "Uncompressed", "Parts", "Partitions"), rows),
        ]
    if types := data.get("measurements"):
        total = sum(entry["readings"] for entry in types)
        rows = [
            (entry["measurement"], number(entry["readings"]), f"{entry['readings'] / total:.1%}", entry["patients"])
            for entry in types
        ]
        parts += [
            f"{number(total)} readings of {len(types)} types:",
            table(("Type", "Readings", "Share", "Patients"), rows),
        ]
    found = points(result)
    rows = [
        (
            *(key[0], key[2], key[3], key[4], number(p["requests"]), number(p["answered"])),
            *(number(p[name]) for name in ("p50", "p95", "p99", "max")),
            *(size(p["bytes"] or 0), _notes(p)),
        )
        for key, p in found.items()
    ]
    header = (
        "Step",
        "Operation",
        "Load",
        "Settings",
        "Requests",
        "Answered/s",
        "p50",
        "p95",
        "p99",
        "Max",
        "Size",
        "Notes",
    )
    parts += [
        "## Requests\n\nLatency in milliseconds, from the planned send time to the last byte. "
        "Several rounds are combined by their median. Size is the median answer.",
        table(header, rows),
    ]
    uploads = [(key, p) for key, p in found.items() if p["uploads"]]
    if uploads:
        rows = []
        for key, p in uploads:
            states: dict[str, int] = {}
            for entry in p["uploads"]:
                for state, count in entry["states"].items():
                    states[state] = states.get(state, 0) + count
            rows.append(
                (
                    *(key[0], key[3], key[4], number(_median(u["readings_sent"] for u in p["uploads"]))),
                    number(_median(u["readings_stored"] for u in p["uploads"])),
                    number(_median(u["stored_per_second"] for u in p["uploads"])),
                    *(number(_median(u["queryable_ms"].get(q) for u in p["uploads"])) for q in ("p50", "p95", "max")),
                    number(_median(u["unfinished"] for u in p["uploads"])),
                    ", ".join(f"{count} {state}" for state, count in sorted(states.items())),
                )
            )
        header = (
            "Step",
            "Load",
            "Uploads",
            "Readings sent",
            "Stored",
            "Stored/s",
            "p50",
            "p95",
            "Max",
            "Unfinished",
            "States",
        )
        parts += [
            "## From upload to query\n\nMilliseconds from the planned send time until the readings of an upload can be "
            "queried in ClickHouse. Repeated readings are sent but stored only once. A step waits up to a minute for "
            "its uploads; times cover the finished ones only, so with unfinished uploads the real delay is longer.",
            table(header, rows),
        ]
    parts.append("## Load on the containers\n\nCPU in percent of one core, sampled about every two seconds.")
    for step in result["steps"]:
        if step["round"] or not step["containers"]:
            continue
        busy = sorted(step["containers"].items(), key=lambda item: -item[1]["cpu_mean"])[:5]
        rows = [(name, number(u["cpu_mean"]), number(u["cpu_max"]), size(u["memory_max"])) for name, u in busy]
        loads = " + ".join(f"{load['operation']} {load['amount']:g}{UNITS[load['arrival']]}" for load in step["loads"])
        parts += [f"### {step['name']}: {loads}", table(("Service", "CPU mean", "CPU max", "Memory max"), rows)]
        if step["clickhouse"]:
            rows = [
                (
                    *(q["user"], q["kind"], q["queries"], number(q["p50_ms"]), number(q["p95_ms"])),
                    *(number(q["read_rows"] / q["queries"]), size(q["memory_max"]), f"`{q['example'][:110]}`"),
                )
                for q in step["clickhouse"][:4]
            ]
            header = ("User", "Kind", "Queries", "p50 ms", "p95 ms", "Rows read each", "Memory max", "Example")
            parts.append(table(header, rows))
    return "\n\n".join(parts) + "\n"


def compare(before: dict[str, Any], after: dict[str, Any]) -> str:
    """Show both runs per point. Points that only one of them has are listed without a change."""
    old, new = points(before), points(after)
    rows = []
    for key in [*old, *(k for k in new if k not in old)]:
        a, b = old.get(key), new.get(key)
        cells: list[str] = [key[0], key[2], key[3], key[4]]
        for name in ("p50", "p95", "answered"):
            x, y = (a or {}).get(name), (b or {}).get(name)
            change = f" ({(y - x) / x:+.0%})" if x and y else ""
            cells.append(f"{number(x)} → {number(y)}{change}")
        cells.append(f"{a['failed'] if a else '-'} → {b['failed'] if b else '-'}")
        rows.append(cells)
    versions = [f"`{r['platform']['commit'][:10]}` ({r['platform']['ref']}, {r['started']})" for r in (before, after)]
    parts = [f"# {after['scenario']['name']}: {versions[0]} → {versions[1]}", f"> {NOTICE}"]
    for name, same in (
        ("scenario", before["scenario"]["source"] == after["scenario"]["source"]),
        ("host", before["host"] == after["host"]),
        ("seed", before["seed"] == after["seed"]),
        ("query memory limit", _limit(before["platform"]) == _limit(after["platform"])),
    ):
        if not same:
            parts.append(f"**The two runs used a different {name}.**")
    if min(before["repeat"], after["repeat"]) < 3:
        parts.append("Fewer than three rounds: small changes may be noise.")
    header = ("Step", "Operation", "Load", "Settings", "p50 ms", "p95 ms", "Answered/s", "Failed")
    return "\n\n".join([*parts, table(header, rows)]) + "\n"
