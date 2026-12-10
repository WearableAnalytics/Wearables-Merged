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

### 1. Build Docker Images

```bash
./build.sh
```

Builds and pushes images to the `wearables42` registry:
- `wearables42/streaming-ml-pipeline:latest` (Spark jobs)
- `wearables42/mlflow-server:latest`
- `wearables42/feast-server:latest`
- `wearables42/spark-notebook:latest` (Jupyter)

### 2. Runtime Secrets

The Secrets of this stack are SealedSecrets in [`gitops/secrets/prod`](../../secrets/README.md), deployed by the Argo CD application `secrets`. They must be synced before step 3 (`deploy.sh` checks that they exist). To add or change a value use `gitops/secrets/seal.sh`.

### 3. Deploy main components

```bash
./deploy.sh
```

Deploys in order: Argo Workflows → SeaweedFS → LakeFS → PostgreSQL → MLflow → Feast → Spark Operator → Spark Jobs → KServe → Spark Notebook.

MLflow, Feast and KServe are not deployed yet: they have no Secrets in `gitops/secrets` and no Postgres database. Before deploying one, add its Secret (prod and local), list it in `REQUIRED_SECRETS` of `deploy.sh`, and add its user and database to `SCRIPTS/postgres_setup` (and the teardown). The silver-to-prediction job needs MLflow and Feast, so it is not listed in `spark_jobs/kustomization.yaml` either.

```bash
./deploy.sh --help          # Show options
./deploy.sh --dry-run       # Print what would be applied
./deploy.sh --from-step N   # Resume from a specific step
```

### Teardown

```bash
./teardown.sh
```

## Further Reading
- [`project_architecture.md`](project_architecture.md) — Folder structure, Kubernetes namespaces, secret management, and detailed architecture overview
