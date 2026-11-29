#!/usr/bin/env bash
set -euo pipefail

# One-off migration (run by Tom): reads the existing production Secrets,
# seals them locally into prod/<namespace>/<secret>.yaml and prints the
# commands for the takeover. Values only pass through pipes and through a
# mktemp directory that is removed on exit; they are never printed, only
# short hashes are.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROD="${SCRIPT_DIR}/prod"
SHARED_VALUES="${SCRIPT_DIR}/shared-values.yaml"
CERT="${SCRIPT_DIR}/sealed-secrets-cert.pem"

# How to reach the cluster, e.g. KUBECTL="ssh <prod> kubectl".
KUBECTL="${KUBECTL:-kubectl}"

# The Runtime Secrets to migrate (inventory in the spec).
INVENTORY=(
  prod-postgres/prod-postgres-secret
  db-lord/db-lord-secrets
  wearables-bff/wearables-bff-secrets
  monitoring/grafana-auth-secrets
  importservice/importservice-secrets
  cloud-connector/cloud-connector-secrets
  extraction-service/extraction-service-secrets
  importservice/ingestion-signing
  kafka/ingestion-signing
)

# Keys that are not migrated: init.sql is the legacy init script with the old
# database passwords. More with --drop.
DROP=(
  prod-postgres/prod-postgres-secret/init.sql
)

# Keys that do not exist in the cluster yet and are read from a hidden prompt.
# An empty answer leaves the key out.
PROMPT=(
  prod-postgres/prod-postgres-secret/LAKEFS_PASSWORD
)

usage() {
  cat <<'EOF'
Usage:
  KUBECTL="ssh <prod> kubectl" ./gitops/secrets/migrate-from-cluster.sh \
      [--cert <path>] [--drop <namespace>/<secret>/<KEY>]... <namespace>/<secret> | --all
  KUBECTL="ssh <prod> kubectl" ./gitops/secrets/migrate-from-cluster.sh \
      --hashes <namespace>/<secret> | --all

Migrate (default): reads the Secret, keeps only its name, namespace, type and
data, and seals it with the local kubeseal into prod/<namespace>/<secret>.yaml
(overwriting it). Shared Values (shared-values.yaml) are taken from their
first existing target and written into every target; if the targets differ,
a warning shows short hashes. Prints the kubectl annotate commands for the
takeover (it does not run them) and a hash per key.

  --hashes        Only print key and short hash of the current Secret, to
                  compare with the migration output after the takeover.
  --drop <t>      Leave out this key (repeatable). Always dropped:
                  prod-postgres/prod-postgres-secret/init.sql
  --cert <path>   Certificate to seal with (default: sealed-secrets-cert.pem).
  KUBECTL         Command to reach the cluster (default: kubectl).
EOF
}

die() {
  echo "error: $*" >&2
  exit 1
}

warn() {
  echo "warning: $*" >&2
}

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

read -ra KUBECTL_CMD <<<"$KUBECTL"

# Prints "<NAME> <namespace>/<secret>/<KEY>" per Shared Value target (same
# fixed format as in seal.sh).
shared_targets() {
  awk '
    /^[^ #]/ { section = $1; next }
    section == "shared:" && /^  [A-Za-z0-9_]+:[[:space:]]*$/ { name = $1; sub(/:$/, "", name); next }
    section == "shared:" && /^    - / { print name, $2 }
  ' "$SHARED_VALUES"
}

check_secret_name() {
  [[ "$1" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?/[a-z0-9]([-.a-z0-9]*[a-z0-9])?$ ]] \
    || die "expected <namespace>/<secret>, got: $1"
}

in_inventory() {
  local entry
  for entry in "${INVENTORY[@]}"; do [[ "$entry" == "$1" ]] && return 0; done
  return 1
}

# Prints the path of a local copy of Secret $1 (<ns>/<name>), fetched once.
# A Secret that does not exist is stored as {}.
fetched() {
  local file="${TMP}/fetched/$1.json"
  if [[ ! -f "$file" ]]; then
    mkdir -p "$(dirname "$file")"
    # </dev/null: ssh would otherwise read the caller's stdin (loop input, prompt).
    "${KUBECTL_CMD[@]}" get secret -n "${1%/*}" "${1#*/}" -o json --ignore-not-found </dev/null >"$file"
    [[ -s "$file" ]] || echo '{}' >"$file"
  fi
  echo "$file"
}

exists() {
  jq -e '.metadata.name' "$(fetched "$1")" >/dev/null
}

# Prints the short hash of key $2 in Secret file $1 (hash of the base64 value).
key_hash() {
  jq -r --arg k "$2" '.data[$k]' "$1" | shasum -a 256 | cut -c1-12
}

print_hashes() {
  local file="$1" key
  while read -r key; do
    [[ -n "$key" ]] && printf '  %-32s %s\n' "$key" "$(key_hash "$file" "$key")"
  done < <(jq -r '.data // {} | keys[]' "$file")
}

# Builds the overrides (key -> base64 value) for Secret $1 from the Shared
# Values, into file $2. Warns when the existing targets differ.
shared_overrides() {
  local secret="$1" out="$2" name target source key hashes
  echo '{}' >"$out"
  while read -r name target; do
    [[ "${target%/*}" == "$secret" ]] || continue
    key="${target##*/}"
    source=""
    hashes=""
    while read -r _ t; do
      exists "${t%/*}" || continue
      jq -e --arg k "${t##*/}" '.data[$k] != null' "$(fetched "${t%/*}")" >/dev/null || continue
      [[ -n "$source" ]] || source="$t"
      hashes+="    ${t} $(key_hash "$(fetched "${t%/*}")" "${t##*/}")"$'\n'
    done < <(shared_targets | awk -v n="$name" '$1 == n')
    if [[ -z "$source" ]]; then
      warn "Shared Value ${name}: no target exists, ${target} is left out"
      continue
    fi
    if [[ "$(awk '{ print $2 }' <<<"${hashes%$'\n'}" | sort -u | wc -l)" -gt 1 ]]; then
      warn "Shared Value ${name}: the targets differ, ${source} is used:"$'\n'"${hashes%$'\n'}"
    fi
    jq --arg dk "$key" --arg sk "${source##*/}" --slurpfile s "$(fetched "${source%/*}")" \
      '. + {($dk): $s[0].data[$sk]}' "$out" >"${out}.new"
    mv "${out}.new" "$out"
  done < <(shared_targets)
}

# Asks for the PROMPT keys of Secret $1 that it does not have yet and adds
# them to overrides file $2. The value goes through a pipe into jq.
prompt_overrides() {
  local secret="$1" out="$2" entry key value
  for entry in ${PROMPT[@]+"${PROMPT[@]}"}; do
    [[ "${entry%/*}" == "$secret" ]] || continue
    key="${entry##*/}"
    jq -e --arg k "$key" '.data[$k] != null' "$(fetched "$secret")" >/dev/null && continue
    if [[ -t 0 ]]; then
      read -rsp "Value for ${entry} (empty: leave it out): " value
      echo >&2
    else
      IFS= read -r value || true
    fi
    if [[ -z "$value" ]]; then
      warn "${entry} is left out"
      continue
    fi
    printf '%s' "$value" | base64 | tr -d '\n' \
      | jq -R --arg k "$key" --slurpfile o "$out" '$o[0] + {($k): .}' >"${out}.new"
    mv "${out}.new" "$out"
  done
}

migrate() {
  local secret="$1" ns="${1%/*}" name="${1#*/}" src overrides drop file
  src="$(fetched "$secret")"
  overrides="${TMP}/overrides.json"
  shared_overrides "$secret" "$overrides"
  prompt_overrides "$secret" "$overrides"

  drop="$(printf '%s\n' ${DROP[@]+"${DROP[@]}"} | awk -F/ -v s="$secret" '$1 "/" $2 == s { print $3 }' \
    | jq -R . | jq -sc .)"

  # Only name, namespace, type and data are kept; keep as in seal.sh.
  jq -n --arg ns "$ns" --arg name "$name" --argjson drop "$drop" \
    --slurpfile src "$src" --slurpfile ov "$overrides" '{
      apiVersion: "v1",
      kind: "Secret",
      metadata: {name: $name, namespace: $ns, annotations: {"helm.sh/resource-policy": "keep"}},
      type: ($src[0].type // "Opaque"),
      data: ((($src[0].data // {}) + $ov[0]) | delpaths($drop | map([.])))
    }' >"${TMP}/secret.json"

  if [[ "$(jq '.data | length' "${TMP}/secret.json")" -eq 0 ]]; then
    warn "${secret}: no keys, nothing written"
    return 0
  fi

  file="${PROD}/${ns}/${name}.yaml"
  kubeseal --cert "$CERT" --format yaml <"${TMP}/secret.json" >"${TMP}/sealed.yaml"
  mkdir -p "${PROD}/${ns}"
  mv "${TMP}/sealed.yaml" "$file"
  echo "sealed ${secret} -> ${file#"${SCRIPT_DIR}/"}"
  print_hashes "${TMP}/secret.json"
  rm -f "${TMP}/secret.json"
  MIGRATED+=("$secret")
}

# --- main ---------------------------------------------------------------------

MODE=migrate
SELECTED=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --cert) [[ $# -ge 2 ]] || die "--cert needs a path"; CERT="$2"; shift 2 ;;
    --drop)
      [[ $# -ge 2 && "$2" =~ ^[^/]+/[^/]+/[-._a-zA-Z0-9]+$ ]] || die "--drop needs <namespace>/<secret>/<KEY>"
      DROP+=("$2"); shift 2 ;;
    --hashes) MODE=hashes; shift ;;
    --all) SELECTED=("${INVENTORY[@]}"); shift ;;
    -*) die "unknown option: $1 (see --help)" ;;
    *)
      check_secret_name "$1"
      in_inventory "$1" || die "$1 is not in the inventory (see INVENTORY in this script)"
      SELECTED+=("$1"); shift ;;
  esac
done
[[ ${#SELECTED[@]} -gt 0 ]] || { usage >&2; exit 1; }

command -v jq >/dev/null 2>&1 || die "jq is required"

if [[ "$MODE" == hashes ]]; then
  for secret in "${SELECTED[@]}"; do
    if exists "$secret"; then
      echo "$secret"
      print_hashes "$(fetched "$secret")"
    else
      echo "$secret (does not exist)"
    fi
  done
  exit 0
fi

command -v kubeseal >/dev/null 2>&1 || die "kubeseal is required (brew install kubeseal)"
[[ -f "$CERT" ]] || die "certificate not found: $CERT"

MIGRATED=()
for secret in "${SELECTED[@]}"; do
  migrate "$secret"
done

echo
echo "Takeover: run on the production cluster before merging the PR."
for secret in ${MIGRATED[@]+"${MIGRATED[@]}"}; do
  if exists "$secret"; then
    echo "  kubectl annotate secret ${secret#*/} -n ${secret%/*} sealedsecrets.bitnami.com/managed=true"
  else
    echo "  # ${secret} does not exist yet: the controller creates it"
  fi
done
