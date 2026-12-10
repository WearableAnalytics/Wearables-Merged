#!/bin/bash
# Tests check_secrets of deploy.sh with a fake kubectl (no cluster needed).
# Run: bash gitops/apps/ml-pipeline/tests/test_check_secrets.sh
set -u
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
fail=0

# Load only REQUIRED_SECRETS and check_secrets from deploy.sh.
{
  sed -n '/^REQUIRED_SECRETS=(/,/^)/p' "$DIR/deploy.sh"
  sed -n '/^check_secrets()/,/^}/p' "$DIR/deploy.sh"
} > "$WORK/fn.sh"

run() {  # $1 = space-separated "ns/name" the fake cluster has; $2 = DRY_RUN
  cat > "$WORK/kubectl" <<KUBECTL
#!/bin/bash
# kubectl get secret -n <ns> <name>
echo " $1 " | grep -q " \$4/\$5 " 
KUBECTL
  chmod +x "$WORK/kubectl"
  PATH="$WORK:$PATH" bash -c '
    log_step(){ :; }; log_error(){ echo "ERR: $*" >&2; }; die(){ echo "DIE: $*" >&2; exit 1; }
    should_run_step(){ return 0; }
    DRY_RUN='"$2"'
    source '"$WORK/fn.sh"'
    check_secrets' 2>&1
}

ALL="$(bash -c "source $WORK/fn.sh; echo \${REQUIRED_SECRETS[*]}")"

out=$(run "$ALL" false); rc=$?
[ $rc -eq 0 ] || { echo "FAIL: all present should pass: $out"; fail=1; }

out=$(run "${ALL#* }" false); rc=$?
{ [ $rc -ne 0 ] && echo "$out" | grep -q "prod-postgres/postgres-setup-secrets"; } || { echo "FAIL: missing secret not reported: $out"; fail=1; }

out=$(run "" true); rc=$?
[ $rc -eq 0 ] || { echo "FAIL: dry-run must not fail: $out"; fail=1; }

[ $fail -eq 0 ] && echo "ok"
exit $fail
