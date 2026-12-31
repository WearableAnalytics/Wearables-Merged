# ClickHouse server rollout

## Deployed by Argo CD

The initial schema needs a fresh ClickHouse volume. After a merge to `main`,
Argo CD syncs these applications:

- `internal-ca` (needs cert-manager): a private CA. trust-manager copies its
  certificate into the `wearables-internal-ca` ConfigMap in every namespace.
- `kafka`: the SCRAM/TLS listener on 9095 with a certificate from that CA, the
  typed topics and the KafkaUsers `telemetry-sink` and `telemetry-adapter`.
  Adding the listener restarts the brokers one at a time. Authorization stays
  off, so the other clients keep using port 9092 unchanged.
- `secrets`: SealedSecrets for the telemetry passwords ([Logins](#logins)).
- `importservice`: its migration Job applies the receipt journal migrations.
- `clickhouse-telemetry`: ClickHouse initializes a fresh volume from the chart's
  SQL files. The post-sync setup Job provisions logins and, when
  `grafanaCatalog` is enabled, the Grafana views. The telemetry adapter consumes
  `wearables-lp` with its own group and writes to ClickHouse; Telegraf keeps
  writing to InfluxDB. On its first start the group begins at the end of each
  partition, so earlier uploads stay only in InfluxDB.
- `db-lord`: Alembic creates the PostgreSQL telemetry catalog and
  Grafana access views.
- `prod-postgres`: serves TLS with a certificate from the internal CA (enabling
  it restarts Postgres once). A post-sync Job provisions the PostgreSQL logins
  and the catalog rows, including the Grafana access policy, for
  `scopeId`/`datasetId`, which must equal those in the
  ClickHouse `values-server.yaml`. It waits for db-lord's catalog and fails if
  several databases match or if `measurements` points to another dataset.

Services keep reading InfluxDB until the cutover. The deployed resources can be
listed with:

```bash
kubectl get certificate -A
kubectl -n kafka get kafka,kafkauser
kubectl -n clickhouse get pods,jobs
```

## Logins

| System | Logins | Created by |
| --- | --- | --- |
| Kafka | `telemetry-sink`, `telemetry-adapter` | KafkaUsers |
| PostgreSQL | `telemetry_catalog`, `telemetry_grafana_pg` | `prod-postgres` Job |
| ClickHouse | `telemetry_reader`, `telemetry_verifier`, `telemetry_grafana` | `clickhouse-telemetry` setup Job |

Their passwords are [SealedSecrets](../../secrets/README.md);
`gitops/secrets/shared-values.yaml` pairs each password that is stored in two
Secrets. The Jobs set the passwords on every sync of `prod-postgres` and
`clickhouse-telemetry`.

## Patient dashboards

ClickHouse connects to the PostgreSQL catalog (`grafanaCatalog` in
`values-server.yaml`). The patient Grafana uses two inputs in git:

- `telemetryDatasource.jwtPublicKey` in
  `gitops/apps/monitoring/grafana/values-telemetry.yaml`: the public key of
  grafana-proxy's signing key:
  `kubectl -n monitoring get secret grafana-auth-secrets -o jsonpath='{.data.GRAFANA_JWT_PRIVATE_KEY}' | base64 -d | openssl pkey -pubout`.
- The sealed InfluxDB token for the prediction panels, limited to reading
  `ml_predictions`:
  `./gitops/secrets/seal.sh set grafana-telemetry/grafana-prediction-influx token`.

Argo CD deploys the patient Grafana with the dashboards from
`telemetry-dashboards/` in its chart; grafana-proxy switches to it at the
cutover.

## Cutover and rollback

Telegraf writes `wearables-lp` to InfluxDB and the adapter writes it to
ClickHouse. The adapter's progress shows in its consumer group lag.
Messages it cannot convert go to `wearables-telemetry-rejected-v1`; rows
ClickHouse rejects are in `analytics.telemetry_sink_rejects`.

After the adapter has caught up, reads can be switched with
`telemetryBackend: clickhouse` in `gitops/setup/argocd/apps/values.yaml`. This
switches importservice receipt checks and the Grafana embedded by
grafana-proxy. Pending receipts are confirmed once their points are in
ClickHouse.

db-lord reads only ClickHouse, whatever `telemetryBackend` is. Deploy this db-lord version
after the adapter has caught up. Rolling db-lord back means deploying an older image and
chart. Readings from before the adapter's first start are not available through db-lord
until they are copied to ClickHouse.

Both keep running after the cutover, so reverting the change switches those two back to InfluxDB
without a replay. Predictions, Spark and data from before the adapter's first
start still depend on InfluxDB.

The stack can be run locally with
[Minikube](../../local/clickhouse/README.md).
