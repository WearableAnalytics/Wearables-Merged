#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
profile=wearables-clickhouse-charts
namespace=telemetry-local
state="${1:?Provide a private local credential directory}"
local_files=gitops/local/clickhouse
if [[ "$state" != /* ]]; then
  echo "Use an absolute path outside the checkout for local credentials." >&2
  exit 1
fi
case "$state/" in
  "$PWD/"*) echo "Keep local credentials outside the checkout." >&2; exit 1 ;;
esac

kubectl_local=(kubectl --context "$profile")
helm_local=(helm --kube-context "$profile")

minikube start -p "$profile" --driver=docker --container-runtime=containerd \
    --cpus=4 --memory=8192 --disk-size=30g --keep-context
"${kubectl_local[@]}" create namespace "$namespace" --dry-run=client -o yaml |
  "${kubectl_local[@]}" apply -f -
"${helm_local[@]}" upgrade --install cert-manager oci://quay.io/jetstack/charts/cert-manager \
    --version v1.20.0 --namespace cert-manager --create-namespace --set crds.enabled=true \
    --wait --timeout 5m
ca_chart=$(mktemp -d)
trap 'rm -rf -- "$ca_chart"' EXIT
cp -R gitops/apps/platform/internal-ca/. "$ca_chart"
helm dependency build "$ca_chart"
# Install the Bundle CRD and webhook certificate before Helm creates the Bundle; the
# annotations let the release adopt them.
# cert-manager issues that certificate here: Helm would create a new one on every retry below.
ca_args=("$ca_chart" -n cert-manager --set trust-manager.app.webhook.tls.helmCert.enabled=false)
"${helm_local[@]}" template wearables-internal-ca "${ca_args[@]}" \
    --show-only charts/trust-manager/templates/crd-trust.cert-manager.io_bundles.yaml \
    --show-only charts/trust-manager/templates/certificate.yaml >"$ca_chart/prerequisites.yaml"
"${kubectl_local[@]}" -n cert-manager apply -f "$ca_chart/prerequisites.yaml"
"${kubectl_local[@]}" -n cert-manager annotate --overwrite -f "$ca_chart/prerequisites.yaml" \
    meta.helm.sh/release-name=wearables-internal-ca meta.helm.sh/release-namespace=cert-manager
# The Bundle's admission webhook is in the same release; like Argo CD, retry once it serves.
for attempt in 1 2 3; do
  if "${helm_local[@]}" upgrade --install wearables-internal-ca "${ca_args[@]}" \
      --wait --timeout 5m; then
    break
  fi
  [[ "$attempt" -lt 3 ]] || exit 1
  "${kubectl_local[@]}" -n cert-manager rollout status deployment/trust-manager --timeout=3m
done
"${kubectl_local[@]}" wait clusterissuer/wearables-internal-ca --for=condition=Ready --timeout=3m
"${kubectl_local[@]}" wait bundle/wearables-internal-ca --for=condition=Synced --timeout=3m

"${helm_local[@]}" upgrade --install strimzi-cluster-operator \
    oci://quay.io/strimzi-helm/strimzi-kafka-operator --version 1.0.0 \
    --namespace kafka --create-namespace --wait --timeout 8m
"${kubectl_local[@]}" -n kafka apply \
    -f gitops/secrets/local/kafka/telemetry-sink-password.yaml \
    -f gitops/secrets/local/kafka/telemetry-adapter-password.yaml \
    -f gitops/secrets/local/kafka/ingestion-signing.yaml
"${helm_local[@]}" upgrade --install kafka gitops/apps/platform/kafka --namespace kafka \
    -f gitops/apps/platform/kafka/values-local.yaml -f "$local_files/kafka-values.yaml"
"${kubectl_local[@]}" -n kafka wait kafka/kafka --for=condition=Ready --timeout=8m
"${kubectl_local[@]}" -n kafka wait kafkauser/telemetry-sink kafkauser/telemetry-adapter \
    --for=condition=Ready --timeout=4m
"${kubectl_local[@]}" -n kafka wait kafkatopic --all --for=condition=Ready --timeout=4m

python3 "$local_files/prepare.py" credentials "$state"
postgres_args=(postgres gitops/apps/platform/prod-postgres --namespace "$namespace"
  -f "$local_files/postgres-values.yaml" --wait --timeout 5m)
# The catalog hook needs the views created by the db-lord migration.
"${helm_local[@]}" upgrade --install "${postgres_args[@]}" --no-hooks
python3 "$local_files/prepare.py" ingestion "$state"
# The extraction-service image needs its copy of the FHIR mapping.
python3 scripts/sync-measurement-mapping.py
for service in importservice db-lord mapper-validator extraction-service; do
  case "$service" in
    db-lord) source_directory=db_lord ;;
    mapper-validator) source_directory=fhir-mapper-validator ;;
    *) source_directory="$service" ;;
  esac
  image="wearables-local/$service:clickhouse-test"
  docker build -t "$image" "services/backend/$source_directory"
  minikube -p "$profile" image load --daemon "$image"
done

"${helm_local[@]}" upgrade --install influxdb gitops/apps/monitoring/influxdb -n influx \
  --create-namespace -f gitops/apps/monitoring/influxdb/values-local.yaml --wait --timeout 5m
"${helm_local[@]}" upgrade --install telegraf gitops/apps/monitoring/telegraf -n "$namespace" \
  -f gitops/apps/monitoring/telegraf/values-local.yaml
"${helm_local[@]}" upgrade --install mapper-validator gitops/apps/services/mapper-validator \
  --namespace kafka -f gitops/apps/services/mapper-validator/values-local.yaml -f "$local_files/mapper-values.yaml"

deploy_readers() {
  local backend="$1"
  "${helm_local[@]}" upgrade --install db-lord gitops/apps/services/db-lord \
    --namespace "$namespace" -f "$local_files/db-lord-values.yaml" --set-string "telemetryBackend=$backend"
  "${helm_local[@]}" upgrade --install importservice gitops/apps/services/importservice \
    --namespace "$namespace" -f "$local_files/importservice-values.yaml" --set-string "telemetryBackend=$backend"
  for service in db-lord importservice; do
    "${kubectl_local[@]}" -n "$namespace" rollout status "deployment/$service" --timeout=4m
  done
}

# ClickHouse needs the catalog from the db-lord migration, so the readers start on InfluxDB.
deploy_readers influxdb
"${helm_local[@]}" upgrade "${postgres_args[@]}"
"${helm_local[@]}" upgrade --install clickhouse-telemetry gitops/apps/platform/clickhouse-telemetry \
  --namespace "$namespace" -f gitops/apps/platform/clickhouse-telemetry/values-server.yaml \
  -f "$local_files/clickhouse-values.yaml" --wait --timeout 5m
"${helm_local[@]}" upgrade --install extraction-service gitops/apps/services/extraction-service \
  --namespace "$namespace" -f gitops/apps/services/extraction-service/values-local.yaml \
  --set image.tag=clickhouse-test --set config.DB_LORD_BASE_URL=http://db-lord:8080 --set-string config.ROOT_PATH=

"${kubectl_local[@]}" -n kafka rollout status deployment/mapper-validator --timeout=4m
for service in telegraf extraction-service clickhouse-telemetry-adapter; do
  "${kubectl_local[@]}" -n "$namespace" rollout status "deployment/$service" --timeout=4m
done
# The adapter skips uploads made before it has committed its starting offsets.
"${kubectl_local[@]}" -n "$namespace" exec -i deployment/clickhouse-telemetry-adapter -- python - <<'PYTHON'
import json
import os
import time

from confluent_kafka import Consumer, TopicPartition

source = "wearables-lp"
consumer = Consumer({
    "bootstrap.servers": os.environ["KAFKA_BOOTSTRAP_SERVERS"],
    "group.id": os.environ["TELEMETRY_ADAPTER_GROUP"],
    "enable.auto.commit": False,
    **json.loads(os.environ["KAFKA_SECURITY_JSON"]),
})
try:
    partitions = consumer.list_topics(source, timeout=10).topics[source].partitions
    expected = [TopicPartition(source, partition) for partition in partitions]
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if expected and all(part.offset >= 0 for part in consumer.committed(expected, timeout=5)):
            break
        time.sleep(1)
    else:
        raise RuntimeError("The adapter has not committed its starting offsets")
finally:
    consumer.close()
PYTHON

deploy_readers clickhouse
