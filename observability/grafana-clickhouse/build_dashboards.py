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


def plugin_load():
    """For administrators: how much the plugins store, and how fast. The platform's page /admin/plugin-load shows it."""
    source = {"type": PLUGIN, "uid": "wearables-telemetry"}
    view = "analytics.grafana_plugin_load"
    in_range = "minute >= $__fromTime AND minute <= $__toTime"

    def panel(kind, title, description, box, queries, defaults, options):
        x, y, w, h = box
        return {
            "type": kind, "title": title, "description": description, "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "transparent": True, "datasource": source, "options": options,
            "targets": [
                {"datasource": source, "refId": "ABC"[n], "editorType": "sql", "format": 1 if kind == "table" else 0,
                 "pluginVersion": "4.24.0", "rawSql": sql}
                for n, sql in enumerate(queries)
            ],
            "fieldConfig": {"defaults": defaults, "overrides": []},
        }

    def over_time(title, description, box, unit, column, style):
        sql = (
            f"SELECT toStartOfInterval(minute, INTERVAL greatest(60, $__interval_s) SECOND) AS time, plugin, {column} AS value "
            f"FROM {view} WHERE {in_range} GROUP BY time, plugin ORDER BY time"
        )
        return panel(
            "timeseries", title, description, box, [sql],
            {"unit": unit, "min": 0, "displayName": "${__field.labels.plugin}", "color": {"mode": "palette-classic-by-name"},
             "noValue": "Nothing in this period", "custom": {"lineWidth": 2, "fillOpacity": 0, "spanNulls": False, **style}},
            {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
             "tooltip": {"mode": "multi", "sort": "desc"}},
        )

    bars = {"drawStyle": "bars", "fillOpacity": 70, "lineWidth": 0}
    points = {"drawStyle": "line", "showPoints": "always", "pointSize": 6}
    overview = (
        f'SELECT plugin AS "Plugin", sum(messages) AS "Messages", max(messages) AS "Most in one minute", '
        f'round(quantileExactWeighted(0.5)(store_delay_median, messages), 1) AS "Delay, median (s)", '
        f'round(max(store_delay_p95), 1) AS "Delay, 95 % (s)", max(minute) AS "Newest message" '
        f"FROM {view} WHERE {in_range} GROUP BY plugin ORDER BY plugin"
    )
    panels = [
        panel("table", "Overview of the period", "Delay: from the computation to the database. 95 %: in the slowest minute, 95 % of the messages were stored within this time.", (0, 0, 24, 5), [overview],
              {"custom": {"align": "left", "filterable": False}, "noValue": "No messages in this period"},
              {"showHeader": True, "cellHeight": "sm"}),
        over_time("Messages per minute", "Results, warnings and status messages that reached the database. For longer periods: the average.",
                  (0, 5, 24, 9), "short", "sum(messages) / (greatest(60, $__interval_s) / 60)", bars),
        over_time("From the computation to the database",
                  "95 % of the messages were stored within this time; the slowest minute counts. The database collects messages "
                  "for up to 7.5 seconds. Results that a plugin computes far in advance or sends again can make this longer.",
                  (0, 14, 12, 9), "s", "max(store_delay_p95)", points),
        over_time("From the end of the measured period to the database",
                  "95 % of the results were there within this time after their period ended. Only periods that ended less than a day "
                  "before. Wearables often send their data hours later; this is part of the time.",
                  (12, 14, 12, 9), "s", "max(result_delay_p95)", points),
    ]
    for number, item in enumerate(panels, 1):
        item["id"] = number
    return {
        "uid": "plugin-load", "title": "Load and delay of the plugins", "schemaVersion": 41, "version": 1, "editable": False,
        "tags": ["plugins"], "time": {"from": "now-6h", "to": "now"}, "timezone": "browser", "refresh": "",
        "templating": {"list": []}, "annotations": {"list": []}, "panels": panels,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    output = parser.parse_args().directory
    output.mkdir(parents=True, exist_ok=True)
    source = Path(__file__).resolve().parents[1] / "dashboards"
    for filename in DASHBOARDS:
        dashboard = convert(json.loads((source / filename).read_text()))
        (output / filename).write_text(json.dumps(dashboard, indent=2) + "\n")
    (output / "plugin-load.json").write_text(json.dumps(plugin_load(), indent=2) + "\n")


if __name__ == "__main__":
    main()
