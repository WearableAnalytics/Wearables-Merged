# ClickHouse patient dashboards

```bash
python3 observability/grafana-clickhouse/build_dashboards.py \
  gitops/apps/monitoring/grafana/telemetry-dashboards
```

The Grafana chart provisions the generated files with
`extraDashboardsFromChart`. Regenerate them after changing a layout or
this script, and copy `observability/dashboards/ml-dash-2026-04-11.json` next to
them. `services/backend/importservice/tests/test_helm_deployment.py` fails when they
differ.
`plugin-load.json` is for administrators: how many messages the plugins store and how long that takes.
Build the image from this directory's Dockerfile.

On the staff proxy's Grafana (`values-telemetry.yaml`), `telemetryDatasource`
reads the ClickHouse CA from `caConfigMap` and the proxy's public key from
`jwtPublicKey`. The proxy sets the viewer identity, so staff reach this Grafana
only through it.

`grafanaCatalog.secretName` enables the catalog connection in the
clickhouse-telemetry chart; the
[rollout guide](../../gitops/setup/clickhouse-rollout/README.md) covers the logins.

Access is set per scope in `telemetry.grafana_access_policy`:
`approved_staff` (approved admins and practitioners) or `patient_grants`
(individual grants). A scope without a policy returns no rows.
The patient list, `analytics.grafana_viewable_patients`, applies the same rules.

Panels query the parameterized view
`analytics.grafana_telemetry(patient = ${deviceId:sqlstring})` and filter on
`storage_time_ns`. Both filters use the primary key of
`analytics.telemetry_points`. Numeric values are in `value_number`.
