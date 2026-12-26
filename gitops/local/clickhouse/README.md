# ClickHouse telemetry on local Minikube

`setup.sh` runs the telemetry services with ClickHouse in their own Minikube
profile, `wearables-clickhouse-charts`, separate from the
[regular local setup](../README.md). It has no web app or BFF, checks upload
receipts in ClickHouse and can show the patient dashboards on ClickHouse. All
data is synthetic.

## Start

Requires Docker, Minikube, kubectl, Helm, Python 3, OpenSSL and curl, and
4 CPUs, 8 GiB of memory and 30 GiB of disk for Minikube. From the repository
root:

```bash
state=/tmp/wearables-minikube-clickhouse-credentials
gitops/local/clickhouse/setup.sh "$state"
```

The state directory holds generated credentials; the scripts cannot reuse a
profile without it. `/tmp` may be cleared on reboot.

`setup.sh` ends with reads and receipt checks on ClickHouse. Telegraf also writes
to InfluxDB.

## Dashboards

```bash
gitops/local/clickhouse/dashboards.sh "$state"
```

This deploys Grafana, uploads seven days of synthetic readings through
importservice, waits until their receipts are confirmed in ClickHouse, and serves
the patient dashboards at <http://127.0.0.1:13003>; `localhost` is not accepted.

Heart rate variability, blood oxygen, cycling distance, weight, BMI and body fat
stay empty. The mapper has no mapping for the measurement names these panels
query.

## Status

```bash
kubectl --context wearables-clickhouse-charts -n telemetry-local get pods
kubectl --context wearables-clickhouse-charts -n kafka get pods,kafka,kafkatopic
```

`minikube stop -p wearables-clickhouse-charts` keeps the volumes;
`minikube delete -p wearables-clickhouse-charts` removes them.
