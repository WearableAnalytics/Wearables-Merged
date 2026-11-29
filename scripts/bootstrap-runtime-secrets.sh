#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

BFF_NAMESPACE="${BFF_NAMESPACE:-wearables-bff}"
BFF_SECRET_NAME="${BFF_SECRET_NAME:-wearables-bff-secrets}"
GRAFANA_NAMESPACE="${GRAFANA_NAMESPACE:-monitoring}"
GRAFANA_SECRET_NAME="${GRAFANA_SECRET_NAME:-grafana-auth-secrets}"
GRAFANA_JWT_PRIVATE_KEY_PATH="${GRAFANA_JWT_PRIVATE_KEY_PATH:-${REPO_ROOT}/secrets/grafana-jwt-private.pem}"
GENERATE_GRAFANA_JWT_PRIVATE_KEY_IF_MISSING="${GENERATE_GRAFANA_JWT_PRIVATE_KEY_IF_MISSING:-true}"
PROD_POSTGRES_NAMESPACE="${PROD_POSTGRES_NAMESPACE:-prod-postgres}"
PROD_POSTGRES_SECRET_NAME="${PROD_POSTGRES_SECRET_NAME:-prod-postgres-secret}"
DB_LORD_NAMESPACE="${DB_LORD_NAMESPACE:-db-lord}"
DB_LORD_SECRET_NAME="${DB_LORD_SECRET_NAME:-db-lord-secrets}"
# The Influx settings of db-lord default to the ones of Telegraf.
DB_LORD_INFLUX_ORG="${DB_LORD_INFLUX_ORG:-${INFLUX_ORG:-}}"
DB_LORD_INFLUX_BUCKET="${DB_LORD_INFLUX_BUCKET:-${INFLUX_BUCKET:-}}"
DB_LORD_INFLUX_TOKEN="${DB_LORD_INFLUX_TOKEN:-${INFLUX_TOKEN:-}}"
CLOUD_CONNECTOR_NAMESPACE="${CLOUD_CONNECTOR_NAMESPACE:-cloud-connector}"
CLOUD_CONNECTOR_SECRET_NAME="${CLOUD_CONNECTOR_SECRET_NAME:-cloud-connector-secrets}"
IMPORTSERVICE_NAMESPACE="${IMPORTSERVICE_NAMESPACE:-importservice}"
IMPORTSERVICE_SECRET_NAME="${IMPORTSERVICE_SECRET_NAME:-importservice-secrets}"
EXTRACTION_SERVICE_NAMESPACE="${EXTRACTION_SERVICE_NAMESPACE:-extraction-service}"
EXTRACTION_SERVICE_SECRET_NAME="${EXTRACTION_SERVICE_SECRET_NAME:-extraction-service-secrets}"
GARMIN_CLIENT_ID="${GARMIN_CLIENT_ID:-}"
GARMIN_CLIENT_SECRET="${GARMIN_CLIENT_SECRET:-}"
POLAR_CLIENT_ID="${POLAR_CLIENT_ID:-}"
POLAR_CLIENT_SECRET="${POLAR_CLIENT_SECRET:-}"
GOOGLE_HEALTH_CLIENT_ID="${GOOGLE_HEALTH_CLIENT_ID:-${FITBIT_CLIENT_ID:-}}"
GOOGLE_HEALTH_CLIENT_SECRET="${GOOGLE_HEALTH_CLIENT_SECRET:-${FITBIT_CLIENT_SECRET:-}}"
OURA_CLIENT_ID="${OURA_CLIENT_ID:-}"
OURA_CLIENT_SECRET="${OURA_CLIENT_SECRET:-}"
WHOOP_CLIENT_ID="${WHOOP_CLIENT_ID:-}"
WHOOP_CLIENT_SECRET="${WHOOP_CLIENT_SECRET:-}"
WITHINGS_CLIENT_ID="${WITHINGS_CLIENT_ID:-}"
WITHINGS_CLIENT_SECRET="${WITHINGS_CLIENT_SECRET:-}"

CLICKHOUSE_NAMESPACE="${CLICKHOUSE_NAMESPACE:-clickhouse}"
CLICKHOUSE_RELEASE="${CLICKHOUSE_RELEASE:-clickhouse-telemetry}"
CLICKHOUSE_CA_DIR="${CLICKHOUSE_CA_DIR:-${REPO_ROOT}/secrets/clickhouse}"
CLICKHOUSE_CA_NAMESPACES="${CLICKHOUSE_CA_NAMESPACES:-${CLICKHOUSE_NAMESPACE} ${IMPORTSERVICE_NAMESPACE} ${DB_LORD_NAMESPACE} grafana-telemetry}"
KAFKA_NAMESPACE="${KAFKA_NAMESPACE:-kafka}"
KAFKA_CLUSTER_NAME="${KAFKA_CLUSTER_NAME:-kafka}"
TELEGRAF_NAMESPACE="${TELEGRAF_NAMESPACE:-telegraf}"

BREVO_API_KEY="${BREVO_API_KEY:-}"
SHARED_APP_JWT_SECRET="${SHARED_APP_JWT_SECRET:-}"
ROTATE_SHARED_APP_JWT_SECRET="${ROTATE_SHARED_APP_JWT_SECRET:-false}"

usage() {
  cat <<'EOF'
Usage:
  ./scripts/bootstrap-runtime-secrets.sh

Environment variables:
  BFF_NAMESPACE                       (default: wearables-bff)
  BFF_SECRET_NAME                     (default: wearables-bff-secrets)
  GRAFANA_NAMESPACE                   (default: monitoring)
  GRAFANA_SECRET_NAME                 (default: grafana-auth-secrets)
  GRAFANA_JWT_PRIVATE_KEY_PATH        (default: ./secrets/grafana-jwt-private.pem)
  GENERATE_GRAFANA_JWT_PRIVATE_KEY_IF_MISSING (default: false; set true to generate RSA key if missing)
  BREVO_API_KEY                       (optional; existing cluster value kept if unset)
  SHARED_APP_JWT_SECRET               (optional; overrides auto-discovery/generation)
  ROTATE_SHARED_APP_JWT_SECRET        (default: false; set true to force new random value)
  IMPORTSERVICE_NAMESPACE             (default: importservice)
  IMPORTSERVICE_SECRET_NAME           (default: importservice-secrets)
  PROD_POSTGRES_PASSWORD              (admin password of prod-postgres)
  PROD_POSTGRES_NAMESPACE             (default: prod-postgres)
  PROD_POSTGRES_SECRET_NAME           (default: prod-postgres-secret)
  DB_LORD_NAMESPACE                   (default: db-lord)
  DB_LORD_SECRET_NAME                 (default: db-lord-secrets)
  DB_LORD_POSTGRES_SERVER, DB_LORD_POSTGRES_PORT, DB_LORD_POSTGRES_DB,
  DB_LORD_POSTGRES_USER, DB_LORD_POSTGRES_PASSWORD, DB_LORD_INFLUX_URL
  DB_LORD_INFLUX_ORG, DB_LORD_INFLUX_BUCKET, DB_LORD_INFLUX_TOKEN
                                      (default: INFLUX_ORG, INFLUX_BUCKET, INFLUX_TOKEN)
  GARMIN_CLIENT_ID, GARMIN_CLIENT_SECRET (optional; Garmin OAuth app of cloud-connector)
  POLAR_CLIENT_ID, POLAR_CLIENT_SECRET   (optional; Polar AccessLink OAuth app of cloud-connector)
  GOOGLE_HEALTH_CLIENT_ID, GOOGLE_HEALTH_CLIENT_SECRET (optional; Google Health / Fitbit OAuth app of cloud-connector)
  OURA_CLIENT_ID, OURA_CLIENT_SECRET     (optional; Oura Ring OAuth app of cloud-connector)
  WHOOP_CLIENT_ID, WHOOP_CLIENT_SECRET   (optional; Whoop Developer OAuth app of cloud-connector)
  WITHINGS_CLIENT_ID, WITHINGS_CLIENT_SECRET (optional; Withings Health OAuth app of cloud-connector)
  CLOUD_CONNECTOR_NAMESPACE           (default: cloud-connector)
  CLOUD_CONNECTOR_SECRET_NAME         (default: cloud-connector-secrets)
  EXTRACTION_SERVICE_NAMESPACE        (default: extraction-service)
  EXTRACTION_SERVICE_SECRET_NAME      (default: extraction-service-secrets)
  CLICKHOUSE_NAMESPACE                (default: clickhouse)
  CLICKHOUSE_RELEASE                  (default: clickhouse-telemetry)
  CLICKHOUSE_CA_DIR                   (default: ./secrets/clickhouse; private CA for the ClickHouse certificate)
  CLICKHOUSE_CA_NAMESPACES            (namespaces that get the telemetry-clickhouse-ca ConfigMap)
  KAFKA_NAMESPACE, KAFKA_CLUSTER_NAME (default: kafka, kafka; Strimzi cluster for the Kafka CA and users)
  TELEGRAF_NAMESPACE                  (default: telegraf)

Behavior:
  - Ensures namespaces exist.
  - Reuses existing non-placeholder JWT secret if found (unless rotation is forced).
  - Applies one shared JWT secret cleanly via merge-patch (preserving extra keys
    such as BREVO_API_KEY, GRAFANA_JWT_PRIVATE_KEY, GARMIN_CLIENT_ID/SECRET) to:
      * wearables-bff secret key: JWT_SECRET
      * grafana-auth secret key: APP_JWT_SECRET
      * importservice secret key: JWT_SECRET
      * cloud-connector secret key: JWT_SECRET
  - Applies grafana private key from GRAFANA_JWT_PRIVATE_KEY_PATH if not already present in cluster
  - Optionally generates a new RSA private key at GRAFANA_JWT_PRIVATE_KEY_PATH when missing.
  - Applies the prod-postgres secret from PROD_POSTGRES_PASSWORD and the db-lord
    secret from the DB_LORD_* variables; their charts do not create them.
    Without all of a secret's variables set, an existing secret is kept.
  - Applies the Garmin keys of the cloud-connector secret when both GARMIN_*
    variables are set JWT_SECRET.
  - Applies the operator tokens db-lord checks: CONTROL_WRITE_TOKEN,
    API_TOKEN_SERVICE_TOKEN and LEGACY_OPERATOR_TOKEN (db-lord), the same values
    to the BFF (LEGACY_OPERATOR_TOKEN as DATABASE_OPERATOR_TOKEN) and to the
    extraction-service (as DB_LORD_OPERATOR_TOKEN). Existing values are reused
    (db-lord first, then the BFF); missing ones are generated.
  - Applies the ClickHouse prerequisites: generated admin, reader and receipt
    passwords (existing values are never changed, since ClickHouse keeps the
    first ones), a server certificate from a private CA in CLICKHOUSE_CA_DIR,
    the CA ConfigMaps, the Kafka CA and the telemetry-sink Kafka password from
    Strimzi, and the receipt and reader passwords for importservice and db-lord.
  - When the telemetry-cloud-connector and telemetry-telegraf KafkaUsers exist,
    applies their SCRAM settings and the Kafka CA for the cloud-connector and
    Telegraf (used once their charts enable the SCRAM listener).
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

if ! command -v kubectl >/dev/null 2>&1; then
  echo "Error: kubectl is required but not found in PATH." >&2
  exit 1
fi

if ! command -v openssl >/dev/null 2>&1; then
  echo "Error: openssl is required but not found in PATH." >&2
  exit 1
fi

ensure_grafana_private_key_file() {
  if [[ -f "${GRAFANA_JWT_PRIVATE_KEY_PATH}" ]]; then
    return 0
  fi

  if [[ "${GENERATE_GRAFANA_JWT_PRIVATE_KEY_IF_MISSING}" == "true" ]]; then
    mkdir -p "$(dirname "${GRAFANA_JWT_PRIVATE_KEY_PATH}")"
    echo "Grafana private key not found; generating RSA key at ${GRAFANA_JWT_PRIVATE_KEY_PATH}." >&2
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out "${GRAFANA_JWT_PRIVATE_KEY_PATH}" >/dev/null
    chmod 600 "${GRAFANA_JWT_PRIVATE_KEY_PATH}"
    return 0
  fi

  echo "Error: Grafana private key file not found: ${GRAFANA_JWT_PRIVATE_KEY_PATH}" >&2
  echo "Set GENERATE_GRAFANA_JWT_PRIVATE_KEY_IF_MISSING=true to create it automatically." >&2
  exit 1
}

decode_b64() {
  local encoded="$1"
  if [[ -z "${encoded}" ]]; then
    return 0
  fi
  printf '%s' "${encoded}" | openssl base64 -d -A 2>/dev/null || true
}

encode_b64() {
  printf '%s' "$1" | openssl base64 -A
}

read_secret_key() {
  local namespace="$1"
  local secret_name="$2"
  local key="$3"
  local encoded
  encoded="$(kubectl -n "${namespace}" get secret "${secret_name}" -o "jsonpath={.data.${key}}" 2>/dev/null || true)"
  decode_b64 "${encoded}"
}

ensure_namespace() {
  local namespace="$1"
  if ! kubectl get namespace "${namespace}" >/dev/null 2>&1; then
    kubectl create namespace "${namespace}" >/dev/null
    echo "Created namespace: ${namespace}"
  fi
}

# upsert_secret_key <namespace> <secret_name> <key> <value>
upsert_secret_key() {
  local namespace="$1" secret_name="$2" key="$3" value="$4"
  local encoded
  ensure_namespace "${namespace}"
  encoded="$(encode_b64 "${value}")"
  if kubectl -n "${namespace}" get secret "${secret_name}" >/dev/null 2>&1; then
    kubectl -n "${namespace}" patch secret "${secret_name}" --type=merge \
      -p "{\"data\":{\"${key}\":\"${encoded}\"}}" >/dev/null
  else
    kubectl -n "${namespace}" create secret generic "${secret_name}" \
      --from-literal="${key}=${value}" \
      --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  fi
}

is_usable_jwt_secret() {
  local value="$1"
  [[ -n "${value}" && "${value}" != "dev-secret" ]]
}

select_shared_jwt_secret() {
  local entry ns secret_name key candidate

  if [[ "${ROTATE_SHARED_APP_JWT_SECRET}" == "true" ]]; then
    echo "Rotation enabled: generating a new shared JWT secret." >&2
    openssl rand -base64 48 | tr -d '\r\n'
    return 0
  fi

  if [[ -n "${SHARED_APP_JWT_SECRET}" ]]; then
    echo "Using SHARED_APP_JWT_SECRET from environment." >&2
    printf '%s' "${SHARED_APP_JWT_SECRET}"
    return 0
  fi

  for entry in \
    "${IMPORTSERVICE_NAMESPACE}|${IMPORTSERVICE_SECRET_NAME}|JWT_SECRET" \
    "${CLOUD_CONNECTOR_NAMESPACE}|${CLOUD_CONNECTOR_SECRET_NAME}|JWT_SECRET" \
    "${BFF_NAMESPACE}|${BFF_SECRET_NAME}|JWT_SECRET" \
    "${GRAFANA_NAMESPACE}|${GRAFANA_SECRET_NAME}|APP_JWT_SECRET"
  do
    IFS='|' read -r ns secret_name key <<< "${entry}"
    candidate="$(read_secret_key "${ns}" "${secret_name}" "${key}")"
    if is_usable_jwt_secret "${candidate}"; then
      echo "Reusing existing ${ns}/${secret_name} ${key}." >&2
      printf '%s' "${candidate}"
      return 0
    fi
  done

  echo "Generating new shared JWT secret." >&2
  openssl rand -base64 48 | tr -d '\r\n'
}

ensure_namespace "${BFF_NAMESPACE}"
ensure_namespace "${GRAFANA_NAMESPACE}"

SHARED_APP_JWT_SECRET="$(select_shared_jwt_secret)"

# BFF: BREVO_API_KEY
if kubectl -n "${BFF_NAMESPACE}" get secret "${BFF_SECRET_NAME}" >/dev/null 2>&1; then
  upsert_secret_key "${BFF_NAMESPACE}" "${BFF_SECRET_NAME}" "JWT_SECRET" "${SHARED_APP_JWT_SECRET}"
  if [[ -n "${BREVO_API_KEY}" ]]; then
    upsert_secret_key "${BFF_NAMESPACE}" "${BFF_SECRET_NAME}" "BREVO_API_KEY" "${BREVO_API_KEY}"
  fi
else
  kubectl -n "${BFF_NAMESPACE}" create secret generic "${BFF_SECRET_NAME}" \
    --from-literal=JWT_SECRET="${SHARED_APP_JWT_SECRET}" \
    --from-literal=BREVO_API_KEY="${BREVO_API_KEY}" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
fi
kubectl -n "${BFF_NAMESPACE}" annotate secret "${BFF_SECRET_NAME}" \
  helm.sh/resource-policy=keep argocd.argoproj.io/sync-options=Prune=false --overwrite >/dev/null

# Grafana proxy
existing_grafana_priv="$(read_secret_key "${GRAFANA_NAMESPACE}" "${GRAFANA_SECRET_NAME}" "GRAFANA_JWT_PRIVATE_KEY")"
if [[ -n "${existing_grafana_priv}" && ! -f "${GRAFANA_JWT_PRIVATE_KEY_PATH}" ]]; then
  upsert_secret_key "${GRAFANA_NAMESPACE}" "${GRAFANA_SECRET_NAME}" "APP_JWT_SECRET" "${SHARED_APP_JWT_SECRET}"
else
  ensure_grafana_private_key_file
  grafana_priv_content="$(cat "${GRAFANA_JWT_PRIVATE_KEY_PATH}")"
  upsert_secret_key "${GRAFANA_NAMESPACE}" "${GRAFANA_SECRET_NAME}" "APP_JWT_SECRET" "${SHARED_APP_JWT_SECRET}"
  upsert_secret_key "${GRAFANA_NAMESPACE}" "${GRAFANA_SECRET_NAME}" "GRAFANA_JWT_PRIVATE_KEY" "${grafana_priv_content}"
fi

upsert_secret_key "${IMPORTSERVICE_NAMESPACE}" "${IMPORTSERVICE_SECRET_NAME}" "JWT_SECRET" "${SHARED_APP_JWT_SECRET}"
upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "JWT_SECRET" "${SHARED_APP_JWT_SECRET}"

echo "Applied secrets:"
echo "  - ${BFF_NAMESPACE}/${BFF_SECRET_NAME} (JWT_SECRET, preserved/updated BREVO_API_KEY)"
echo "  - ${GRAFANA_NAMESPACE}/${GRAFANA_SECRET_NAME} (APP_JWT_SECRET, GRAFANA_JWT_PRIVATE_KEY)"
echo "  - ${IMPORTSERVICE_NAMESPACE}/${IMPORTSERVICE_SECRET_NAME} (JWT_SECRET)"
echo "  - ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (JWT_SECRET)"

DB_LORD_VARS=(
  DB_LORD_POSTGRES_SERVER DB_LORD_POSTGRES_PORT DB_LORD_POSTGRES_DB
  DB_LORD_POSTGRES_USER DB_LORD_POSTGRES_PASSWORD DB_LORD_INFLUX_URL
  DB_LORD_INFLUX_ORG DB_LORD_INFLUX_BUCKET DB_LORD_INFLUX_TOKEN
)

# secret_vars_set <namespace> <secret name> <variable...>
# Succeeds when all variables are set, so the caller applies the secret. If not,
# an existing secret is kept (returns 1); without one, the script stops.
secret_vars_set() {
  local namespace="$1" secret_name="$2" var
  shift 2
  local missing=()
  for var in "$@"; do
    [[ -n "${!var:-}" ]] || missing+=("${var}")
  done
  if [[ ${#missing[@]} -eq 0 ]]; then
    return 0
  fi
  if kubectl -n "${namespace}" get secret "${secret_name}" >/dev/null 2>&1; then
    echo "  - kept existing ${namespace}/${secret_name} (not set: ${missing[*]})"
    return 1
  fi
  echo "Error: ${namespace}/${secret_name} does not exist and these variables are not set: ${missing[*]}" >&2
  exit 1
}

if secret_vars_set "${PROD_POSTGRES_NAMESPACE}" "${PROD_POSTGRES_SECRET_NAME}" PROD_POSTGRES_PASSWORD; then
  ensure_namespace "${PROD_POSTGRES_NAMESPACE}"
  kubectl -n "${PROD_POSTGRES_NAMESPACE}" create secret generic "${PROD_POSTGRES_SECRET_NAME}" \
    --from-literal=POSTGRES_PASSWORD="${PROD_POSTGRES_PASSWORD}" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  echo "  - ${PROD_POSTGRES_NAMESPACE}/${PROD_POSTGRES_SECRET_NAME} (POSTGRES_PASSWORD)"
fi
# Older versions of the chart created this secret with Helm; without this, a
# later helm upgrade of the release would delete it.
kubectl -n "${PROD_POSTGRES_NAMESPACE}" annotate secret "${PROD_POSTGRES_SECRET_NAME}" \
  helm.sh/resource-policy=keep --overwrite >/dev/null

if secret_vars_set "${DB_LORD_NAMESPACE}" "${DB_LORD_SECRET_NAME}" "${DB_LORD_VARS[@]}"; then
  ensure_namespace "${DB_LORD_NAMESPACE}"
  kubectl -n "${DB_LORD_NAMESPACE}" create secret generic "${DB_LORD_SECRET_NAME}" \
    --from-literal=POSTGRES_SERVER="${DB_LORD_POSTGRES_SERVER}" \
    --from-literal=POSTGRES_PORT="${DB_LORD_POSTGRES_PORT}" \
    --from-literal=POSTGRES_DB="${DB_LORD_POSTGRES_DB}" \
    --from-literal=POSTGRES_USER="${DB_LORD_POSTGRES_USER}" \
    --from-literal=POSTGRES_PASSWORD="${DB_LORD_POSTGRES_PASSWORD}" \
    --from-literal=INFLUX_URL="${DB_LORD_INFLUX_URL}" \
    --from-literal=INFLUX_ORG="${DB_LORD_INFLUX_ORG}" \
    --from-literal=INFLUX_BUCKET="${DB_LORD_INFLUX_BUCKET}" \
    --from-literal=INFLUX_TOKEN="${DB_LORD_INFLUX_TOKEN}" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  echo "  - ${DB_LORD_NAMESPACE}/${DB_LORD_SECRET_NAME} (POSTGRES_*, INFLUX_*)"
fi

# Garmin is optional in the cloud-connector chart, so missing variables only skip
if [[ -n "${GARMIN_CLIENT_ID}" && -n "${GARMIN_CLIENT_SECRET}" ]]; then
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "GARMIN_CLIENT_ID" "${GARMIN_CLIENT_ID}"
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "GARMIN_CLIENT_SECRET" "${GARMIN_CLIENT_SECRET}"
  echo "  - ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (GARMIN_CLIENT_ID, GARMIN_CLIENT_SECRET)"
else
  echo "  - kept/skipped Garmin keys in ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (GARMIN_CLIENT_ID and GARMIN_CLIENT_SECRET not set)"
fi

# Polar is optional in the cloud-connector chart, so missing variables only skip
if [[ -n "${POLAR_CLIENT_ID}" && -n "${POLAR_CLIENT_SECRET}" ]]; then
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "POLAR_CLIENT_ID" "${POLAR_CLIENT_ID}"
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "POLAR_CLIENT_SECRET" "${POLAR_CLIENT_SECRET}"
  echo "  - ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (POLAR_CLIENT_ID, POLAR_CLIENT_SECRET)"
else
  echo "  - kept/skipped Polar keys in ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (POLAR_CLIENT_ID and POLAR_CLIENT_SECRET not set)"
fi

# Google Health (Fitbit & Pixel Watch) is optional in the cloud-connector chart, so missing variables only skip
if [[ -n "${GOOGLE_HEALTH_CLIENT_ID}" && -n "${GOOGLE_HEALTH_CLIENT_SECRET}" ]]; then
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "GOOGLE_HEALTH_CLIENT_ID" "${GOOGLE_HEALTH_CLIENT_ID}"
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "GOOGLE_HEALTH_CLIENT_SECRET" "${GOOGLE_HEALTH_CLIENT_SECRET}"
  echo "  - ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (GOOGLE_HEALTH_CLIENT_ID, GOOGLE_HEALTH_CLIENT_SECRET)"
else
  echo "  - kept/skipped Google Health keys in ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (GOOGLE_HEALTH_CLIENT_ID and GOOGLE_HEALTH_CLIENT_SECRET not set)"
fi

# Oura Ring is optional in the cloud-connector chart, so missing variables only skip
if [[ -n "${OURA_CLIENT_ID}" && -n "${OURA_CLIENT_SECRET}" ]]; then
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "OURA_CLIENT_ID" "${OURA_CLIENT_ID}"
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "OURA_CLIENT_SECRET" "${OURA_CLIENT_SECRET}"
  echo "  - ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (OURA_CLIENT_ID, OURA_CLIENT_SECRET)"
else
  echo "  - kept/skipped Oura keys in ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (OURA_CLIENT_ID and OURA_CLIENT_SECRET not set)"
fi

# Whoop Developer is optional in the cloud-connector chart, so missing variables only skip
if [[ -n "${WHOOP_CLIENT_ID}" && -n "${WHOOP_CLIENT_SECRET}" ]]; then
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "WHOOP_CLIENT_ID" "${WHOOP_CLIENT_ID}"
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "WHOOP_CLIENT_SECRET" "${WHOOP_CLIENT_SECRET}"
  echo "  - ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (WHOOP_CLIENT_ID, WHOOP_CLIENT_SECRET)"
else
  echo "  - kept/skipped Whoop keys in ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (WHOOP_CLIENT_ID and WHOOP_CLIENT_SECRET not set)"
fi

# Withings Health is optional in the cloud-connector chart, so missing variables only skip
if [[ -n "${WITHINGS_CLIENT_ID}" && -n "${WITHINGS_CLIENT_SECRET}" ]]; then
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "WITHINGS_CLIENT_ID" "${WITHINGS_CLIENT_ID}"
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" "${CLOUD_CONNECTOR_SECRET_NAME}" "WITHINGS_CLIENT_SECRET" "${WITHINGS_CLIENT_SECRET}"
  echo "  - ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (WITHINGS_CLIENT_ID, WITHINGS_CLIENT_SECRET)"
else
  echo "  - kept/skipped Withings keys in ${CLOUD_CONNECTOR_NAMESPACE}/${CLOUD_CONNECTOR_SECRET_NAME} (WITHINGS_CLIENT_ID and WITHINGS_CLIENT_SECRET not set)"
fi

# operator_token <db-lord key> <BFF key>
# Prints the existing value (db-lord first, then the BFF) or a new random one.
operator_token() {
  local value
  value="$(read_secret_key "${DB_LORD_NAMESPACE}" "${DB_LORD_SECRET_NAME}" "$1")"
  if [[ -z "${value}" ]]; then
    value="$(read_secret_key "${BFF_NAMESPACE}" "${BFF_SECRET_NAME}" "$2")"
  fi
  if [[ -z "${value}" ]]; then
    echo "Generating new $1." >&2
    value="$(openssl rand -hex 32)"
  fi
  printf '%s' "${value}"
}

control_write_token="$(operator_token CONTROL_WRITE_TOKEN CONTROL_WRITE_TOKEN)"
api_token_service_token="$(operator_token API_TOKEN_SERVICE_TOKEN API_TOKEN_SERVICE_TOKEN)"
legacy_operator_token="$(operator_token LEGACY_OPERATOR_TOKEN DATABASE_OPERATOR_TOKEN)"

upsert_secret_key "${DB_LORD_NAMESPACE}" "${DB_LORD_SECRET_NAME}" "CONTROL_WRITE_TOKEN" "${control_write_token}"
upsert_secret_key "${DB_LORD_NAMESPACE}" "${DB_LORD_SECRET_NAME}" "API_TOKEN_SERVICE_TOKEN" "${api_token_service_token}"
upsert_secret_key "${DB_LORD_NAMESPACE}" "${DB_LORD_SECRET_NAME}" "LEGACY_OPERATOR_TOKEN" "${legacy_operator_token}"
upsert_secret_key "${BFF_NAMESPACE}" "${BFF_SECRET_NAME}" "CONTROL_WRITE_TOKEN" "${control_write_token}"
upsert_secret_key "${BFF_NAMESPACE}" "${BFF_SECRET_NAME}" "API_TOKEN_SERVICE_TOKEN" "${api_token_service_token}"
upsert_secret_key "${BFF_NAMESPACE}" "${BFF_SECRET_NAME}" "DATABASE_OPERATOR_TOKEN" "${legacy_operator_token}"
upsert_secret_key "${EXTRACTION_SERVICE_NAMESPACE}" "${EXTRACTION_SERVICE_SECRET_NAME}" "DB_LORD_OPERATOR_TOKEN" "${legacy_operator_token}"
# Older versions of the extraction-service chart created this secret. Detach it
# from Argo CD and Helm, so they do not delete it now that the chart does not.
kubectl -n "${EXTRACTION_SERVICE_NAMESPACE}" annotate secret "${EXTRACTION_SERVICE_SECRET_NAME}" \
  helm.sh/resource-policy=keep argocd.argoproj.io/sync-options=Prune=false \
  argocd.argoproj.io/tracking-id- --overwrite >/dev/null
echo "  - operator tokens in ${DB_LORD_NAMESPACE}/${DB_LORD_SECRET_NAME}, ${BFF_NAMESPACE}/${BFF_SECRET_NAME}, ${EXTRACTION_SERVICE_NAMESPACE}/${EXTRACTION_SERVICE_SECRET_NAME}"

# ClickHouse telemetry prerequisites
ch_secret="${CLICKHOUSE_RELEASE}-users"
ch_admin="$(read_secret_key "${CLICKHOUSE_NAMESPACE}" "${ch_secret}" CLICKHOUSE_PASSWORD)"
ch_reader="$(read_secret_key "${CLICKHOUSE_NAMESPACE}" "${ch_secret}" TELEMETRY_READER_PASSWORD)"
ch_receipt="$(read_secret_key "${CLICKHOUSE_NAMESPACE}" "${ch_secret}" TELEMETRY_RECEIPT_PASSWORD)"
upsert_secret_key "${CLICKHOUSE_NAMESPACE}" "${ch_secret}" CLICKHOUSE_USER telemetry_admin
upsert_secret_key "${CLICKHOUSE_NAMESPACE}" "${ch_secret}" CLICKHOUSE_PASSWORD "${ch_admin:-$(openssl rand -hex 32)}"
upsert_secret_key "${CLICKHOUSE_NAMESPACE}" "${ch_secret}" TELEMETRY_READER_PASSWORD "${ch_reader:-$(openssl rand -hex 32)}"
upsert_secret_key "${CLICKHOUSE_NAMESPACE}" "${ch_secret}" TELEMETRY_RECEIPT_PASSWORD "${ch_receipt:-$(openssl rand -hex 32)}"
ch_reader="$(read_secret_key "${CLICKHOUSE_NAMESPACE}" "${ch_secret}" TELEMETRY_READER_PASSWORD)"
ch_receipt="$(read_secret_key "${CLICKHOUSE_NAMESPACE}" "${ch_secret}" TELEMETRY_RECEIPT_PASSWORD)"
upsert_secret_key "${IMPORTSERVICE_NAMESPACE}" importservice-telemetry CLICKHOUSE_RECEIPT_PASSWORD "${ch_receipt}"
upsert_secret_key "${DB_LORD_NAMESPACE}" db-lord-telemetry CLICKHOUSE_PASSWORD "${ch_reader}"
for entry in "${CLICKHOUSE_NAMESPACE}|${ch_secret}" "${IMPORTSERVICE_NAMESPACE}|importservice-telemetry" \
  "${DB_LORD_NAMESPACE}|db-lord-telemetry"; do
  IFS='|' read -r ns secret_name <<< "${entry}"
  kubectl -n "${ns}" annotate secret "${secret_name}" \
    helm.sh/resource-policy=keep argocd.argoproj.io/sync-options=Prune=false --overwrite >/dev/null
done
echo "  - ${CLICKHOUSE_NAMESPACE}/${ch_secret}, ${IMPORTSERVICE_NAMESPACE}/importservice-telemetry, ${DB_LORD_NAMESPACE}/db-lord-telemetry (ClickHouse passwords)"

# Server certificate for the in-cluster name, from a private CA kept outside the cluster.
ch_tls_secret="${CLICKHOUSE_RELEASE}-tls"
mkdir -p "${CLICKHOUSE_CA_DIR}"
chmod 700 "${CLICKHOUSE_CA_DIR}"
if [[ ! -f "${CLICKHOUSE_CA_DIR}/ca.key" ]]; then
  echo "Generating ClickHouse CA in ${CLICKHOUSE_CA_DIR}." >&2
  (umask 077 && openssl req -x509 -newkey rsa:3072 -nodes -days 3650 -subj "/CN=wearables-telemetry-ca" \
    -keyout "${CLICKHOUSE_CA_DIR}/ca.key" -out "${CLICKHOUSE_CA_DIR}/ca.crt" 2>/dev/null)
fi
if ! kubectl -n "${CLICKHOUSE_NAMESPACE}" get secret "${ch_tls_secret}" >/dev/null 2>&1; then
  ch_host="${CLICKHOUSE_RELEASE}.${CLICKHOUSE_NAMESPACE}.svc.cluster.local"
  ch_tmp="$(mktemp -d)"
  (umask 077
    openssl req -newkey rsa:3072 -nodes -subj "/CN=${ch_host}" \
      -keyout "${ch_tmp}/tls.key" -out "${ch_tmp}/tls.csr" 2>/dev/null
    printf 'subjectAltName=DNS:%s,DNS:%s\nextendedKeyUsage=serverAuth\n' "${ch_host}" "${CLICKHOUSE_RELEASE}" > "${ch_tmp}/ext"
    openssl x509 -req -in "${ch_tmp}/tls.csr" -CA "${CLICKHOUSE_CA_DIR}/ca.crt" -CAkey "${CLICKHOUSE_CA_DIR}/ca.key" \
      -CAcreateserial -CAserial "${ch_tmp}/ca.srl" -days 825 -extfile "${ch_tmp}/ext" -out "${ch_tmp}/tls.crt" 2>/dev/null)
  kubectl -n "${CLICKHOUSE_NAMESPACE}" create secret tls "${ch_tls_secret}" \
    --cert="${ch_tmp}/tls.crt" --key="${ch_tmp}/tls.key" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  rm -rf "${ch_tmp}"
  echo "  - ${CLICKHOUSE_NAMESPACE}/${ch_tls_secret} (certificate for ${ch_host}, valid 825 days)"
fi
for ns in ${CLICKHOUSE_CA_NAMESPACES}; do
  ensure_namespace "${ns}"
  kubectl -n "${ns}" create configmap telemetry-clickhouse-ca --from-file=ca.crt="${CLICKHOUSE_CA_DIR}/ca.crt" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
done
echo "  - telemetry-clickhouse-ca ConfigMap in: ${CLICKHOUSE_CA_NAMESPACES}"

# Kafka CA and the sink's SCRAM password, both created by Strimzi.
kafka_ca="$(read_secret_key "${KAFKA_NAMESPACE}" "${KAFKA_CLUSTER_NAME}-cluster-ca-cert" 'ca\.crt')"
sink_password="$(read_secret_key "${KAFKA_NAMESPACE}" telemetry-sink password)"
if [[ -n "${kafka_ca}" && -n "${sink_password}" ]]; then
  kubectl -n "${CLICKHOUSE_NAMESPACE}" create configmap telemetry-kafka-ca --from-literal=ca.crt="${kafka_ca}" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  upsert_secret_key "${CLICKHOUSE_NAMESPACE}" "${CLICKHOUSE_RELEASE}-kafka" password "${sink_password}"
  echo "  - ${CLICKHOUSE_NAMESPACE}/telemetry-kafka-ca, ${CLICKHOUSE_NAMESPACE}/${CLICKHOUSE_RELEASE}-kafka (from Strimzi)"
else
  echo "  - skipped Kafka CA and sink password: apply the telemetry KafkaUsers first, then run again"
fi

# SCRAM credentials for the existing Kafka clients, once their KafkaUsers exist.
# Strimzi generates alphanumeric passwords, so they can be placed in JSON as is.
cc_password="$(read_secret_key "${KAFKA_NAMESPACE}" telemetry-cloud-connector password)"
if [[ -n "${kafka_ca}" && -n "${cc_password}" ]]; then
  cc_security="$(printf '{"security.protocol":"SASL_SSL","sasl.mechanism":"SCRAM-SHA-512","sasl.username":"telemetry-cloud-connector","sasl.password":"%s","ssl.ca.location":"/etc/kafka-ca/ca.crt"}' "${cc_password}")"
  upsert_secret_key "${CLOUD_CONNECTOR_NAMESPACE}" cloud-connector-kafka KAFKA_SECURITY_JSON "${cc_security}"
  kubectl -n "${CLOUD_CONNECTOR_NAMESPACE}" create configmap telemetry-kafka-ca --from-literal=ca.crt="${kafka_ca}" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  echo "  - ${CLOUD_CONNECTOR_NAMESPACE}/cloud-connector-kafka, ${CLOUD_CONNECTOR_NAMESPACE}/telemetry-kafka-ca"
fi
telegraf_password="$(read_secret_key "${KAFKA_NAMESPACE}" telemetry-telegraf password)"
if [[ -n "${kafka_ca}" && -n "${telegraf_password}" ]]; then
  upsert_secret_key "${TELEGRAF_NAMESPACE}" telemetry-telegraf-kafka password "${telegraf_password}"
  kubectl -n "${TELEGRAF_NAMESPACE}" create configmap telemetry-kafka-ca --from-literal=ca.crt="${kafka_ca}" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
  echo "  - ${TELEGRAF_NAMESPACE}/telemetry-telegraf-kafka, ${TELEGRAF_NAMESPACE}/telemetry-kafka-ca"
fi
