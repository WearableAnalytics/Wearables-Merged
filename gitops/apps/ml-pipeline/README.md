# Data Analytics Layer (aka. ML Pipeline) 

## Deployment

### Prerequisites

#### Tools
- Kubernetes cluster with `kubectl` configured
- Helm 3
- Docker (for building images)

#### Input and output destinations
The following should be deployed first from the main platrofm:
- Kafka cluster reachable from within the cluster
- InfluxDB reachable from within the cluster

### 1. Spark jobs image

CI builds the image `ghcr.io/wearableanalytics/wearables-streaming-ml-pipeline` from `spark_jobs/Dockerfile` (`.github/workflows/publish-images.yml`, linux/amd64) on every change under `spark_jobs/`, and publishes it on `main` as `latest` and as the commit SHA. Pull requests only build it.

By hand, e.g. to test an image before the merge: `./build.sh` (needs `docker login ghcr.io` with a token that may write packages). The cluster nodes are amd64: on another machine (e.g. Apple Silicon) use `docker buildx build --platform linux/amd64 -f spark_jobs/Dockerfile -t ghcr.io/wearableanalytics/wearables-streaming-ml-pipeline:latest --push .` instead.

### 2. Runtime Secrets

The Secrets of this stack are SealedSecrets in [`gitops/secrets/prod`](../../secrets/README.md), deployed by the Argo CD application `secrets`. To add or change a value use `gitops/secrets/seal.sh`.

### 3. Deploy with Argo CD

Production runs the stack as Argo CD applications (production only, `gitops/setup/argocd/apps/values.yaml`), synced automatically from `main`:

| Application | Path | Namespace |
|---|---|---|
| `ml-argo-workflows` | `argo/` (Kustomize) | `ml-pipeline-argo` |
| `ml-postgres-setup` | `SCRIPTS/postgres_setup/` (Kustomize) | `prod-postgres` |
| `ml-seaweedfs` | `seaweedfs/` (Helm release `seaweedfs`) | `ml-pipeline-seaweedfs` |
| `ml-seaweedfs-setup` | `SCRIPTS/seaweedfs_setup/` (Kustomize) | `ml-pipeline-seaweedfs` |
| `ml-lakefs` | `lakefs/` (Helm release `lakefs`) | `ml-pipeline-lakefs` |
| `ml-lakefs-setup` | `SCRIPTS/lakefs_setup/` (Kustomize, with the commit cron) | `ml-pipeline-lakefs` |
| `ml-spark-operator` | `spark-operator/` (Helm release `spark-operator`) | `ml-pipeline-spark-operator` |
| `ml-spark-jobs` | `spark_jobs/` (Kustomize) | `ml-pipeline-spark-jobs` |

The setup Workflows (Postgres users and databases, SeaweedFS buckets, lakeFS admin, repository and branch) are Argo CD Sync hooks: they run again on every sync of their application and are idempotent. The applications sync in parallel and retry until their dependencies are up. On the first deployment, or after a new image:

- An `ml-*-setup` application ended `Failed` (its dependency was not up within the retries): sync it again, in the Argo CD UI or with `kubectl -n argocd patch application <name> --type merge -p '{"operation":{"initiatedBy":{"username":"admin"},"sync":{}}}'`.
- The SparkApplications ended `FAILED` (lakeFS was not ready yet), or a new image was pushed (`latest`, pulled on every start): `kubectl delete sparkapplication --all -n ml-pipeline-spark-jobs`. Argo CD creates them again.

MLflow, Feast, KServe, the notebook and the silver-to-prediction job were removed: nothing used them yet. They can be restored from the git history.

`deploy.sh` and `teardown.sh` are outdated and kept only for reference. Locally the stack is installed by [`gitops/local/setup-ml-local.sh`](../../local/README.md) (step 17).

### Teardown

Remove the `ml-*` entries from `gitops/setup/argocd/apps/values.yaml`. Production does not delete the resources of a removed application (`deleteResources: false`), so then, in this order:

1. Run the Postgres teardown Workflow while Argo Workflows still runs; it drops the lakefs and seaweedfs users and databases: `kubectl create -f SCRIPTS/teardown/teardown-postgres_setup-workflow.yaml`, and wait until it has `Succeeded` (`kubectl get workflows -n prod-postgres`).
2. Delete the namespaces `ml-pipeline-*`.

## Further Reading
- [`project_architecture.md`](project_architecture.md) — Folder structure, Kubernetes namespaces, secret management, and detailed architecture overview
