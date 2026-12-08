"""Generate ClickHouse-backed provisioning files from the patient dashboard layouts."""

import argparse
import json
import re
from pathlib import Path

PLUGIN = "grafana-clickhouse-datasource"
DATASOURCE = {"type": PLUGIN, "uid": "${DS_CLICKHOUSE}"}
DASHBOARDS = ("standard-dash-2026-04-11.json", "6mgt-dash-2026-04-11.json")
MEASUREMENTS = re.compile(
    r' FROM "(?P<measurement>[a-z_-]+)" '
    r'| FROM (?P<sleep_light>/\^sleep-\(light\|asleep-core\)\$/) '
    r'| FROM (?P<sleep_deep>/\^sleep-\(asleep-\)\?deep\$/) '
    r'| FROM (?P<sleep_rem>/\^sleep-\(asleep-\)\?rem\$/) '
)
AGGREGATE = re.compile(r'^SELECT (mean|sum|last)\("value"\)(?: / (60|1000))? FROM ')
CONSTANT = re.compile(r'^SELECT "value" \*0\+([1-4]) +AS "([^"]+)" FROM ')


# A parameterized view: the patient filter uses the primary key.
TABLE = "analytics.grafana_telemetry(patient = ${deviceId:sqlstring})"
TIME = (
    "storage_time_ns >= toUnixTimestamp64Nano($__fromTime_ms) "
    "AND storage_time_ns < toUnixTimestamp64Nano($__toTime_ms)"
)
SOURCE = "('' IN (${sourceKey:sqlstring}) OR source_key IN (${sourceKey:sqlstring}))"
SOURCES = f"SELECT DISTINCT source_key FROM {TABLE} WHERE {TIME} AND source_key != '' ORDER BY source_key"

PATIENTS = (
    "SELECT patient_id FROM analytics.grafana_viewable_patients ORDER BY patient_id"
)

WORKOUTS = f"""
SELECT event_time AS time, source_key AS source, measurement, value_number AS value, workout_type AS type,
    input_unit AS unit, source_name AS device, period_start, period_end, duration, distance, calories
FROM {TABLE}
WHERE {TIME} AND {SOURCE} AND measurement IN ('workout', 'workout-elapsed-time', 'polar-workout-energy')
ORDER BY time DESC LIMIT 20
""".strip()

STORED_READINGS = f"""
SELECT event_time AS time, measurement AS Measurement, value_number AS Value,
    input_unit AS Unit, source_name AS Source
FROM {TABLE}
WHERE {TIME} AND {SOURCE}
ORDER BY time DESC LIMIT 250
""".strip()


def target_query(target):
    query = " ".join(target["query"].split())
    result = {
        "datasource": DATASOURCE,
        "refId": target["refId"],
        "editorType": "sql",
        "pluginVersion": "4.24.0",
    }
    if target.get("hide"):
        result["hide"] = True
    if query.startswith('SELECT * FROM "workout" ') or query.startswith('SELECT * FROM /^(workout|'):
        return {**result, "format": 1, "rawSql": WORKOUTS}
    if query.startswith('SELECT "codeCodingDisplayZero" ') and ' FROM /.*/ ' in query:
        return {**result, "format": 1, "rawSql": STORED_READINGS}
    measurement = MEASUREMENTS.search(query)
    aggregate = AGGREGATE.match(query)
    constant = CONSTANT.match(query)
    if not measurement or not (aggregate or constant):
        raise ValueError(f"Unsupported patient panel query: {query}")

    name = measurement["measurement"]
    if name:
        names = f"'{name}'"
    elif measurement["sleep_deep"]:
        names = "'sleep-deep', 'sleep-asleep-deep'"
    elif measurement["sleep_rem"]:
        names = "'sleep-rem', 'sleep-asleep-rem'"
    else:
        names = "'sleep-light', 'sleep-asleep-core'"
    label = target.get("alias") or (constant[2] if constant else None)
    # Labels come from the checked-in dashboard JSON, not browser input.
    series = ""
    if label:
        label = label.replace("\\", "\\\\").replace("'", "\\'")
        series = f"'{label}' AS series, "
    value = "value_number"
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
        "storage_time_ns >= toUnixTimestamp64Nano(now64() - INTERVAL 1 DAY) "
        "AND storage_time_ns < toUnixTimestamp64Nano(now64())"
        if "time >= now() - 1d" in query
        else TIME
    )
    sql = f"""
SELECT {time} AS time, {series}source_key AS source, {expression} AS value
FROM {TABLE}
WHERE {bounds} AND {SOURCE} AND measurement IN ({names})
    AND isFinite({value})
{grouping}
""".strip()
    if time == "toStartOfDay(event_time)" and "fill(" in query:
        displayed_value = "coalesce(value, 0)" if "fill(0)" in query else "value"
        sql = f"""
SELECT time, series, source, {displayed_value} AS value FROM (
{sql}
ORDER BY series, source, time WITH FILL FROM toStartOfDay($__fromTime_ms)
    TO addDays(toStartOfDay(subtractMilliseconds($__toTime_ms, 1)), 1) STEP INTERVAL 1 DAY
)
WHERE series != ''
""".strip()
    sql += "\nORDER BY time, source"
    return {**result, "format": 0, "rawSql": sql}


def convert_panels(panels):
    for panel in panels:
        if panel.get("datasource", {}).get("type") == "influxdb":
            panel["datasource"] = DATASOURCE
        for index, target in enumerate(panel.get("targets", [])):
            if target.get("datasource", {}).get("type") == "influxdb":
                panel["targets"][index] = target_query(target)
                if panel["type"] == "table":
                    panel["options"]["frameIndex"] = 0
                elif "AS series" in panel["targets"][index]["rawSql"]:
                    panel["fieldConfig"]["defaults"].setdefault(
                        "displayName", "${__field.labels.series}"
                    )
        convert_panels(panel.get("panels", []))


def convert(dashboard):
    convert_panels(dashboard["panels"])
    variables = {var["name"]: var for var in dashboard["templating"]["list"]}
    variables["DS_INFLUXDB"].update(
        name="DS_CLICKHOUSE",
        current={"text": "Wearables Telemetry", "value": "wearables-telemetry"},
        query=PLUGIN,
    )
    # The view takes one patient.
    variables["deviceId"].update(
        datasource=DATASOURCE,
        query=PATIENTS,
        definition=PATIENTS,
        current={},
        multi=False,
        includeAll=False,
    )
    del variables["deviceId"]["allValue"]
    variables["sourceKey"].update(
        datasource=DATASOURCE,
        query=SOURCES,
        definition=SOURCES,
        refresh=2,
        allValue="''",
    )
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
