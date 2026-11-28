"""Generate ClickHouse-backed provisioning files from the patient dashboard layouts."""

import argparse
import json
import re
from pathlib import Path

DATASOURCE = {"type": "grafana-clickhouse-datasource", "uid": "wearables-telemetry"}
DASHBOARDS = ("standard-dash-2026-04-11.json", "6mgt-dash-2026-04-11.json")
MEASUREMENTS = re.compile(
    r' FROM "(?P<measurement>[a-z_-]+)" | FROM /\^sleep-\(light\|asleep-core\)\$/ '
)
AGGREGATE = re.compile(r'^SELECT (mean|sum|last)\("value"\)(?: / (60|1000))? FROM ')
CONSTANT = re.compile(r'^SELECT "value" \*0\+([1-4]) +AS "([^"]+)" FROM ')


TABLE = "analytics.grafana_telemetry"
PATIENT = "patient_id = toUUIDOrNull(${deviceId:sqlstring})"
TIME = "event_time >= $__fromTime_ms AND event_time < $__toTime_ms"
SOURCE = "('' IN (${sourceKey:sqlstring}) OR source_key IN (${sourceKey:sqlstring}))"
SOURCES = f"SELECT DISTINCT source_key FROM {TABLE} WHERE {PATIENT} AND {TIME} AND source_key != '' ORDER BY source_key"

WORKOUTS = f"""
SELECT event_time AS time, source_key AS source, measurement,
    maxIf(toFloat64OrNull(value_json), field_name = 'value') AS value,
    maxIf(JSONExtractString(value_json), field_name = 'type') AS type,
    maxIf(JSONExtractString(value_json), field_name = 'input_unit') AS unit,
    maxIf(JSONExtractString(value_json), field_name = 'source_name') AS device,
    maxIf(JSONExtractString(value_json), field_name = 'period_start') AS period_start,
    maxIf(JSONExtractString(value_json), field_name = 'period_end') AS period_end,
    maxIf(toFloat64OrNull(value_json), field_name = 'duration') AS duration,
    maxIf(toFloat64OrNull(value_json), field_name = 'distance') AS distance,
    maxIf(toFloat64OrNull(value_json), field_name = 'calories') AS calories
FROM {TABLE}
WHERE {PATIENT} AND {TIME} AND {SOURCE} AND measurement IN ('workout', 'workout-elapsed-time')
GROUP BY event_time, source_key, measurement, point_id
ORDER BY time DESC LIMIT 20
""".strip()


def target_query(target, title):
    query = " ".join(target["query"].split())
    result = {
        "datasource": DATASOURCE,
        "refId": target["refId"],
        "editorType": "sql",
        "pluginVersion": "4.24.0",
    }
    if target.get("hide"):
        result["hide"] = True
    if query.startswith('SELECT * FROM "workout" '):
        return {**result, "format": 1, "rawSql": WORKOUTS}
    measurement = MEASUREMENTS.search(query)
    aggregate = AGGREGATE.match(query)
    constant = CONSTANT.match(query)
    if not measurement or not (aggregate or constant):
        raise ValueError(f"Unsupported patient panel query: {query}")

    name = measurement["measurement"]
    names = f"'{name}'" if name else "'sleep-light', 'sleep-asleep-core'"
    label = target.get("alias") or (constant[2] if constant else name) or title
    # Labels come from the checked-in dashboard JSON, not browser input.
    label = label.replace("\\", "\\\\").replace("'", "\\'")
    value = "toFloat64OrNull(value_json)"
    time = "event_time"
    grouping = ""
    if aggregate:
        operation = aggregate[1]
        expression = {
            "mean": f"avg({value})",
            "sum": f"sum({value})",
            "last": f"argMax({value}, tuple(event_time, point_id))",
        }[operation]
        if aggregate[2]:
            expression += " / " + aggregate[2]
        if "time($__interval)" in query:
            time = "$__timeInterval_ms(event_time)"
        elif "time(1d)" in query:
            time = "toStartOfDay(event_time)"
        else:
            time = "max(event_time)"
        grouping = (
            "GROUP BY source_key"
            if time == "max(event_time)"
            else "GROUP BY source_key, time"
        )
    else:
        expression = f"toFloat64({constant[1]})"

    bounds = (
        "event_time >= now() - INTERVAL 1 DAY AND event_time < now()"
        if "time >= now() - 1d" in query
        else TIME
    )
    sql = f"""
SELECT {time} AS time, concat('{label}', ' (', source_key, ')') AS series, {expression} AS value
FROM {TABLE}
WHERE {PATIENT} AND {bounds} AND {SOURCE} AND measurement IN ({names})
    AND field_name = 'value' AND isFinite({value})
{grouping}
""".strip()
    if time == "toStartOfDay(event_time)" and "fill(" in query:
        displayed_value = "coalesce(value, 0)" if "fill(0)" in query else "value"
        sql = f"""
SELECT time, series, {displayed_value} AS value FROM (
{sql}
ORDER BY series, time WITH FILL FROM toStartOfDay($__fromTime_ms)
    TO addDays(toStartOfDay(subtractMilliseconds($__toTime_ms, 1)), 1) STEP INTERVAL 1 DAY
)
WHERE series != ''
""".strip()
    sql += "\nORDER BY time, series"
    return {**result, "format": 0, "rawSql": sql}


def convert_panels(panels):
    for panel in panels:
        if panel.get("datasource", {}).get("type") == "influxdb":
            panel["datasource"] = DATASOURCE
        for index, target in enumerate(panel.get("targets", [])):
            if target.get("datasource", {}).get("type") == "influxdb":
                panel["targets"][index] = target_query(target, panel["title"])
                if panel["type"] == "table":
                    panel["options"]["frameIndex"] = 0
                elif panel["type"] == "timeseries":
                    panel["fieldConfig"]["defaults"].setdefault(
                        "displayName", "${__field.labels.series}"
                    )
        convert_panels(panel.get("panels", []))


def convert(dashboard):
    convert_panels(dashboard["panels"])
    source = next(
        var for var in dashboard["templating"]["list"] if var["name"] == "sourceKey"
    )
    source.update(
        datasource=DATASOURCE,
        query=SOURCES,
        definition=SOURCES,
        refresh=2,
        allValue="''",
    )
    dashboard["templating"]["list"] = [
        {
            "name": var["name"],
            "type": "textbox",
            "hide": 2,
            "query": "",
            "current": {"text": "", "value": ""},
        }
        if var["name"] == "deviceId"
        else var
        for var in dashboard["templating"]["list"]
        if var["name"] != "DS_INFLUXDB"
    ]
    dashboard.pop("__inputs", None)
    dashboard.pop("__requires", None)
    return dashboard


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    output = parser.parse_args().directory
    output.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parents[1] / "dashboards"
    for filename in DASHBOARDS:
        dashboard = convert(json.loads((source / filename).read_text()))
        (output / filename).write_text(json.dumps(dashboard, indent=2) + "\n")


if __name__ == "__main__":
    main()
