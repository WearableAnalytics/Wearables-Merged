#!/usr/bin/env bash
set -euo pipefail

# The local model for the llm-worker on minikube (gitops/local/README.md):
# one Ollama on the host (its GPU / Apple Metal), outside minikube, serving one model for both tiers (llm-light / llm-heavy).
#   1. starts `ollama serve` if nothing answers on :11434 (OLLAMA_KEEP_ALIVE=-1, OLLAMA_CONTEXT_LENGTH=16384)
#   2. pulls the model and loads it
#   3. checks that a pod reaches it at host.minikube.internal:11434, and prints the IP the chart's EndpointSlices
#      need (llm.light.address / llm.heavy.address in gitops/apps/analytics/llm-worker/values-local.yaml)
#   4. if the chart is installed: checks the path the worker uses, http://llm-<tier>.llm.svc.cluster.local:11434

MODEL="${MODEL:-qwen2.5:3b}"
PORT=11434
CONTEXT="minikube"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VALUES_LOCAL="${REPO_ROOT}/gitops/apps/analytics/llm-worker/values-local.yaml"
START=true

usage() {
  cat <<USAGE
Usage:
  ./gitops/local/local-llm.sh [--no-start] [--model <tag>]

  --no-start      only check; do not start ollama serve
  --model <tag>   model to pull and test (default: ${MODEL}; must match llm.*.model in values-local.yaml)
USAGE
}

die() {
  echo "error: $*" >&2
  exit 1
}

k() { kubectl --context "$CONTEXT" "$@"; }

# curl from a throwaway pod in the cluster: run it, wait until it has finished, read its log, delete it.
# (kubectl run -i loses the output when the pod is done before kubectl attaches.)
pod_curl() {
  local name="llm-check-$$-${RANDOM}" phase=""
  k run "$name" --restart=Never --image=curlimages/curl:8.11.1 \
    --command -- curl -sS --max-time 10 "$1" >/dev/null
  for _ in $(seq 1 60); do
    phase="$(k get pod "$name" -o jsonpath='{.status.phase}' 2>/dev/null)"
    [[ "$phase" == Succeeded || "$phase" == Failed ]] && break
    sleep 1
  done
  k logs "$name" 2>&1
  k delete pod "$name" --wait=false >/dev/null 2>&1
  [[ "$phase" == Succeeded ]]
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --no-start) START=false; shift ;;
    --model)
      [[ $# -ge 2 ]] || die "--model needs a tag"
      MODEL="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done

command -v ollama >/dev/null 2>&1 || die "ollama is not installed (brew install ollama)"

echo "==> Ollama on this host"
if curl -sf "http://127.0.0.1:${PORT}/api/version" >/dev/null; then
  echo "running: $(curl -s "http://127.0.0.1:${PORT}/api/version")"
elif $START; then
  log="${TMPDIR:-/tmp}/ollama-serve.log"
  echo "starting ollama serve (log: ${log})"
  OLLAMA_KEEP_ALIVE=-1 OLLAMA_CONTEXT_LENGTH=16384 nohup ollama serve >"$log" 2>&1 &
  for _ in $(seq 1 30); do
    curl -sf "http://127.0.0.1:${PORT}/api/version" >/dev/null && break
    sleep 1
  done
  curl -sf "http://127.0.0.1:${PORT}/api/version" >/dev/null || die "ollama serve did not come up, see ${log}"
else
  die "nothing answers on 127.0.0.1:${PORT} (run without --no-start, or: OLLAMA_KEEP_ALIVE=-1 ollama serve)"
fi

echo
echo "==> Model ${MODEL}"
ollama pull "$MODEL"
# load it now (keep_alive -1 keeps it loaded), so the first task does not wait for it
curl -sf "http://127.0.0.1:${PORT}/api/generate" -d "{\"model\": \"${MODEL}\", \"keep_alive\": -1}" >/dev/null \
  || echo "warning: could not preload ${MODEL}"

echo
echo "==> From minikube"
minikube status >/dev/null 2>&1 || die "minikube is not running"
ip="$(minikube ssh -- getent hosts host.minikube.internal 2>/dev/null | awk '{print $1}' | tr -d '\r' | head -n 1)"
[[ -n "$ip" ]] || die "host.minikube.internal does not resolve inside minikube"
echo "host.minikube.internal = ${ip}"

out="$(pod_curl "http://${ip}:${PORT}/api/version" || true)"
if [[ "$out" == *version* ]]; then
  echo "a pod reaches Ollama: ${out}"
else
  cat >&2 <<HINT
error: a pod cannot reach Ollama at ${ip}:${PORT} (${out})
Ollama listens on 127.0.0.1 by default. Restart it on all interfaces:
  pkill ollama; OLLAMA_HOST=0.0.0.0:${PORT} OLLAMA_KEEP_ALIVE=-1 OLLAMA_CONTEXT_LENGTH=16384 ollama serve
That makes it reachable from your local network too (Ollama has no auth): use a trusted network or the macOS firewall.
HINT
  exit 1
fi

configured="$(sed -n 's/^  light: {address: \([0-9.]*\),.*/\1/p' "$VALUES_LOCAL")"
if [[ "$configured" != "$ip" ]]; then
  echo "note: values-local.yaml points the EndpointSlices at ${configured:-?}; this minikube needs ${ip}. Install with"
  echo "  --set llm.light.address=${ip} --set llm.heavy.address=${ip}"
fi

if k get service llm-light -n llm >/dev/null 2>&1; then
  echo
  echo "==> Through the Services the worker uses"
  for tier in light heavy; do
    out="$(pod_curl "http://llm-${tier}.llm.svc.cluster.local:${PORT}/v1/models" || true)"
    if [[ "$out" == *"$MODEL"* ]]; then
      echo "llm-${tier}: ok (${MODEL} listed)"
    else
      echo "llm-${tier}: FAILED: ${out}" >&2
    fi
  done
fi
