# Project Structure

## Folder structure

```
.
├── build.sh                  # Build the Spark jobs image
├── deploy.sh                 # Outdated (production: Argo CD applications ml-*, see README.md)
├── teardown.sh               # Outdated
├── docs/
│   ├── data-flow.md          # Detailed pipeline architecture and env var reference
│   ├── components-map.md     # Component-to-namespace mapping and DNS endpoints
│   └── deployment.md         # Deployment quick start
├── spark_jobs/               # 2× Spark Structured Streaming jobs (SparkApplication CRDs)
│   ├── jobs/raw_to_bronze.py
│   ├── jobs/bronze_to_silver.py
│   └── Dockerfile            # Base: apache/spark:4.1.1-python3
├── seaweedfs/                # SeaweedFS Helm chart (S3-compatible object storage)
├── lakefs/                   # LakeFS Helm chart (data versioning on SeaweedFS)
├── argo/                     # Argo Workflows operator (Kustomize)
├── spark-operator/           # Spark Operator Helm chart (wrapper) + RBAC of the job namespace
├── SCRIPTS/
│   ├── postgres_setup/       # PostgreSQL provisioning via Argo Workflow
│   ├── seaweedfs_setup/      # SeaweedFS bucket + S3 secret provisioning
│   ├── lakefs_setup/         # LakeFS repo + branch creation
│   └── lakefs_workflows/     # LakeFS commit/merge cron jobs
└── tests/                    # Offline checks of the manifests, scripts and secrets
```

## Kubernetes Namespaces

| Namespace | Component |
|-----------|-----------|
| `ml-pipeline-spark-jobs` | Raw-to-Bronze, Bronze-to-Silver streaming jobs |
| `ml-pipeline-seaweedfs` | SeaweedFS S3 gateway (`:8333`) |
| `ml-pipeline-lakefs` | LakeFS data versioning (`:80`) |
| `ml-pipeline-argo` | Argo Workflows operator + setup workflows |
| `ml-pipeline-spark-operator` | Spark Operator |
| `prod-postgres` | Shared PostgreSQL metadata store (`:5432`) |


## Secret Management

All secrets are Runtime Secrets of the platform: SealedSecrets in `gitops/secrets/prod/<namespace>/<name>.yaml`, deployed by the Argo CD application `secrets` (locally, plain Dev Secrets in `gitops/secrets/local`). Values are sealed with `gitops/secrets/seal.sh`. The Kubernetes Secrets are:

| Kubernetes Secret | Namespace |
|-------------------|-----------|
| `spark-pipeline-secrets` | `ml-pipeline-spark-jobs` |
| `lakefs-secrets` | `ml-pipeline-lakefs` |
| `seaweedfs-s3-secret` | `ml-pipeline-seaweedfs` |
| `postgres-setup-secrets` | `prod-postgres` |

## Internal DNS Endpoints

| Endpoint | Port | Used by |
|----------|------|---------|
| `seaweedfs-s3.ml-pipeline-seaweedfs.svc.cluster.local` | 8333 | LakeFS, Spark jobs (bronze) |
| `lakefs.ml-pipeline-lakefs.svc.cluster.local` | 80 | Setup workflows, LakeFS cron jobs |
| `prod-postgres.prod-postgres.svc.cluster.local` | 5432 | SeaweedFS metadata, LakeFS metadata |