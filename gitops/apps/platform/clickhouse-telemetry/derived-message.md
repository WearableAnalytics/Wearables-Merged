# Plugin results: `wearables-derived-v1`

Plugins publish results as JSON, one object per Kafka message. ClickHouse stores them in
`analytics.derived_metrics`; dashboards read `analytics.grafana_derived(patient = '<uuid>')`,
which applies the same patient access rules as the other patient dashboards.

Kafka key: `patient_id`, so that the results of a patient stay in order.

```json
{
  "schema_version": 1,
  "scope_id": "…", "dataset_id": "…", "patient_id": "…",
  "plugin": "chrono-wear", "plugin_version": "0.1.0",
  "kind": "result",
  "analysis_id": "cosinor-hr", "metric": "acrophase_hours", "label": "",
  "window_start_ns": 1766361600000000000, "window_end_ns": 1766966400000000000,
  "computed_at_ns": 1766966460000000000,
  "value": 15.62, "unit": "h",
  "attributes": {"coverage": "0.81", "local_utc_offset": "+01:00"}
}
```

| Field | Rule |
|---|---|
| `scope_id`, `dataset_id`, `patient_id` | Copied from the input. `config_change` has no patient: leave `patient_id` out |
| `plugin` | Name in the plugin list: lower case letters, digits, `-` |
| `kind` | `result`, `warning` (e.g. too little data), `status` or `config_change` |
| `analysis_id`, `metric` | `metric` is always required, `analysis_id` for results |
| `label` | Optional sub-dimension, e.g. a wavelet period |
| `window_start_ns`, `window_end_ns` | UTC in nanoseconds |
| `computed_at_ns` | When the plugin computed the value, UTC in nanoseconds; at most one day in the future |
| `value` | Required and finite for `result`, optional otherwise |
| `attributes` | Flat map; values are stored as text |

**Corrections.** `scope_id`, `dataset_id`, `patient_id`, `plugin`, `kind`, `analysis_id`, `metric`, `label` and the
window identify a result. The message with the highest `computed_at_ns` wins, so sending a message twice is harmless
and a recomputation replaces the old value. `plugin_version` does not identify a result: an update replaces results
instead of duplicating them.

**One computation, one `computed_at_ns`.** Send all `result` and `warning` messages of one computation of a window
with the same `computed_at_ns`. When a window (`analysis_id` and `window_end_ns`) is computed again, dashboards and
exports show only the rows with its newest `computed_at_ns`. So a warning disappears once late data allows a result,
even if the start of the window changed. Values with independent times need different `analysis_id`s.

**Rejected messages** are listed in `analytics.telemetry_sink_rejects` with topic, partition, offset and reason.
Unknown fields are ignored.
