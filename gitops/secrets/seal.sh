#!/usr/bin/env bash
set -euo pipefail

# Seals production Runtime Secrets offline into prod/<namespace>/<secret>.yaml,
# a thin wrapper around kubeseal (see README.md). Values are read from a hidden
# prompt or stdin and only ever passed to kubeseal through a pipe: they never
# appear in argv, in the output or in a file.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROD="${SCRIPT_DIR}/prod"
LOCAL="${SCRIPT_DIR}/local"
SHARED_VALUES="${SCRIPT_DIR}/shared-values.yaml"
CERT="${SCRIPT_DIR}/sealed-secrets-cert.pem"

usage() {
  cat <<'EOF'
Usage:
  ./gitops/secrets/seal.sh [--cert <path>] set <namespace>/<secret> <KEY>
  ./gitops/secrets/seal.sh [--cert <path>] shared <NAME>
  ./gitops/secrets/seal.sh delete <namespace>/<secret> <KEY>
  ./gitops/secrets/seal.sh check

  set      Seals one key into prod/<namespace>/<secret>.yaml. Creates the file
           if it is missing, otherwise changes only this key. Keys that belong
           to a Shared Value are refused; use `shared` for them.
  shared   Seals one Shared Value (shared-values.yaml) into all its targets.
  delete   Removes a key from prod/<namespace>/<secret>.yaml.
  check    Every Shared Value target exists under prod/ and local/, prod/ and
           local/ contain the same Secrets (except production-only), and no
           plaintext Secret is under prod/.

The value is read from a hidden prompt, or from stdin when stdin is not a
terminal (trailing newlines are removed). Empty values are refused.

  --cert <path>   Public certificate to seal with
                  (default: gitops/secrets/sealed-secrets-cert.pem).
EOF
}

die() {
  echo "error: $*" >&2
  exit 1
}

# --- reading the data files -------------------------------------------------
# shared-values.yaml and the manifests have a fixed format (kubeseal --format
# yaml output, the Dev Secrets as written), so awk is enough to read them.

# Prints "<NAME> <namespace>/<secret>/<KEY>", one line per Shared Value target.
shared_targets() {
  awk '
    /^[^ #]/ { section = $1; next }
    section == "shared:" && /^  [A-Za-z0-9_]+:[[:space:]]*$/ { name = $1; sub(/:$/, "", name); next }
    section == "shared:" && /^    - / { print name, $2 }
  ' "$SHARED_VALUES"
}

# Prints the production-only Secrets as <namespace>/<secret>.
production_only() {
  awk '
    /^[^ #]/ { section = $1; next }
    section == "production-only:" && /^  - / { print $2 }
  ' "$SHARED_VALUES"
}

# Prints the keys of a manifest: encryptedData of a SealedSecret, data and
# stringData of a plain Secret.
manifest_keys() {
  awk '
    /^(  encryptedData|data|stringData):[[:space:]]*$/ {
      match($0, /^ */); indent = RLENGTH + 2; inblock = 1; next
    }
    inblock && /^[[:space:]]*(#.*)?$/ { next }
    inblock {
      match($0, /^ */)
      if (RLENGTH < indent) { inblock = 0 }
      else if (RLENGTH == indent) { key = substr($0, indent + 1); sub(/:.*/, "", key); print key }
    }
  ' "$1"
}

has_key() {
  manifest_keys "$1" | grep -qxF "$2"
}

# --- arguments ----------------------------------------------------------------

# Splits <namespace>/<secret> into NS and SECRET and checks both names and KEY,
# so that nothing outside prod/ can be written.
parse_target() {
  local target="$1" key="$2"
  [[ "$target" =~ ^([a-z0-9]([-a-z0-9]*[a-z0-9])?)/([a-z0-9]([-.a-z0-9]*[a-z0-9])?)$ ]] \
    || die "expected <namespace>/<secret>, got: $target"
  NS="${BASH_REMATCH[1]}"
  SECRET="${BASH_REMATCH[3]}"
  [[ "$key" =~ ^[-._a-zA-Z0-9]+$ ]] || die "invalid key: $key"
  FILE="${PROD}/${NS}/${SECRET}.yaml"
}

# Reads the value into VALUE: hidden prompt on a terminal, otherwise stdin.
read_value() {
  local label="$1"
  if [[ -t 0 ]]; then
    read -rsp "Value for ${label}: " VALUE
    echo >&2
  else
    VALUE="$(cat)"
  fi
  [[ -n "$VALUE" ]] || die "empty value for ${label}"
}

# --- sealing ------------------------------------------------------------------

TMP=""
cleanup() {
  if [[ -n "$TMP" ]]; then rm -rf "$TMP"; fi
}
trap cleanup EXIT

# Seals VALUE as key $3 of Secret $1/$2 (strict scope: bound to namespace and
# name) into prod/<ns>/<secret>.yaml. The Secret is built with printf (a
# builtin) and piped into kubeseal, so the value is never in argv or a file.
seal_key() {
  local ns="$1" secret="$2" key="$3" file="${PROD}/$1/$2.yaml" b64
  b64="$(printf '%s' "$VALUE" | base64 | tr -d '\n')"
  if [[ -f "$file" ]]; then
    printf '{"apiVersion":"v1","kind":"Secret","metadata":{"name":"%s","namespace":"%s"},"data":{"%s":"%s"}}' \
      "$secret" "$ns" "$key" "$b64" \
      | kubeseal --cert "$CERT" --format yaml --merge-into "$file"
  else
    # helm.sh/resource-policy: keep goes to the template, i.e. onto the Secret
    # the controller creates: Helm checks the live object before it deletes a
    # resource, so upgrading an old release that created this Secret keeps it.
    [[ -n "$TMP" ]] || TMP="$(mktemp -d)"
    printf '{"apiVersion":"v1","kind":"Secret","metadata":{"name":"%s","namespace":"%s","annotations":{"helm.sh/resource-policy":"keep"}},"type":"Opaque","data":{"%s":"%s"}}' \
      "$secret" "$ns" "$key" "$b64" \
      | kubeseal --cert "$CERT" --format yaml > "${TMP}/sealed.yaml"
    mkdir -p "${PROD}/${ns}"
    mv "${TMP}/sealed.yaml" "$file"
  fi
  echo "sealed ${ns}/${secret}/${key} -> ${file#"${SCRIPT_DIR}/"}"
}

require_cert() {
  command -v kubeseal >/dev/null 2>&1 || die "kubeseal is required (brew install kubeseal)"
  [[ -f "$CERT" ]] || die "certificate not found: $CERT"
}

cmd_set() {
  [[ $# -eq 2 ]] || die "usage: seal.sh set <namespace>/<secret> <KEY>"
  parse_target "$1" "$2"
  local key="$2" shared
  shared="$(shared_targets | awk -v t="${NS}/${SECRET}/${key}" '$2 == t { print $1 }')"
  [[ -z "$shared" ]] || die "${NS}/${SECRET}/${key} belongs to the Shared Value ${shared}; use: seal.sh shared ${shared}"
  require_cert
  read_value "${NS}/${SECRET}/${key}"
  seal_key "$NS" "$SECRET" "$key"
}

cmd_shared() {
  [[ $# -eq 1 ]] || die "usage: seal.sh shared <NAME>"
  local name="$1" targets target
  targets="$(shared_targets | awk -v n="$name" '$1 == n { print $2 }')"
  [[ -n "$targets" ]] || die "unknown Shared Value: $name (see shared-values.yaml)"
  require_cert
  read_value "Shared Value ${name}"
  for target in $targets; do
    parse_target "${target%/*}" "${target##*/}"
    seal_key "$NS" "$SECRET" "${target##*/}"
  done
}

cmd_delete() {
  [[ $# -eq 2 ]] || die "usage: seal.sh delete <namespace>/<secret> <KEY>"
  parse_target "$1" "$2"
  local key="$2"
  [[ -f "$FILE" ]] || die "not found: ${FILE#"${SCRIPT_DIR}/"}"
  has_key "$FILE" "$key" || die "${NS}/${SECRET} has no key ${key}"
  [[ -n "$TMP" ]] || TMP="$(mktemp -d)"
  awk -v key="$key" '
    /^  encryptedData:[[:space:]]*$/ { inblock = 1; print; next }
    inblock && !/^    / { inblock = 0 }
    inblock && index($0, "    " key ":") == 1 { next }
    { print }
  ' "$FILE" > "${TMP}/deleted.yaml"
  mv "${TMP}/deleted.yaml" "$FILE"
  echo "deleted ${NS}/${SECRET}/${key} from ${FILE#"${SCRIPT_DIR}/"}"
}

cmd_check() {
  [[ $# -eq 0 ]] || die "usage: seal.sh check"
  local errors=0 name target dir file rel prod_only

  report() {
    echo "error: $*" >&2
    errors=$((errors + 1))
  }

  # Every Shared Value target exists and contains the key.
  while read -r name target; do
    for dir in "$PROD" "$LOCAL"; do
      file="${dir}/${target%/*}.yaml"
      rel="${file#"${SCRIPT_DIR}/"}"
      if [[ ! -f "$file" ]]; then
        report "Shared Value ${name}: ${rel} is missing"
      elif ! has_key "$file" "${target##*/}"; then
        report "Shared Value ${name}: ${rel} has no key ${target##*/}"
      fi
    done
  done < <(shared_targets)

  # prod/ and local/ contain the same Secrets, except the production-only ones.
  prod_only="$(production_only)"
  while read -r rel; do
    [[ -f "${LOCAL}/${rel}" ]] || grep -qxF "${rel%.yaml}" <<<"$prod_only" \
      || report "prod/${rel} has no Dev Secret local/${rel}"
  done < <(cd "$PROD" && find . -name '*.yaml' | sed 's|^\./||' | sort)
  while read -r rel; do
    [[ -f "${PROD}/${rel}" ]] || report "local/${rel} has no SealedSecret prod/${rel}"
  done < <(cd "$LOCAL" && find . -name '*.yaml' | sed 's|^\./||' | sort)

  # No plaintext Secret under prod/.
  while read -r file; do
    grep -qx 'kind: SealedSecret' "$file" || report "${file#"${SCRIPT_DIR}/"} is not a SealedSecret"
    ! grep -qx 'kind: Secret' "$file" || report "${file#"${SCRIPT_DIR}/"} contains a plaintext Secret"
  done < <(find "$PROD" -name '*.yaml' | sort)

  if [[ $errors -gt 0 ]]; then
    echo "check failed: ${errors} error(s)" >&2
    return 1
  fi
  echo "check ok"
}

# --- main ---------------------------------------------------------------------

args=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    -h|--help) usage; exit 0 ;;
    --cert) [[ $# -ge 2 ]] || die "--cert needs a path"; CERT="$2"; shift 2 ;;
    *) args+=("$1"); shift ;;
  esac
done
[[ ${#args[@]} -gt 0 ]] || { usage >&2; exit 1; }

command="${args[0]}"
args=("${args[@]:1}")
case "$command" in
  set) cmd_set ${args[@]+"${args[@]}"} ;;
  shared) cmd_shared ${args[@]+"${args[@]}"} ;;
  delete) cmd_delete ${args[@]+"${args[@]}"} ;;
  check) cmd_check ${args[@]+"${args[@]}"} ;;
  *) die "unknown command: $command (see --help)" ;;
esac
