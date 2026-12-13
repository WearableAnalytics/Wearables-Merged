#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
state="${1:?Provide the private Minikube credential directory}"
local_files=gitops/local/clickhouse
cluster=(kubectl --context wearables-clickhouse-charts -n telemetry-local)
profile=wearables-clickhouse-charts
plugin=observability/grafana-clickhouse
output=$(mktemp -d)

cleanup() {
  if [[ -n "${forward_pid:-}" ]]; then kill "$forward_pid" 2>/dev/null || true; fi
  rm -rf -- "$output"
}
trap cleanup EXIT

docker build -t wearables-local/grafana:clickhouse-official "$plugin"
minikube -p "$profile" image load --daemon --overwrite wearables-local/grafana:clickhouse-official
docker build -t wearables-local/grafana-proxy:clickhouse-test services/backend/grafana-proxy
minikube -p "$profile" image load --daemon --overwrite wearables-local/grafana-proxy:clickhouse-test
python3 "$local_files/prepare_dashboards.py" "$state"
python3 "$plugin/build_dashboards.py" "$output"
"${cluster[@]}" create configmap telemetry-patient-dashboards --from-file="$output" --dry-run=client -o yaml |
  "${cluster[@]}" apply -f -
helm template grafana gitops/apps/monitoring/grafana --namespace telemetry-local \
  --set ingress.host=127.0.0.1:13002 --set ingress.httpOnly=true --set server.subPath=/proxy \
  --set persistence.storageClassName=standard --set resourceRequests.cpu=100m --set resourceRequests.mem=256Mi \
  --set telemetryDatasource.enabled=true --set telemetryDatasource.host=clickhouse-telemetry.telemetry-local.svc.cluster.local \
  --set telemetryDatasource.caConfigMap=wearables-internal-ca \
  --set telemetryDatasource.jwtPublicKeyConfigMap=grafana-staff-jwt --set extraDashboardsConfigMap=telemetry-patient-dashboards \
  --set image.repository=wearables-local/grafana --set image.tag=clickhouse-official --set image.imagePullPolicy=Never \
  --show-only templates/config-map.yaml --show-only templates/deployment.yaml --show-only templates/pvc.yaml \
  --show-only templates/service.yaml --show-only templates/provisioning.yaml |
  "${cluster[@]}" apply -f -
"${cluster[@]}" rollout restart deployment/grafana
"${cluster[@]}" rollout status deployment/grafana --timeout=2m

"${cluster[@]}" apply -f "$local_files/grafana-fixture.yaml"
"${cluster[@]}" rollout restart deployment/telemetry-grafana-proxy
"${cluster[@]}" rollout status deployment/telemetry-grafana-proxy --timeout=2m
"${cluster[@]}" create configmap telemetry-grafana-seed --from-file="$local_files/grafana_seed.py" \
  --dry-run=client -o yaml | "${cluster[@]}" apply -f -
job=$("${cluster[@]}" create -f "$local_files/grafana-seed-job.yaml" -o name)
if ! "${cluster[@]}" wait "$job" --for=condition=Complete --timeout=2m; then
  "${cluster[@]}" logs "$job"
  exit 1
fi
"${cluster[@]}" port-forward --address 127.0.0.1 deployment/telemetry-grafana-proxy 13002:3002 &
forward_pid=$!
for attempt in {1..20}; do
  if ! kill -0 "$forward_pid" 2>/dev/null; then
    echo "Grafana port-forward exited. Check that port 13002 is free." >&2
    exit 1
  fi
  if curl -fs http://127.0.0.1:13002/health >/dev/null; then break; fi
  sleep 1
done
curl -fsS http://127.0.0.1:13002/health >/dev/null

python3 "$local_files/open-dashboards.py" "$state/dashboard-session.json"
