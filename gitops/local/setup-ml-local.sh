#!/usr/bin/env bash
set -euo pipefail

# Installs the ML pipeline on the local minikube cluster (gitops/local/README.md, "ML pipeline"):
#   Argo Workflows -> Postgres setup -> SeaweedFS + buckets -> lakeFS + repo / branches + commit cron
#   -> Spark operator -> Spark image -> raw->bronze, bronze->silver (streaming).
# It uses the same charts, manifests and workflows as gitops/apps/ml-pipeline/deploy.sh and changes none of them: the
# local differences are --set flags here, the overlay gitops/local/ml-spark-jobs and the Dev Secrets in
# gitops/secrets/local.
#
# Run after ./gitops/local/setup-local.sh (Postgres, Kafka and the Dev Secrets must exist). Safe to run again.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
ML="${REPO_ROOT}/gitops/apps/ml-pipeline"

CONTEXT="minikube"
TIMEOUT="10m"
SPARK_IMAGE="ghcr.io/wearableanalytics/wearables-streaming-ml-pipeline:latest"   # the name the SparkApplications use

STEPS=(argo postgres seaweedfs seaweedfs-setup lakefs lakefs-setup spark-operator image spark-jobs)
FROM=""
SKIP_IMAGE=false

usage() {
  cat <<EOF
Usage:
  ./gitops/local/setup-ml-local.sh [--from <step>] [--skip-image]

Steps, in order: ${STEPS[*]}

Options:
  --from <step>   start at this step (the earlier ones are already done)
  --skip-image    do not rebuild the Spark job image (${SPARK_IMAGE}) in minikube
  -h, --help      show this help

Needs minikube with about 10 GiB (minikube start --memory=10g); see gitops/local/README.md.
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

# run_workflow <namespace> <file>: (re)creates a Workflow and waits until it has Succeeded. The Workflow has a fixed
# name (an Argo CD hook, which kustomize needs), so the one of an earlier run is deleted first.
run_workflow() {
  local namespace="$1" file="$2" name
  k delete -n "$namespace" -f "$file" --ignore-not-found --wait >/dev/null
  name="$(k create -n "$namespace" -f "$file" -o name)"
  wait_workflow "$namespace" "$name"
}

wait_workflow() {
  local namespace="$1" name="$2"
  echo "waiting for ${name} (${namespace})"
  if ! k wait -n "$namespace" "$name" --for=jsonpath='{.status.phase}'=Succeeded --timeout="$TIMEOUT" >/dev/null; then
    k get -n "$namespace" "$name" -o jsonpath='{.status.phase}: {.status.message}{"\n"}' || true
    die "${name} did not succeed (argo logs: kubectl logs -n ${namespace} -l workflows.argoproj.io/workflow=${name##*/})"
  fi
}

require_secret() {
  k get secret "$2" -n "$1" >/dev/null 2>&1 \
    || die "secret $1/$2 is missing: run ./gitops/local/setup-local.sh first (it applies gitops/secrets/local)"
}

# --- steps -----------------------------------------------------------------------------------------------------------

do_argo() {
  step "Argo Workflows (runs the lakeFS / Postgres / SeaweedFS setup and the lakeFS commit cron)"
  k apply -k "${ML}/argo/" >/dev/null
  k rollout status -n ml-pipeline-argo deployment/workflow-controller --timeout="$TIMEOUT"
  k rollout status -n ml-pipeline-argo deployment/argo-server --timeout="$TIMEOUT"
}

do_postgres() {
  step "Postgres users and databases for lakeFS and SeaweedFS"
  require_secret prod-postgres postgres-setup-secrets
  k apply -f "${ML}/SCRIPTS/postgres_setup/configmap.yaml" >/dev/null
  k apply -f "${ML}/SCRIPTS/postgres_setup/workflow-template.yaml" >/dev/null
  run_workflow prod-postgres "${ML}/SCRIPTS/postgres_setup/workflow.yaml"
}

do_seaweedfs() {
  # Two volume servers (the buckets replicate 001) on the single minikube node: the upstream chart's
  # anti-affinity (one volume pod per node) and its nodeSelector kubernetes.io/arch=amd64 (Apple Silicon is arm64;
  # the image is multi-arch) are cleared here, production keeps them.
  step "SeaweedFS (2 volume servers: the buckets replicate 001)"
  require_secret ml-pipeline-seaweedfs seaweedfs-s3-secret
  h repo add seaweedfs https://seaweedfs.github.io/seaweedfs/helm >/dev/null 2>&1 || true
  (cd "${ML}/seaweedfs" && helm dependency build . >/dev/null)
  h upgrade --install seaweedfs "${ML}/seaweedfs" \
    --namespace ml-pipeline-seaweedfs \
    -f "${ML}/seaweedfs/values.yaml" \
    --set seaweedfs.volume.data.storageClass=standard \
    --set seaweedfs.volume.data.size=5Gi \
    --set-string seaweedfs.volume.affinity= \
    --set-string seaweedfs.master.nodeSelector= \
    --set-string seaweedfs.volume.nodeSelector= \
    --set-string seaweedfs.filer.nodeSelector= \
    --set-string seaweedfs.s3.nodeSelector= \
    --wait --timeout "$TIMEOUT"
}

do_seaweedfs_setup() {
  step "SeaweedFS buckets"
  k apply -f "${ML}/SCRIPTS/seaweedfs_setup/workflow-template.yaml" -n ml-pipeline-seaweedfs >/dev/null
  k apply -k "${ML}/SCRIPTS/seaweedfs_setup/" >/dev/null
  wait_workflow ml-pipeline-seaweedfs workflow/seaweedfs-init-run
}

do_lakefs() {
  step "lakeFS"
  require_secret ml-pipeline-lakefs lakefs-secrets
  h repo add lakefs https://charts.lakefs.io >/dev/null 2>&1 || true
  (cd "${ML}/lakefs" && helm dependency build . >/dev/null)
  h upgrade --install lakefs "${ML}/lakefs" \
    --namespace ml-pipeline-lakefs \
    -f "${ML}/lakefs/values.yaml" \
    --wait --timeout "$TIMEOUT"
}

do_lakefs_setup() {
  step "lakeFS admin, repository lake-silver, branches, and the processed -> main commit cron"
  run_workflow ml-pipeline-lakefs "${ML}/SCRIPTS/lakefs_setup/workflow.yaml"
  run_workflow ml-pipeline-lakefs "${ML}/SCRIPTS/lakefs_setup/workflow-branch.yaml"
  k apply -f "${ML}/SCRIPTS/lakefs_workflows/silver_commit_and_merge_cron.yaml" >/dev/null
}

do_spark_operator() {
  # /tmp 4Gi instead of the chart's 1Gi: spark-submit runs in the controller and resolves spark.jars.packages
  # (AWS SDK bundle ~600 MB) into /tmp; with three jobs the controller was evicted at 1Gi.
  step "Spark operator"
  ensure_namespace ml-pipeline-spark-jobs
  h repo add spark-operator https://kubeflow.github.io/spark-operator >/dev/null 2>&1 || true
  (cd "${ML}/spark-operator" && helm dependency build . >/dev/null)
  # the wrapper chart installs the RBAC of ml-pipeline-spark-jobs together with the operator, as Argo CD does
  h upgrade --install spark-operator "${ML}/spark-operator" \
    --namespace ml-pipeline-spark-operator --create-namespace \
    -f "${ML}/spark-operator/values.yaml" \
    --set spark-operator.controller.volumes[0].name=tmp \
    --set spark-operator.controller.volumes[0].emptyDir.sizeLimit=4Gi \
    --wait --timeout "$TIMEOUT"
  k rollout status -n ml-pipeline-spark-operator deployment/spark-operator-controller --timeout="$TIMEOUT"
}

do_image() {
  if $SKIP_IMAGE; then
    echo "skipping the Spark image (--skip-image)"
    return
  fi
  step "Spark job image ${SPARK_IMAGE}, built into minikube from spark_jobs/Dockerfile"
  # Same Dockerfile and context as build.sh; pullPolicy IfNotPresent in the overlay keeps this build.
  minikube image build -t "$SPARK_IMAGE" -f spark_jobs/Dockerfile "$ML"
}

do_spark_jobs() {
  step "Spark jobs: raw -> bronze, bronze -> silver (streaming)"
  require_secret ml-pipeline-spark-jobs spark-pipeline-secrets
  k apply -k "${SCRIPT_DIR}/ml-spark-jobs" >/dev/null
  k get sparkapplications -n ml-pipeline-spark-jobs
}

# --- main ------------------------------------------------------------------------------------------------------------

while [[ $# -gt 0 ]]; do
  case "$1" in
    --from)
      [[ $# -ge 2 ]] || die "--from needs a step"
      FROM="$2"; shift 2 ;;
    --skip-image) SKIP_IMAGE=true; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
done

if [[ -n "$FROM" ]] && [[ " ${STEPS[*]} " != *" ${FROM} "* ]]; then
  die "unknown step: ${FROM} (steps: ${STEPS[*]})"
fi

for tool in minikube kubectl helm; do
  command -v "$tool" >/dev/null 2>&1 || die "$tool is required"
done
minikube status >/dev/null 2>&1 || die "minikube is not running (start it with: minikube start --driver=docker --cpus=4 --memory=10g --disk-size=40g)"
k get statefulset prod-postgres -n prod-postgres >/dev/null 2>&1 || die "prod-postgres is not installed: run ./gitops/local/setup-local.sh first"
k get kafka kafka -n kafka >/dev/null 2>&1 || die "Kafka is not installed: run ./gitops/local/setup-local.sh first"

started=false
[[ -z "$FROM" ]] && started=true
for s in "${STEPS[@]}"; do
  [[ "$s" == "$FROM" ]] && started=true
  $started || continue
  "do_${s//-/_}"
done

step "Done"
k get pods -n ml-pipeline-spark-jobs
