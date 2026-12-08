#!/usr/bin/env bash
# Sets up a new production cluster with Argo CD: installs what Argo CD does not
# manage, restores the Sealing Key, installs Argo CD and the root application,
# then installs what has to come after the applications. See README_ARGO.md.
#
#   ./gitops/setup/setup-argo.sh --sealing-key <backup.yaml>   # normal case
#   ./gitops/setup/setup-argo.sh --new-key                     # no backup exists
#
# Runs against the current kubectl context. Every step can be run again.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GITOPS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
APPS_DIR="$GITOPS_DIR/apps"
SECRETS_DIR="$GITOPS_DIR/secrets"
CERT_FILE="$SECRETS_DIR/sealed-secrets-cert.pem"
TIMEOUT="15m"

# Pinned to what production runs (checked 2026-12-03).
ARGOCD_VERSION="v3.6.1"
CERT_MANAGER_VERSION="v1.13.0"
STRIMZI_VERSION="0.49.1"
# Same CRDs as gitops/local/setup-local.sh; production runs Traefik v3.8.
TRAEFIK_CRDS="https://github.com/traefik/traefik-helm-chart/traefik/crds?ref=v28.0.0"
STORAGE_CLASS="cinder-csi"
INGRESS_HOST="${INGRESS_HOST:-wearables.charite.de}"

SEALING_KEY=""
NEW_KEY=false
ASSUME_YES=false

usage() {
  cat <<'EOF'
Usage:
  ./gitops/setup/setup-argo.sh --sealing-key <file> [--yes]
  ./gitops/setup/setup-argo.sh --new-key [--yes]

  --sealing-key <file>  backup of the Sealing Key (gitops/secrets/README.md,
                        section 9); restored before the controller starts
  --new-key             no backup exists: the controller creates a new key, the
                        script writes its certificate to
                        gitops/secrets/sealed-secrets-cert.pem and stops; every
                        value has to be sealed again (see README_ARGO.md)
  --yes                 do not ask before changing the cluster

Environment:
  ACME_EMAIL            contact email for the Let's Encrypt ClusterIssuer
                        (asked for if not set and the issuer does not exist)
  INFLUX_ADMIN_PASSWORD password of the InfluxDB admin user on an empty volume
                        (asked for if not set and InfluxDB is not set up yet)
  INFLUX_ADMIN_USER     default: admin
  INGRESS_HOST          default: wearables.charite.de
EOF
}

die() { echo "error: $*" >&2; exit 1; }
step() { printf '\n==> %s\n' "$*"; }
k() { kubectl "$@"; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --sealing-key)
      [[ $# -ge 2 ]] || die "--sealing-key needs a file"
      SEALING_KEY="$2"; shift 2 ;;
    --new-key) NEW_KEY=true; shift ;;
    --yes) ASSUME_YES=true; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done

if [[ -n "$SEALING_KEY" ]] && $NEW_KEY; then
  die "use either --sealing-key or --new-key"
fi
if [[ -z "$SEALING_KEY" ]] && ! $NEW_KEY; then
  usage >&2; exit 1
fi

# --- preflight ---

for tool in kubectl helm jq openssl; do
  command -v "$tool" >/dev/null 2>&1 || die "$tool is required"
done
[[ -z "$SEALING_KEY" || -f "$SEALING_KEY" ]] || die "file not found: $SEALING_KEY"

CONTEXT="$(kubectl config current-context 2>/dev/null)" || die "no current kubectl context"
k get namespace kube-system >/dev/null 2>&1 || die "cluster of context '$CONTEXT' is not reachable"
k get storageclass "$STORAGE_CLASS" >/dev/null 2>&1 \
  || die "storage class '$STORAGE_CLASS' is missing (Kafka, Postgres, InfluxDB and Grafana use it)"

if ! $ASSUME_YES; then
  read -r -p "Set up the Wearables platform in context '$CONTEXT'? [y/N] " answer
  [[ "$answer" =~ ^[Yy]$ ]] || { echo "Aborted."; exit 0; }
fi

# --- helpers ---

ensure_namespace() {
  k create namespace "$1" --dry-run=client -o yaml | k apply -f - >/dev/null
}

# Certificate (PEM) of the newest active Sealing Key in the cluster.
live_cert() {
  k get secret -n kube-system -l sealedsecrets.bitnami.com/sealed-secrets-key=active -o json \
    | jq -r '.items | sort_by(.metadata.creationTimestamp) | last | .data["tls.crt"] // empty' \
    | base64 -d
}

# Value of one key of a Secret, without printing it.
secret_value() {
  k get secret "$2" -n "$1" -o json | jq -r --arg k "$3" '.data[$k] // empty' | base64 -d
}

# The applications the root application creates, from the same chart.
app_names() {
  helm template apps "$GITOPS_DIR/setup/argocd/apps" \
    | awk '/^kind: Application$/ { f = 1; next } f && /^  name: / { print $2; f = 0 }'
}

wait_app() {
  local app="$1"
  echo "waiting for $app"
  until k get applications.argoproj.io "$app" -n argocd >/dev/null 2>&1; do sleep 5; done
  k wait applications.argoproj.io/"$app" -n argocd \
    --for=jsonpath='{.status.sync.status}'=Synced --timeout="$TIMEOUT" >/dev/null
  k wait applications.argoproj.io/"$app" -n argocd \
    --for=jsonpath='{.status.health.status}'=Healthy --timeout="$TIMEOUT" >/dev/null
}

# --- 1. what the applications need beforehand ---

step "cert-manager $CERT_MANAGER_VERSION"
if ! k get deployment cert-manager -n cert-manager >/dev/null 2>&1; then
  k apply -f "https://github.com/cert-manager/cert-manager/releases/download/${CERT_MANAGER_VERSION}/cert-manager.yaml" >/dev/null
fi
k wait deployment --all -n cert-manager --for=condition=Available --timeout="$TIMEOUT"

step "Traefik CRDs"
if ! k get crd ingressroutes.traefik.io >/dev/null 2>&1; then
  k apply --server-side -k "$TRAEFIK_CRDS" >/dev/null
fi

step "Let's Encrypt ClusterIssuer"
# Not part of the Argo CD application traefik (clusterIssuer.enabled: false).
if ! k get clusterissuer letsencrypt-prod >/dev/null 2>&1; then
  if [[ -z "${ACME_EMAIL:-}" ]]; then
    read -r -p "Contact email for Let's Encrypt: " ACME_EMAIL
  fi
  [[ -n "$ACME_EMAIL" ]] || die "ACME_EMAIL is required"
  helm template traefik "$GITOPS_DIR/network/ingresscontroller" -s templates/cluster-issuer.yaml \
    --set clusterIssuer.enabled=true --set-string clusterIssuer.email="$ACME_EMAIL" \
    | k apply -f -
fi

step "Strimzi Kafka operator $STRIMZI_VERSION"
helm upgrade --install strimzi-cluster-operator oci://quay.io/strimzi-helm/strimzi-kafka-operator \
  --version "$STRIMZI_VERSION" --namespace kafka --create-namespace --wait --timeout "$TIMEOUT"

step "Shared ingress resources (IngressClass, HTTPS redirect, timeouts, certificate)"
helm upgrade --install ingress "$GITOPS_DIR/network/ingress" \
  -f "$GITOPS_DIR/network/ingress/values.yaml" \
  --set ingress.httpOnly=false --set-string ingress.host="$INGRESS_HOST" \
  --namespace ingress --create-namespace

step "Namespaces of the SealedSecrets"
# The application "secrets" only creates its own namespace (default).
for dir in "$SECRETS_DIR"/prod/*/; do
  ensure_namespace "$(basename "$dir")"
done

# --- 2. Sealing Key ---

if [[ -n "$SEALING_KEY" ]]; then
  step "Restoring the Sealing Key"
  # Fields of the old cluster are removed; the values are never printed.
  key_json="$(k create --dry-run=client --validate=false -o json -f "$SEALING_KEY" | jq '
    (if .kind == "List" then .items else [.] end)
    | map(select(.kind == "Secret")
          | del(.metadata.resourceVersion, .metadata.uid, .metadata.creationTimestamp,
                .metadata.managedFields, .metadata.ownerReferences,
                .metadata.annotations["kubectl.kubernetes.io/last-applied-configuration"]))
    | {apiVersion: "v1", kind: "List", items: .}')"
  active="$(jq '[.items[] | select(.metadata.labels["sealedsecrets.bitnami.com/sealed-secrets-key"] == "active")] | length' <<<"$key_json")"
  [[ "$active" -gt 0 ]] || die "$SEALING_KEY contains no Secret labelled sealedsecrets.bitnami.com/sealed-secrets-key=active"
  # The backup must belong to the certificate the files in git are sealed with.
  match=false
  while IFS= read -r crt; do
    if [[ "$(printf '%s' "$crt" | base64 -d)" == "$(cat "$CERT_FILE")" ]]; then match=true; fi
  done < <(jq -r '.items[].data["tls.crt"]' <<<"$key_json")
  $match || die "no key in $SEALING_KEY matches $CERT_FILE: wrong backup?"
  jq '.items[].metadata.namespace = "kube-system"' <<<"$key_json" | k apply -f - >/dev/null
  unset key_json
  echo "restored"
  # On a run again: the controller only loads keys on start.
  if k get deployment sealed-secrets-controller -n kube-system >/dev/null 2>&1; then
    k rollout restart deployment/sealed-secrets-controller -n kube-system >/dev/null
  fi
fi

# --- 3. Argo CD and the applications ---

step "Argo CD $ARGOCD_VERSION"
ensure_namespace argocd
# Server-side apply: the CRDs are too large for the client-side annotation.
k apply -n argocd --server-side --force-conflicts \
  -f "https://raw.githubusercontent.com/argoproj/argo-cd/${ARGOCD_VERSION}/manifests/install.yaml" >/dev/null
k wait deployment --all -n argocd --for=condition=Available --timeout="$TIMEOUT"
k rollout status statefulset/argocd-application-controller -n argocd --timeout="$TIMEOUT"

step "Root application (gitops/setup/argocd/root-app.yaml, branch main)"
k apply -f "$SCRIPT_DIR/argocd/root-app.yaml"

step "Sealed Secrets controller"
wait_app sealed-secrets
k rollout status deployment/sealed-secrets-controller -n kube-system --timeout="$TIMEOUT"

if $NEW_KEY; then
  until [[ -n "$(live_cert)" ]]; do sleep 2; done
  live_cert > "$CERT_FILE"
  cat <<EOF

The controller created a new Sealing Key. Its certificate is now in
  $CERT_FILE
Nothing in gitops/secrets/prod can be decrypted with it. Next (README_ARGO.md, "Without a backup"):
  1. Back up the new key now (gitops/secrets/README.md, section 9).
  2. Seal every value again with ./gitops/secrets/seal.sh, commit the certificate
     and the files, merge to main.
  3. Run this script again with --sealing-key <new backup>.
EOF
  exit 0
fi

if [[ "$(live_cert)" != "$(cat "$CERT_FILE")" ]]; then
  die "the active Sealing Key does not match $CERT_FILE. The controller probably created a key of its own before the restore: delete that key Secret in kube-system, restart the controller and run the script again (gitops/secrets/README.md, section 9)."
fi
echo "Sealing Key matches $CERT_FILE"

step "Applications (they sync in parallel and retry; this takes a few minutes)"
while IFS= read -r app; do
  wait_app "$app"
done < <(app_names)

# --- 4. what comes after the applications ---

step "InfluxDB first-start setup"
allowed="$(k get --raw "/api/v1/namespaces/influx/services/influxdb-service:8086/proxy/api/v2/setup" | jq -r '.allowed')"
if [[ "$allowed" == "true" ]]; then
  # Org, bucket and token from the sealed db-lord-secrets, so db_lord can use them right away.
  if [[ -z "${INFLUX_ADMIN_PASSWORD:-}" ]]; then
    read -r -s -p "Password for the new InfluxDB admin user: " INFLUX_ADMIN_PASSWORD; echo
  fi
  [[ ${#INFLUX_ADMIN_PASSWORD} -ge 8 ]] || die "the InfluxDB password needs at least 8 characters"
  {
    secret_value db-lord db-lord-secrets INFLUX_ORG; echo
    secret_value db-lord db-lord-secrets INFLUX_BUCKET; echo
    secret_value db-lord db-lord-secrets INFLUX_TOKEN; echo
    printf '%s\n%s\n' "${INFLUX_ADMIN_USER:-admin}" "$INFLUX_ADMIN_PASSWORD"
  } | k exec -i -n influx deployment/influxdb-deployment -- sh -c '
      IFS= read -r org; IFS= read -r bucket; IFS= read -r token
      IFS= read -r user; IFS= read -r password
      influx setup --force --org "$org" --bucket "$bucket" --token "$token" \
        --username "$user" --password "$password" >/dev/null'
  unset INFLUX_ADMIN_PASSWORD
  echo "InfluxDB is set up with org, bucket and token of db-lord-secrets"
else
  echo "already set up"
fi

step "Telegraf"
# Its Influx token is still a Helm value (not a SealedSecret yet); it is read
# from db-lord-secrets and passed as a values file (not as an argument), so it
# is neither printed nor visible in the process list.
telegraf_values() {
  INFLUX_ORG="$(secret_value db-lord db-lord-secrets INFLUX_ORG)" \
  INFLUX_BUCKET="$(secret_value db-lord db-lord-secrets INFLUX_BUCKET)" \
  INFLUX_TOKEN="$(secret_value db-lord db-lord-secrets INFLUX_TOKEN)" \
  jq -n '{config: {influxProducer: {org: env.INFLUX_ORG, bucket: env.INFLUX_BUCKET, token: env.INFLUX_TOKEN}}}'
}
helm upgrade --install telegraf "$APPS_DIR/monitoring/telegraf" \
  -f "$APPS_DIR/monitoring/telegraf/values.yaml" \
  -f <(telegraf_values) \
  --namespace telegraf --create-namespace --wait --timeout "$TIMEOUT"

step "db-stats-exporter (in db-lord, reads db-lord-secrets)"
helm upgrade --install db-stats-exporter "$APPS_DIR/monitoring/db-stats-exporter" \
  -f "$APPS_DIR/monitoring/db-stats-exporter/values.yaml" \
  --namespace db-lord --wait --timeout "$TIMEOUT"

step "Prometheus"
helm upgrade --install prometheus "$APPS_DIR/monitoring/prometheus" \
  -f "$APPS_DIR/monitoring/prometheus/values.yaml" \
  --namespace prometheus --create-namespace --wait --timeout "$TIMEOUT"

step "Done"
k get applications -n argocd
cat <<EOF

Next (README_ARGO.md, "After the script"):
  1. Point DNS for $INGRESS_HOST to the external IP of the Traefik service:
       kubectl get service traefik -n ingress
     cert-manager then gets the certificates.
  2. Argo CD UI: kubectl port-forward -n argocd svc/argocd-server 8080:443
     user admin, password:
       kubectl get secret argocd-initial-admin-secret -n argocd -o jsonpath='{.data.password}' | base64 -d; echo
EOF
