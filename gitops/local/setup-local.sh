#!/usr/bin/env bash
set -euo pipefail

# Sets up the whole platform on the local minikube cluster, following the steps
# in gitops/local/README.md. Safe to run again: Helm upgrades the releases, and
# the Dev Secrets are applied from gitops/secrets/local on every run.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
APPS="${REPO_ROOT}/gitops/apps"
NETWORK="${REPO_ROOT}/gitops/network"
SECRETS="${REPO_ROOT}/gitops/secrets"

# Every kubectl and helm call is pinned to this context, so nothing can end up
# in another cluster, even if the current context changes while this runs.
CONTEXT="minikube"
TIMEOUT="10m"

# Pinned versions (see README): Strimzi 0.49.0-1.0.0 support Kafka 4.1.0 and the
# kafka.strimzi.io/v1 API; Traefik chart v28.0.0 matches the traefik:v3.0 image.
STRIMZI_VERSION="1.0.0"
CERT_MANAGER_VERSION="v1.20.0"
TRAEFIK_CRDS="https://github.com/traefik/traefik-helm-chart/traefik/crds?ref=v28.0.0"
ARGOCD_VERSION="v3.5.7"
ARGOCD_MANIFEST="https://raw.githubusercontent.com/argoproj/argo-cd/${ARGOCD_VERSION}/manifests/install.yaml"

# The applications Argo CD manages in --argocd mode, the same as in production
# (gitops/setup/argocd/apps/values.yaml), as <Argo CD application>:<Helm release>:<namespace>.
ARGOCD_APPS=(
  "secrets:secrets:default"
  "prod-postgres:prod-postgres:prod-postgres"
  "influxdb:influxdb:influx"
  "kafka:kafka:kafka"
  "clickhouse-telemetry:clickhouse-telemetry:clickhouse"
  "db-lord:db-lord:db-lord"
  "extraction-service:extraction-service:extraction-service"
  "cloud-connector:cloud-connector:cloud-connector"
  "importservice:importservice:importservice"
  "mapper-validator:mapper-validator:kafka"
  "fhir-dummy:fhir-dummy:fhir-dummy"
  "wearables-bff:wearables-bff:wearables-bff"
  "web-frontend:web:web"
  "llm-worker:llm-worker:llm"
  "grafana:grafana:grafana"
  "grafana-proxy:grafana-proxy:monitoring"
)

SKIP_BUILD=false
USE_ARGOCD=false
REVISION=""

usage() {
  cat <<'EOF'
Usage:
  ./gitops/local/setup-local.sh [--skip-build] [--argocd [--revision <branch>]]

Builds the service images into minikube and installs every chart with its
values-local.yaml, in the order of gitops/local/README.md.

Options:
  --skip-build          do not rebuild the service images
  --argocd              let Argo CD deploy the applications from GitHub, as in
                        production (gitops/setup/argocd/apps), including the
                        Dev Secrets; the script only installs cert-manager, the
                        internal CA, Strimzi, Traefik, Telegraf, Prometheus and
                        db-stats-exporter
  --revision <branch>   the branch Argo CD reads from (default: main); it must
                        be pushed, Argo CD does not see local changes
  -h, --help            show this help

Switching between the modes replaces these deployments: --argocd removes their
Helm releases, a run without --argocd removes their Argo CD applications. The
data of Postgres, InfluxDB, Kafka and Grafana is lost on a switch.
EOF
}

die() {
  echo "error: $*" >&2
  exit 1
}

step() {
  echo
  echo "==> $*"
}

k() { kubectl --context "$CONTEXT" "$@"; }
h() { helm --kube-context "$CONTEXT" "$@"; }

ensure_namespace() {
  k get namespace "$1" >/dev/null 2>&1 || k create namespace "$1"
}

# install_chart <release> <chart dir> <namespace> [extra helm args]
# Uses the chart's values.yaml plus values-local.yaml next to it.
install_chart() {
  local release="$1" chart="$2" namespace="$3"
  shift 3
  h upgrade --install "$release" "$chart" \
    -f "${chart}/values.yaml" \
    -f "${chart}/values-local.yaml" \
    --namespace "$namespace" --create-namespace \
    --wait --timeout "$TIMEOUT" "$@"
}

# The Dev Secrets are files gitops/secrets/local/<namespace>/<name>.yaml.
# Their namespaces are created first: Helm does not create the namespaces of a
# chart's resources, and in Argo CD mode the secrets app would otherwise only
# succeed after retries, once the other apps have created them.
create_secret_namespaces() {
  local dir
  for dir in "${SECRETS}"/local/*/; do
    ensure_namespace "$(basename "$dir")"
  done
}

# Secrets created by older versions of this script (kubectl create secret) or by
# Argo CD are not part of the Helm release "secrets", and Helm refuses to take
# them over. Marks them as belonging to the release, so the install adopts them.
adopt_dev_secrets() {
  local file namespace name
  for file in "${SECRETS}"/local/*/*.yaml; do
    namespace="$(basename "$(dirname "$file")")"
    name="$(basename "$file" .yaml)"
    k get secret "$name" -n "$namespace" >/dev/null 2>&1 || continue
    k label secret "$name" -n "$namespace" app.kubernetes.io/managed-by=Helm --overwrite >/dev/null
    k annotate secret "$name" -n "$namespace" \
      meta.helm.sh/release-name=secrets meta.helm.sh/release-namespace=default --overwrite >/dev/null
  done
}

install_dev_secrets() {
  create_secret_namespaces
  adopt_dev_secrets
  install_chart secrets "$SECRETS" default
}

# cert-manager and the private CA (platform/internal-ca), which issue the certificates of
# Kafka, Postgres and ClickHouse.
install_internal_ca() {
  local chart attempt
  h upgrade --install cert-manager oci://quay.io/jetstack/charts/cert-manager \
    --version "$CERT_MANAGER_VERSION" --namespace cert-manager --create-namespace \
    --set crds.enabled=true --wait --timeout "$TIMEOUT"

  # A copy, so the downloaded sub-chart does not end up in the checkout.
  chart="$(mktemp -d)"
  cp -R "${APPS}/platform/internal-ca/." "$chart"
  helm dependency build "$chart"
  # cert-manager issues the webhook certificate here: Helm would create a new one on every retry.
  local args=("$chart" --namespace cert-manager --set trust-manager.app.webhook.tls.helmCert.enabled=false)
  # Helm needs the Bundle CRD before it creates the Bundle; the annotations let the release adopt both.
  h template wearables-internal-ca "${args[@]}" \
    --show-only charts/trust-manager/templates/crd-trust.cert-manager.io_bundles.yaml \
    --show-only charts/trust-manager/templates/certificate.yaml >"$chart/prerequisites.yaml"
  k apply -n cert-manager -f "$chart/prerequisites.yaml"
  k annotate -n cert-manager --overwrite -f "$chart/prerequisites.yaml" \
    meta.helm.sh/release-name=wearables-internal-ca meta.helm.sh/release-namespace=cert-manager
  # The Bundle's admission webhook is in the same release: retry once it serves.
  for attempt in 1 2 3; do
    h upgrade --install wearables-internal-ca "${args[@]}" --wait --timeout "$TIMEOUT" && break
    [[ "$attempt" -lt 3 ]] || die "installing the internal CA failed"
    k rollout status -n cert-manager deployment/trust-manager --timeout="$TIMEOUT"
  done
  rm -rf "$chart"
  k wait clusterissuer/wearables-internal-ca --for=condition=Ready --timeout="$TIMEOUT"
  k wait bundle/wearables-internal-ca --for=condition=Synced --timeout="$TIMEOUT"
}

install_strimzi() {
  h upgrade --install strimzi-cluster-operator oci://quay.io/strimzi-helm/strimzi-kafka-operator \
    --version "$STRIMZI_VERSION" --namespace kafka --create-namespace --wait --timeout "$TIMEOUT"
}

install_traefik() {
  k apply --server-side -k "$TRAEFIK_CRDS" >/dev/null
  h upgrade --install traefik "${NETWORK}/ingresscontroller" \
    -f "${NETWORK}/ingresscontroller/values.yaml" \
    --namespace ingress --create-namespace --wait --timeout "$TIMEOUT"
  h upgrade --install traefik-ingress "${NETWORK}/ingress" \
    -f "${NETWORK}/ingress/values.yaml" \
    --namespace ingress --wait --timeout "$TIMEOUT"
}

# The prod-postgres init script only runs on an empty volume. It is idempotent, so running it again creates the
# databases added to prod-postgres values later (e.g. llm_serving) on an existing volume.
ensure_databases() {
  k rollout status -n prod-postgres statefulset/prod-postgres --timeout="$TIMEOUT" >/dev/null
  k exec -n prod-postgres prod-postgres-0 -- bash /docker-entrypoint-initdb.d/init.sh
}

# Applied on every run, so dashboard changes in observability/dashboards are picked up.
apply_grafana_dashboards() {
  ensure_namespace grafana
  k create configmap grafana-patient-dashboards -n grafana \
    --from-file="${REPO_ROOT}/observability/dashboards/" \
    --dry-run=client -o yaml | k apply -f - >/dev/null
}

argocd_root_exists() {
  k get applications.argoproj.io wearables-local-root -n argocd >/dev/null 2>&1
}

# Helm mode on a cluster set up with --argocd: delete the applications. Their
# finalizers make Argo CD delete the deployed resources first.
remove_argocd_apps() {
  argocd_root_exists || return 0
  step "Removing the Argo CD applications (switching to Helm mode)"
  k delete applications.argoproj.io wearables-local-root -n argocd --timeout="$TIMEOUT"
  local entry
  for entry in "${ARGOCD_APPS[@]}"; do
    k wait applications.argoproj.io/"${entry%%:*}" -n argocd --for=delete --timeout="$TIMEOUT" >/dev/null 2>&1 || true
  done
}

# --argocd on a cluster set up in Helm mode: uninstall the Helm releases, so
# Argo CD creates the resources itself.
remove_helm_releases() {
  local entry rest release namespace
  for entry in "${ARGOCD_APPS[@]}"; do
    rest="${entry#*:}"
    release="${rest%%:*}"
    namespace="${rest#*:}"
    if h status "$release" --namespace "$namespace" >/dev/null 2>&1; then
      echo "uninstalling Helm release ${release} (${namespace})"
      h uninstall "$release" --namespace "$namespace" --wait --timeout "$TIMEOUT"
    fi
  done
}

install_argocd() {
  step "Argo CD ${ARGOCD_VERSION} (reading ${REVISION} from GitHub)"
  ensure_namespace argocd
  # Server-side apply: the CRDs are too large for the client-side annotation.
  k apply -n argocd --server-side --force-conflicts -f "$ARGOCD_MANIFEST" >/dev/null
  k wait -n argocd deployment --all --for=condition=Available --timeout="$TIMEOUT"
  k rollout status -n argocd statefulset/argocd-application-controller --timeout="$TIMEOUT"

  sed "s|__REVISION__|${REVISION}|g" "${SCRIPT_DIR}/argocd/root-app.yaml" | k apply -f -

  local entry app
  for entry in "${ARGOCD_APPS[@]}"; do
    app="${entry%%:*}"
    echo "waiting for ${app}"
    # The root application creates the others; kubectl wait needs them to exist.
    until k get applications.argoproj.io "$app" -n argocd >/dev/null 2>&1; do sleep 2; done
    k wait applications.argoproj.io/"$app" -n argocd \
      --for=jsonpath='{.status.sync.status}'=Synced --timeout="$TIMEOUT" >/dev/null
    k wait applications.argoproj.io/"$app" -n argocd \
      --for=jsonpath='{.status.health.status}'=Healthy --timeout="$TIMEOUT" >/dev/null
    # before llm-worker, whose migration needs the llm_serving database
    if [[ "$app" == "prod-postgres" ]]; then
      ensure_databases
    fi
  done
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-build) SKIP_BUILD=true; shift ;;
    --argocd) USE_ARGOCD=true; shift ;;
    --revision)
      [[ $# -ge 2 ]] || die "--revision needs a branch"
      REVISION="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done

if [[ -n "$REVISION" ]] && ! $USE_ARGOCD; then
  die "--revision only works together with --argocd"
fi
REVISION="${REVISION:-main}"

for tool in minikube kubectl helm; do
  command -v "$tool" >/dev/null 2>&1 || die "$tool is required"
done
minikube status >/dev/null 2>&1 || die "minikube is not running (start it with: minikube start --driver=docker --cpus=4 --memory=8g --disk-size=40g)"
k get nodes >/dev/null 2>&1 || die "kubectl context '$CONTEXT' is not reachable"

if ! $SKIP_BUILD; then
  step "Building service images into minikube"
  "${SCRIPT_DIR}/build-local-images.sh"
fi

if $USE_ARGOCD; then
  remove_helm_releases
else
  remove_argocd_apps
fi

if $USE_ARGOCD; then
  # As in production: the script only installs what the applications need
  # beforehand, Argo CD deploys the applications.
  step "cert-manager ${CERT_MANAGER_VERSION} and the internal CA"
  install_internal_ca

  step "Kafka operator (Strimzi ${STRIMZI_VERSION})"
  install_strimzi

  step "Traefik"
  install_traefik

  # The Dev Secrets themselves come from the Argo CD application "secrets".
  step "Namespaces of the Dev Secrets and Grafana dashboards"
  create_secret_namespaces
  apply_grafana_dashboards

  install_argocd

  # Not managed by Argo CD in production either.
  step "Telegraf, Prometheus and db-stats-exporter"
  install_chart telegraf "${APPS}/monitoring/telegraf" telegraf
  install_chart db-stats-exporter "${APPS}/monitoring/db-stats-exporter" db-lord
  install_chart prometheus "${APPS}/monitoring/prometheus" monitoring
else
  # First: the charts reference these secrets, and the db-lord migration (a
  # pre-install hook) needs db-lord-secrets before anything else of db-lord exists.
  step "Dev Secrets (gitops/secrets/local)"
  install_dev_secrets

  step "cert-manager ${CERT_MANAGER_VERSION} and the internal CA"
  install_internal_ca

  step "Kafka (Strimzi ${STRIMZI_VERSION})"
  install_strimzi
  install_chart kafka "${APPS}/platform/kafka" kafka
  # Helm does not wait for the Kafka custom resource; Strimzi reports readiness on it.
  k wait -n kafka kafka/kafka --for=condition=Ready --timeout="$TIMEOUT"

  step "FHIR mapper"
  install_chart mapper-validator "${APPS}/services/mapper-validator" kafka

  step "InfluxDB and Telegraf"
  install_chart influxdb "${APPS}/monitoring/influxdb" influx
  install_chart telegraf "${APPS}/monitoring/telegraf" telegraf

  # ClickHouse needs the telemetry logins and catalog, which a hook of prod-postgres creates
  # after the db_lord migration. db_lord itself needs ClickHouse. So Postgres first runs
  # without its hook, and db_lord only runs its migration.
  step "Postgres and the db_lord migration"
  install_chart prod-postgres "${APPS}/platform/prod-postgres" prod-postgres --no-hooks
  ensure_databases
  install_chart db-lord "${APPS}/services/db-lord" db-lord --set replicaCount=0
  install_chart prod-postgres "${APPS}/platform/prod-postgres" prod-postgres

  step "ClickHouse and db_lord"
  h upgrade --install clickhouse-telemetry "${APPS}/platform/clickhouse-telemetry" \
    -f "${APPS}/platform/clickhouse-telemetry/values-server.yaml" \
    -f "${APPS}/platform/clickhouse-telemetry/values-local.yaml" \
    --namespace clickhouse --create-namespace --wait --timeout "$TIMEOUT"
  install_chart db-lord "${APPS}/services/db-lord" db-lord

  step "Traefik"
  install_traefik

  step "importservice"
  install_chart importservice "${APPS}/services/importservice" importservice

  step "fhir-dummy (dummy hospital FHIR server)"
  install_chart fhir-dummy "${APPS}/services/fhir-dummy" fhir-dummy

  step "wearables-bff and web frontend"
  install_chart wearables-bff "${APPS}/services/wearables-bff" wearables-bff
  install_chart web "${APPS}/web-frontend" web

  step "Grafana and grafana-proxy"
  apply_grafana_dashboards
  install_chart grafana "${APPS}/monitoring/grafana" grafana
  install_chart grafana-proxy "${APPS}/monitoring/grafana-proxy" monitoring

  step "extraction-service"
  install_chart extraction-service "${APPS}/services/extraction-service" extraction-service

  step "Prometheus and db-stats-exporter"
  install_chart db-stats-exporter "${APPS}/monitoring/db-stats-exporter" db-lord
  install_chart prometheus "${APPS}/monitoring/prometheus" monitoring

  step "cloud-connector"
  install_chart cloud-connector "${APPS}/services/cloud-connector" cloud-connector

  # chat and scheduler; the worker needs the model on the host (values-local.yaml)
  step "llm-worker (chat, scheduler, worker)"
  install_chart llm-worker "${APPS}/analytics/llm-worker" llm
fi

step "Done"
k get pods -A
cat <<'EOF'

Next:
  1. In a second terminal, keep this running (asks for your password once):
       minikube tunnel
  2. Log in as admin@example.com: run ./gitops/local/login-link.sh and open
     the printed link within 60 seconds (locally no login mails are sent)
EOF
if $USE_ARGOCD; then
  cat <<'EOF'
  3. Argo CD UI: kubectl port-forward -n argocd svc/argocd-server 8443:443
     and open https://localhost:8443 (user admin, password:
       kubectl get secret argocd-initial-admin-secret -n argocd -o jsonpath='{.data.password}' | base64 -d)
EOF
fi
