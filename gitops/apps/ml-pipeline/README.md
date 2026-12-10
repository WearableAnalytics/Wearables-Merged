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

Builds and pushes the Spark jobs image `wearables42/streaming-ml-pipeline:latest`.

### 2. Runtime Secrets

The Secrets of this stack are SealedSecrets in [`gitops/secrets/prod`](../../secrets/README.md), deployed by the Argo CD application `secrets`. They must be synced before step 3 (`deploy.sh` checks that they exist). To add or change a value use `gitops/secrets/seal.sh`.

### 3. Deploy main components

```bash
./deploy.sh
```

Deploys in order: Argo Workflows → PostgreSQL setup → SeaweedFS → LakeFS → Spark Operator → Spark Jobs (raw → bronze → silver).

MLflow, Feast, KServe, the notebook and the silver-to-prediction job were removed: nothing used them yet. They can be restored from the git history.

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
