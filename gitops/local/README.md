# Local Minikube setup

Runs the platform's Helm charts on a single-node Minikube cluster on a developer machine. Each chart keeps its production defaults in `values.yaml`; a `values-local.yaml` next to it holds only the local differences (fewer replicas, smaller resources, Minikube storage).

Everything the production setup script installs runs locally, except the ML pipeline (optional, see below). Locally it needs about 2.5 CPUs and 5 GiB of the cluster's memory.

The ML pipeline (step 17) is a separate, optional layer with its own script. Read [How local development works](#how-local-development-works) once: it explains which layer you need for what, how the local setup differs from production and why, and what you have to do by hand locally.

## Quick start

```bash
minikube start --driver=docker --cpus=4 --memory=8g --disk-size=40g
./gitops/local/setup-local.sh     # builds the images, installs everything (~10 min the first time)
minikube tunnel                   # in a second terminal, keep it open
```

Then log in as `admin@example.com`: run `./gitops/local/login-link.sh` and open the printed link within 60 seconds (step 9).

`setup-local.sh` runs the steps below in order and can be run again at any time: Helm upgrades the releases, and the secrets are applied from `gitops/secrets/local` on every run (step 2a). Use `--skip-build` to keep the current images. Every `kubectl` and `helm` call in the script is pinned to the `minikube` context. The sections below explain each step and how to check it.

With `--argocd`, Argo CD deploys the applications from GitHub instead of Helm, as in production (step 16, 12 GB cluster recommended).

## How local development works

### Layers: install what you work on

| Layer | Script | Contains | You need it for |
|---|---|---|---|
| 1. Platform | `setup-local.sh` | cert-manager and internal CA, Kafka, mapper, InfluxDB, Postgres, ClickHouse + db_lord, Traefik, importservice, BFF, web, Grafana, extraction-service, Prometheus, cloud-connector, llm-worker (model on the host, step 15a) | any work on the app, ingestion or the platform services |
| 2. ML pipeline | `setup-ml-local.sh` (step 17) | Argo Workflows, SeaweedFS, lakeFS, Spark operator, streaming jobs raw → bronze → silver | real (generated) data in bronze and silver |

Layer 2 builds on layer 1 and needs a bigger cluster (step 17).

### Design principles

1. **Production artifacts, local values.** Locally the same charts, manifests, workflows and images run as in production. The local differences live in a few known places only: `values-local.yaml` next to a chart, the kustomize overlay `gitops/local/ml-spark-jobs`, `--set` flags in the setup scripts, and the Dev Secrets in `gitops/secrets/local`. A production file is never changed for a local need; if something cannot be expressed in those places, the production file needs a value, not a local copy.
2. **What you run is your working tree.** Images are built into minikube from your checkout (`build-local-images.sh`, `minikube image build`), with `pullPolicy: Never` or `IfNotPresent`, so nothing is pulled from a registry by accident and no push is needed to test a change.
3. **Optional layers, explicit steps.** Heavy parts are separate scripts. Each script can be run again and resumed (`--from <step>`), and every `kubectl` / `helm` call is pinned to the `minikube` context.
4. **Fake secrets, real shape.** Dev Secrets have the production names and keys with local-only values, committed in plain text. Production has the same Secrets as SealedSecrets in `gitops/secrets/prod`.

### Trade-offs

| Locally | Why | What you give up | Production |
|---|---|---|---|
| SeaweedFS: two volume servers on one node (anti-affinity and the amd64 node selector cleared) | One node; the image is multi-arch | Replication runs, but gives no real fault tolerance | spread over nodes |
| Spark jobs resolve `spark.jars.packages` at submit time, as in production (the operator's `/tmp` is 4Gi in its `values.yaml` for that) | The same Hadoop / AWS SDK versions as production (the image's own newer jars are not the ones production runs) | Each submission downloads the packages again; the first start of a job takes a few minutes | same packages |
| Smaller Spark pods: 768m drivers, one 512m executor | Fits a single node | Throughput says little about production | production sizes |

### What to remember locally

- **Identities are UUIDs.** The importservice rejects a non-UUID `--patient-id` / `--case-id` of the data generator with 401.
- **Silver reaches `main` every 30 minutes.** The streams write to the lakeFS branch `processed`; the Argo cron merges it into `main`. Read `processed` if you need the newest data.
- **A streaming job was deleted or restarted?** Its checkpoint keeps its position; `kubectl apply -k gitops/local/ml-spark-jobs` starts it again.

## Prerequisites

| Tool | Tested version |
|---|---|
| Docker Desktop (or another Docker engine) | 29.x, with at least 4 CPUs and 10 GB memory (more than 12 GB for Argo CD mode) |
| minikube | 1.38.1 |
| kubectl | 1.36 |
| Helm | 4.1 |

Tested on an Apple Silicon MacBook with 16 GB RAM.

## 1. Start the cluster

```bash
minikube start --driver=docker --cpus=4 --memory=8g --disk-size=40g
kubectl config current-context   # must print: minikube
```

Every following command runs against the current kubectl context. Check that it is `minikube` before running anything, so nothing is applied to another cluster by mistake.

## 2. Build the service images

```bash
./gitops/local/build-local-images.sh                 # all services
./gitops/local/build-local-images.sh wearables-bff   # only the named ones
```

The script builds each service straight into Minikube as `wearables-local/<service>:dev`. Minikube builds natively, so the images match the machine: arm64 on Apple Silicon, amd64 on x86. No registry or image archive is involved.

## 2a. Dev Secrets

As in production, the charts do not create their secrets; they reference secrets that exist before the install. All of them are in one chart, `gitops/secrets`: in production it deploys the encrypted SealedSecrets from `gitops/secrets/prod`, locally its `values-local.yaml` deploys the Dev Secrets from `gitops/secrets/local/<namespace>/<name>.yaml`. These are plain Secrets with local-only values, committed in plain text.

Install them before the services, because the db_lord migration (a `pre-install` hook) already needs `db-lord-secrets`. Helm does not create the namespaces of a chart's resources, so create them first:

```bash
for ns in $(ls gitops/secrets/local); do kubectl create namespace "$ns" --dry-run=client -o yaml | kubectl apply -f -; done

helm upgrade --install secrets gitops/secrets \
  -f gitops/secrets/values.yaml \
  -f gitops/secrets/values-local.yaml \
  --namespace default
```

Some values must match across secrets, as in production:

- **App JWT Secret:** `JWT_SECRET` of `wearables-bff-secrets`, `importservice-secrets` and `cloud-connector-secrets`, and `APP_JWT_SECRET` of `grafana-auth-secrets` (`local-dev-app-jwt-secret-not-for-production`). The BFF issues the session and case tokens, and the others check them. The BFF needs at least 32 characters.
- **Operator Tokens:** `CONTROL_WRITE_TOKEN`, `API_TOKEN_SERVICE_TOKEN` and `LEGACY_OPERATOR_TOKEN` of `db-lord-secrets` are also in `wearables-bff-secrets` (the last one as `DATABASE_OPERATOR_TOKEN`). `LEGACY_OPERATOR_TOKEN` is also in `extraction-service-secrets` (as `DB_LORD_OPERATOR_TOKEN`). The three tokens must be different from each other.
- **lakeFS key** (step 17): `lakefs_s3_access_key` of `lakefs-secrets` is `LAKEFS_ACCESS_KEY` of `spark-pipeline-secrets`, at most 20 characters. lakeFS accepts a longer key for its API, so the setup succeeds, but its S3 gateway rejects every request signed with it (`MissingFields`). lakeFS creates its admin with this key once: after changing it, reset the local lakeFS (see [Stopping and resetting](#stopping-and-resetting)).
- **Ingestion Signing Key:** `ingestion-signing` exists in `importservice` and `kafka` (mapper-validator) with the same base64-encoded 32-byte key.

To change a Dev Secret, edit its file and run the `helm upgrade` above (or `setup-local.sh`) again. In Argo CD mode (step 16), commit and push instead. Pods do not notice a changed secret, so restart the affected deployment afterwards, e.g. `kubectl rollout restart deployment/wearables-bff -n wearables-bff`.

## 3. Internal CA and Kafka

Kafka, Postgres and ClickHouse use certificates from a private CA, as in production. `setup-local.sh` installs cert-manager and the chart `gitops/apps/platform/internal-ca` first (function `install_internal_ca`); trust-manager then copies the CA certificate into every namespace as the ConfigMap `wearables-internal-ca`:

```bash
kubectl wait bundle/wearables-internal-ca --for=condition=Synced
kubectl get configmap wearables-internal-ca -n db-lord
```

Kafka is managed by the Strimzi operator. The chart uses Kafka 4.1.0 and the `kafka.strimzi.io/v1` API, which only Strimzi 0.49.0 to 1.0.0 support, so the operator version is pinned:

```bash
helm install strimzi-cluster-operator oci://quay.io/strimzi-helm/strimzi-kafka-operator \
  --version 1.0.0 --namespace kafka --create-namespace

helm upgrade --install kafka gitops/apps/platform/kafka \
  -f gitops/apps/platform/kafka/values.yaml \
  -f gitops/apps/platform/kafka/values-local.yaml \
  --namespace kafka
```

Locally Kafka runs one broker (production: three) with 250m CPU / 1 Gi memory requested, and every topic has one replica. Partition counts stay as in production, because the mapper expects 30 partitions on `wearables-raw`.

Check that the broker and the topics are ready (takes about a minute):

```bash
kubectl wait -n kafka kafka/kafka --for=condition=Ready --timeout=480s
kubectl get pods -n kafka
kubectl get kafkatopics,kafkausers -n kafka   # all READY True
```

Locally the chart does not create the `kafka-mosquitto-source` KafkaConnector (`sourceConnector.enabled: false`): there is no Kafka Connect cluster for it to run on, and Argo CD would report the kafka application as Degraded.

## 4. FHIR mapper

Needs Kafka from step 3 and the image from step 2 (`./gitops/local/build-local-images.sh mapper-validator`).

```bash
helm upgrade --install mapper-validator gitops/apps/services/mapper-validator \
  -f gitops/apps/services/mapper-validator/values.yaml \
  -f gitops/apps/services/mapper-validator/values-local.yaml \
  --namespace kafka
```

Locally the mapper runs one instance (production: three) with three stream threads and a 1 Gi memory limit. `PARTITIONS` stays at 30, matching `wearables-raw`. The Java heap is capped at 768 MiB through `JAVA_TOOL_OPTIONS`; without it the image keeps its default of `-Xmx3500m`, which would exceed the local memory limit.

Check that the mapper is connected:

```bash
kubectl rollout status deployment/mapper-validator -n kafka
kubectl logs -n kafka deployment/mapper-validator | grep 'Picked up'           # -Xmx768m
kubectl logs -n kafka deployment/mapper-validator | grep 'REBALANCING to RUNNING'
```

After rebuilding the image, restart the pod so it picks up the new image:

```bash
kubectl rollout restart deployment/mapper-validator -n kafka
```

## 5. InfluxDB and Telegraf

Telegraf reads the mapped readings from the `wearables-lp` topic and writes them to InfluxDB.

```bash
helm upgrade --install influxdb gitops/apps/monitoring/influxdb \
  -f gitops/apps/monitoring/influxdb/values.yaml \
  -f gitops/apps/monitoring/influxdb/values-local.yaml \
  --namespace influx --create-namespace

helm upgrade --install telegraf gitops/apps/monitoring/telegraf \
  -f gitops/apps/monitoring/telegraf/values.yaml \
  -f gitops/apps/monitoring/telegraf/values-local.yaml \
  --namespace telegraf --create-namespace
```

Locally InfluxDB sets itself up on its first start (`initSetup` in `values-local.yaml`), so there is no manual token step. The local credentials match the Docker Compose stack:

| Setting | Value |
|---|---|
| User / password | `admin` / `admin-password` |
| Org | `wearables-project` |
| Bucket | `measurements` |
| Token | `dev-influx-token` |

The setup only runs on an empty volume. After changing these values, delete the release and its volume (`helm uninstall influxdb -n influx && kubectl delete pvc influxdb-pvc -n influx`) and install again. Telegraf runs one replica (production: three) and uses the same org, bucket and token.

Check the pipeline from Kafka to InfluxDB with one test line:

```bash
echo "local_pipeline_check,device-id=local-test value=1 $(date +%s)000000000" | \
  kubectl exec -i -n kafka kafka-dual-role-0 -- \
  bin/kafka-console-producer.sh --bootstrap-server localhost:9092 --topic wearables-lp

kubectl exec -n influx deployment/influxdb-deployment -- influx query \
  --org wearables-project --token dev-influx-token \
  'from(bucket:"measurements") |> range(start:-10m) |> filter(fn:(r)=> r._measurement=="local_pipeline_check")'
```

The query returns the `value` field and a `t_ingested` field that Telegraf adds.

To open the InfluxDB UI: `kubectl port-forward -n influx svc/influxdb-service 8086:8086`, then http://localhost:8086.

## 6. Postgres, ClickHouse and db_lord

Needs the Dev Secrets (step 2a), the internal CA and Kafka (step 3) and the images from step 2 (`./gitops/local/build-local-images.sh db-lord importservice`).

These three depend on each other on an empty cluster: ClickHouse needs logins and a catalog in Postgres, the catalog needs the db_lord migration, and db_lord needs ClickHouse. So Postgres first starts without its provisioning hook, and db_lord first runs only its migration.

```bash
helm upgrade --install prod-postgres gitops/apps/platform/prod-postgres \
  -f gitops/apps/platform/prod-postgres/values.yaml \
  -f gitops/apps/platform/prod-postgres/values-local.yaml \
  --namespace prod-postgres --create-namespace --no-hooks
kubectl rollout status statefulset/prod-postgres -n prod-postgres
```

Locally Postgres gets a 2 Gi volume, smaller resources and local-only passwords (`postgres` for the admin, `dblord` for the db_lord user). Both passwords are in the Dev Secret `prod-postgres-secret` (`POSTGRES_PASSWORD`, `DBLORD_PASSWORD`), not in the values files: on an empty volume the chart's init script creates each user in `databases` with the password from the key named in `passwordKey`, and skips it if the key is missing. `DBLORD_PASSWORD` must match `POSTGRES_PASSWORD` in `db-lord-secrets`. Only the `dblord` database is created; production also creates `lakefs` for the ML pipeline.

db_lord reads the credentials of the local Postgres and its Operator Tokens from the Dev Secret `db-lord-secrets` (`CONTROL_BOOTSTRAP_ADMIN_EMAILS` is `admin@example.com`, the local admin login). Run its migration, then the Postgres hook, ClickHouse and db_lord itself:

```bash
helm upgrade --install db-lord gitops/apps/services/db-lord \
  -f gitops/apps/services/db-lord/values.yaml \
  -f gitops/apps/services/db-lord/values-local.yaml \
  --namespace db-lord --set replicaCount=0 --wait --timeout 5m

helm upgrade prod-postgres gitops/apps/platform/prod-postgres \
  -f gitops/apps/platform/prod-postgres/values.yaml \
  -f gitops/apps/platform/prod-postgres/values-local.yaml \
  --namespace prod-postgres --wait --timeout 5m

helm upgrade --install clickhouse-telemetry gitops/apps/platform/clickhouse-telemetry \
  -f gitops/apps/platform/clickhouse-telemetry/values-server.yaml \
  -f gitops/apps/platform/clickhouse-telemetry/values-local.yaml \
  --namespace clickhouse --wait --timeout 5m

helm upgrade --install db-lord gitops/apps/services/db-lord \
  -f gitops/apps/services/db-lord/values.yaml \
  -f gitops/apps/services/db-lord/values-local.yaml \
  --namespace db-lord --wait --timeout 5m
```

The telemetry adapter in the `clickhouse` namespace writes new readings to ClickHouse, and db_lord reads only from there. Telegraf still writes to InfluxDB, which the importservice and the embedded dashboards read (`telemetryBackend: influxdb`, as in production). The adapter starts at the end of `wearables-lp`: readings uploaded before its first start are only in InfluxDB.

To change a value, edit `gitops/secrets/local/db-lord/db-lord-secrets.yaml` and continue as described in step 2a, then restart db_lord (`kubectl rollout restart deployment/db-lord -n db-lord`).

Check that db_lord reaches Postgres and ClickHouse:

```bash
kubectl logs -n db-lord job/db-lord-migrate | tail -1   # last alembic migration
kubectl exec -n db-lord deployment/db-lord -- python -c \
  "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/readyz').read().decode())"
# {"status":"healthy","postgres":true,"clickhouse":true}
```

## 7. Traefik (ingress)

Traefik routes requests from the browser to the services. It needs its custom resource definitions first; they are pinned to the Traefik chart release `v28.0.0`, which matches the `traefik:v3.0` image in `gitops/network/ingresscontroller/values.yaml`:

```bash
kubectl apply --server-side -k "https://github.com/traefik/traefik-helm-chart/traefik/crds?ref=v28.0.0"

helm upgrade --install traefik gitops/network/ingresscontroller \
  -f gitops/network/ingresscontroller/values.yaml \
  --namespace ingress --create-namespace

helm upgrade --install traefik-ingress gitops/network/ingress \
  -f gitops/network/ingress/values.yaml \
  --namespace ingress
```

Both charts run with their production defaults; no `values-local.yaml` is needed. Locally the browser uses plain HTTP (`httpOnly: true`), so Traefik gets no TLS certificate.

Traefik's service is of type `LoadBalancer`. Make it reachable on the Mac with a tunnel, in a **second terminal** that stays open (it asks for your password once, to open ports 80 and 443):

```bash
minikube tunnel
```

Check that Traefik answers:

```bash
kubectl get svc traefik -n ingress   # EXTERNAL-IP: 127.0.0.1
curl -i http://localhost/            # 404 page not found: Traefik answers, no routes yet
```

Services are reached under `http://wearables.localhost`. Chrome, Firefox and curl resolve `*.localhost` to the local machine on their own, so no `/etc/hosts` entry is needed. If another browser does not, add `127.0.0.1 wearables.localhost` to `/etc/hosts`.

## 8. importservice

Needs Kafka (step 3), Traefik with a running `minikube tunnel` (step 7) and the image from step 2 (`./gitops/local/build-local-images.sh importservice`).

The importservice checks the app's tokens with the App JWT Secret (`importservice-secrets`, step 2a), which the BFF uses to issue them. It signs every ingested batch with the Ingestion Signing Key (`ingestion-signing`), which the mapper uses to check it.

```bash
helm upgrade --install importservice gitops/apps/services/importservice \
  -f gitops/apps/services/importservice/values.yaml \
  -f gitops/apps/services/importservice/values-local.yaml \
  --namespace importservice
```

Locally the route listens on `http://wearables.localhost/import/...` over plain HTTP.

```bash
curl http://wearables.localhost/import/health   # {"status":"ok",...}
```

### End-to-end check of the data pipeline

The synthetic data generator from the Docker Compose stack sends readings in the app's format and signs a matching token itself. It currently lives on the `chore/local-init` branch:

```bash
git show chore/local-init:deploy/local/data-generator/generate.py > /tmp/generate.py
python3 /tmp/generate.py --url http://wearables.localhost/import/ingest \
  --secret local-dev-app-jwt-secret-not-for-production \
  --patient-id local-patient-1 --backfill-hours 1
```

`--secret` is the App JWT Secret of the Dev Secrets (step 2a); the generator's default `dev-secret` is the value of the Docker Compose stack.

The readings then travel importservice → Kafka `wearables-raw` → mapper → Kafka `wearables-lp` → Telegraf → InfluxDB, and from `wearables-lp` through the telemetry adapter to ClickHouse. Count them per measurement in InfluxDB:

```bash
kubectl exec -n influx deployment/influxdb-deployment -- influx query \
  --org wearables-project --token dev-influx-token \
  'from(bucket:"measurements") |> range(start:-3h)
   |> filter(fn:(r)=> r["device-id"]=="local-patient-1" and r._field!="t_ingested")
   |> group(columns:["_measurement"]) |> count()'
```

One hour of data gives six measurements (heart-rate, steps, distance-walking-running, active and basal energy, respiratory-rate). Rejected records would land in the `dlq` topic:

```bash
kubectl exec -n kafka kafka-dual-role-0 -- \
  bin/kafka-get-offsets.sh --bootstrap-server localhost:9092 --topic dlq   # offsets 0
```

## 9. wearables-bff

Needs db_lord (step 6), Traefik with a running `minikube tunnel` (step 7) and the image from step 2 (`./gitops/local/build-local-images.sh wearables-bff`).

```bash
helm upgrade --install wearables-bff gitops/apps/services/wearables-bff \
  -f gitops/apps/services/wearables-bff/values.yaml \
  -f gitops/apps/services/wearables-bff/values-local.yaml \
  --namespace wearables-bff --create-namespace
```

Local differences:

- `NODE_ENV: development`: no mails are sent and no Brevo key is needed.
- `LISTEN_HOST: 0.0.0.0`: outside production the BFF listens on `127.0.0.1` by default, which Traefik cannot reach (the symptom is `502 Bad Gateway` on `/api`).
- `COOKIE_SECURE: "false"`: the session cookie is sent over plain HTTP.
- Admin: `admin@example.com` (`ADMIN_EMAILS`). The BFF creates the account when it starts, because db_lord allows it as a bootstrap admin (`CONTROL_BOOTSTRAP_ADMIN_EMAILS` in `db-lord-secrets`).
- URLs point to `http://wearables.localhost`; the API is served at `http://wearables.localhost/api`.
- The Dev Secret `wearables-bff-secrets` (step 2a) holds the App JWT Secret, the same value as `importservice-secrets`, so case tokens issued by the BFF are accepted by the importservice. It also holds the Operator Tokens for db_lord. `BREVO_API_KEY` is not used in development mode.

### Logging in

Without mail, `POST /api/login` answers `503 Email sign-in is temporarily unavailable`. The email-only development login (`ALLOW_DEV_AUTH_BYPASS`) only works on loopback addresses, not behind Traefik. Instead, `login-link.sh` creates a one-use login link, valid for 60 seconds, the same way `deploy/local/login_link.py` does for the Docker Compose stack: it asks db_lord for a login challenge directly, from inside the db_lord pod, which has the `CONTROL_WRITE_TOKEN`.

```bash
./gitops/local/login-link.sh                     # admin@example.com
./gitops/local/login-link.sh someone@example.com # any approved account
# http://wearables.localhost/api/verify-magiclink?token=...
```

Open the link in the browser; it redirects to the overview. Every link works once.

Check login and the connection to db_lord with curl:

```bash
curl -s -o /dev/null -c /tmp/bff-cookies "$(./gitops/local/login-link.sh)"
curl -b /tmp/bff-cookies http://wearables.localhost/api/me         # the admin user
curl -b /tmp/bff-cookies http://wearables.localhost/api/patients   # [] (read from db_lord)
```

## 10. Web frontend

Needs wearables-bff (step 9) and the image from step 2 (`./gitops/local/build-local-images.sh web`).

```bash
helm upgrade --install web gitops/apps/web-frontend \
  -f gitops/apps/web-frontend/values.yaml \
  -f gitops/apps/web-frontend/values-local.yaml \
  --namespace web --create-namespace
```

The frontend reads its endpoints from `/runtime-config.js` at runtime. Locally they are relative paths (`/api`, `/proxy`), as in the Docker Compose stack, so the frontend always talks to the host it was loaded from. Traefik sends `/api` to the BFF and everything else to the frontend.

Check it:

```bash
curl -s http://wearables.localhost/runtime-config.js   # API_BASE_URL: "/api", GRAFANA_PROXY_URL: "/proxy"
```

Right after an install Traefik may answer `503 no available server` for a few seconds, until it knows the new pod.

Then open http://wearables.localhost in Chrome or Firefox (with `minikube tunnel` running), log in with a link from `./gitops/local/login-link.sh` (step 9) and create a case. The dashboards on the case page stay empty until Grafana and grafana-proxy are installed.

## 11. Grafana

Needs InfluxDB (step 5).

The web app embeds the patient dashboards through grafana-proxy, which serves Grafana under `/proxy`. Locally Grafana is therefore configured as in the Docker Compose stack:

- it serves itself under `/proxy/` (`server.subPath`), so the paths the proxy forwards match;
- it gets an InfluxDB datasource with the fixed uid `dfa4opgnfgg00e` that the patient dashboards reference (`influxDatasource`);
- the patient dashboards from `observability/dashboards/` are loaded into the folder "Wearables" (`extraDashboardsConfigMap`).

All three are optional chart values and stay off in production. Helm cannot read files outside the chart, so the dashboards go into a ConfigMap first:

```bash
kubectl create namespace grafana
kubectl create configmap grafana-patient-dashboards -n grafana \
  --from-file=observability/dashboards/

helm upgrade --install grafana gitops/apps/monitoring/grafana \
  -f gitops/apps/monitoring/grafana/values.yaml \
  -f gitops/apps/monitoring/grafana/values-local.yaml \
  --namespace grafana
```

After changing a dashboard in `observability/dashboards/`, recreate the ConfigMap (`kubectl create configmap ... --dry-run=client -o yaml | kubectl apply -f -`); Grafana rereads the folder every 60 seconds.

Because Grafana serves under `/proxy/`, its own route `http://wearables.localhost/grafana` does not work locally. Open it with a port-forward instead (login `admin` / `admin`):

```bash
kubectl port-forward -n grafana svc/grafana 3000:3000
# open http://localhost:3000/proxy/  (with /proxy/)
```

Type the full address including `/proxy/`. Plain `http://localhost:3000/` redirects to Grafana's public address `http://wearables.localhost/proxy/`, which only works once grafana-proxy is installed; until then the web frontend answers there with its own "Page not found".

Check the datasource and the dashboards:

```bash
kubectl exec -n grafana deployment/grafana -- wget -qO- \
  "http://admin:admin@localhost:3000/proxy/api/datasources/uid/dfa4opgnfgg00e/health"
# {"message":"datasource is working. ... measurements found","status":"OK"}

kubectl exec -n grafana deployment/grafana -- wget -qO- \
  "http://admin:admin@localhost:3000/proxy/api/search?type=dash-db"
# Platform: Kafka, Wearables Platform Monitoring; Wearables: Dashboard Real, Six Min, ML
```

In the dashboard "Wearables Dashboard Real", enter the patient id used with the data generator (e.g. `local-patient-1`) in the variable "Device / User ID" to see its readings.

## 12. grafana-proxy (dashboards on the case page)

Needs Grafana (step 11), wearables-bff (step 9), the web frontend (step 10) and the image from step 2 (`./gitops/local/build-local-images.sh grafana-proxy`).

The case page loads `/proxy/embed?dashboardUid=...&deviceId=<case token>` in an iframe. The proxy checks that the browser has a web app login session, redirects to the dashboard in kiosk mode and then forwards every request under `/proxy` to Grafana.

The proxy reads two values from the Dev Secret `grafana-auth-secrets` (step 2a): `APP_JWT_SECRET` checks the BFF session and case tokens, so it is the App JWT Secret like in the BFF; `GRAFANA_JWT_PRIVATE_KEY` is a dev-only RSA key the proxy signs its Grafana requests with (Grafana does not check it at the moment, but the proxy only starts with a valid key).

```bash
helm upgrade --install grafana-proxy gitops/apps/monitoring/grafana-proxy \
  -f gitops/apps/monitoring/grafana-proxy/values.yaml \
  -f gitops/apps/monitoring/grafana-proxy/values-local.yaml \
  --namespace monitoring
```

Locally the proxy addresses Grafana under `/proxy` (`grafana.pathPrefix`, matching `server.subPath` from step 11) and also allows the AI Insights dashboard `adgf864`, which the case page requests.

`http://wearables.localhost/proxy/` answers `401` without a login session; that is expected.

### Check on the case page

Data only shows up for the patient of a case. Read the patient id of your case through the API and send test data for it:

```bash
curl -s -o /dev/null -c /tmp/bff-cookies "$(./gitops/local/login-link.sh)"
curl -b /tmp/bff-cookies http://wearables.localhost/api/patients   # note the patientId

python3 /tmp/generate.py --url http://wearables.localhost/import/ingest \
  --secret local-dev-app-jwt-secret-not-for-production \
  --patient-id <patientId> --backfill-hours 1
```

(`/tmp/generate.py` is the generator from step 8.) Reload the case page: the general data tab shows the readings of the last hour.

## 13. extraction-service

Needs db_lord (step 6), wearables-bff (step 9) and the image from step 2 (`./gitops/local/build-local-images.sh extraction-service`).

```bash
helm upgrade --install extraction-service gitops/apps/services/extraction-service \
  -f gitops/apps/services/extraction-service/values.yaml \
  -f gitops/apps/services/extraction-service/values-local.yaml \
  --namespace extraction-service --create-namespace
```

The extraction-service has no route of its own: the BFF forwards `http://wearables.localhost/api/extraction/...` to it and checks access (a personal API token as Bearer token, or a logged-in admin or researcher). Only the image differs locally.

Check it with the admin session from step 9:

```bash
curl -b /tmp/bff-cookies http://wearables.localhost/api/extraction/v1/measurements/types
# [{"measurement":"active-energy-burned",...},{"measurement":"heart-rate",...},...]
```

Right after an install the first request can fail with `502 Extraction API unavailable` while the service is still being registered; repeat it after a few seconds. The Swagger UI is at http://wearables.localhost/api/extraction/docs.

## 14. Prometheus and db-stats-exporter

The existing operations monitoring: Prometheus scrapes Kafka (Strimzi metrics reporter), the importservice request metrics and the db-stats-exporter, which counts patients, cases and devices in db_lord's Postgres. Needs Kafka (step 3), db_lord (step 6), the importservice (step 8) and Grafana (step 11).

```bash
# Installed into db-lord, so it can read the existing db-lord-secrets
helm upgrade --install db-stats-exporter gitops/apps/monitoring/db-stats-exporter \
  -f gitops/apps/monitoring/db-stats-exporter/values.yaml \
  -f gitops/apps/monitoring/db-stats-exporter/values-local.yaml \
  --namespace db-lord

helm upgrade --install prometheus gitops/apps/monitoring/prometheus \
  -f gitops/apps/monitoring/prometheus/values.yaml \
  -f gitops/apps/monitoring/prometheus/values-local.yaml \
  --namespace monitoring

# Grafana's provisioned Prometheus datasource points to the monitoring namespace
helm upgrade grafana gitops/apps/monitoring/grafana \
  -f gitops/apps/monitoring/grafana/values.yaml \
  -f gitops/apps/monitoring/grafana/values-local.yaml \
  --namespace grafana
```

Locally Prometheus keeps 7 days on a 2 Gi volume (production: 90 days, 5 Gi), and the database counts are refreshed every minute instead of every 15 minutes. `grafana/values-local.yaml` points the Prometheus datasource to `prometheus-service.monitoring`, where Prometheus is installed; the production value in the chart names the namespace `prometheus`.

Check that all targets are up (wait about a minute after the install):

```bash
kubectl exec -n monitoring deployment/prometheus-server -- \
  wget -qO- "http://localhost:9090/api/v1/targets?state=active" | grep -o '"health":"[a-z]*"'
# four times "health":"up": prometheus, kafka-metrics-reporter, importservice, db-stats

kubectl exec -n monitoring deployment/prometheus-server -- \
  wget -qO- "http://localhost:9090/api/v1/query?query=wearables_patients"
# value: number of patients in db_lord
```

The Prometheus UI is available with `kubectl port-forward -n monitoring svc/prometheus-service 9090:80` at http://localhost:9090. The platform dashboards ("Kafka Dashboard", "Wearables Platform Monitoring") are in Grafana's "Platform" folder (step 11).

## 15. cloud-connector

Fetches data from vendor clouds (currently Garmin) and publishes it to Kafka `wearables-raw`, like the importservice does for the app. Needs Kafka (step 3), Traefik with a running `minikube tunnel` (step 7) and the image from step 2 (`./gitops/local/build-local-images.sh cloud-connector`).

```bash
helm upgrade --install cloud-connector gitops/apps/services/cloud-connector \
  -f gitops/apps/services/cloud-connector/values.yaml \
  -f gitops/apps/services/cloud-connector/values-local.yaml \
  --namespace cloud-connector --create-namespace
```

Locally the route listens on `http://wearables.localhost/cloud/...` over plain HTTP, and the linked accounts are kept on a 1 Gi volume (`connections.json`).

```bash
curl http://wearables.localhost/cloud/health        # {"status":"ok","service":"wearables-cloud-connector",...}
curl http://wearables.localhost/cloud/providers     # {"available_providers":["garmin"]}
curl http://wearables.localhost/cloud/connections   # {"connections":[]}
```

Without Garmin credentials only these endpoints are useful locally. Linking an account needs `GARMIN_CLIENT_ID` and `GARMIN_CLIENT_SECRET` in the secret `cloud-connector-secrets` (the chart treats them as optional; the Dev Secret only holds the App JWT Secret, and real provider keys must never be committed there), and Garmin's OAuth callback and webhooks need a public HTTPS URL, which `wearables.localhost` is not.

The service only connects to Kafka when it publishes. To check that it can reach Kafka anyway:

```bash
kubectl exec -n cloud-connector deploy/cloud-connector -- python -c "
from confluent_kafka.admin import AdminClient
md = AdminClient({'bootstrap.servers':'kafka-kafka-bootstrap.kafka.svc.cluster.local:9092'}).list_topics(timeout=10)
print('wearables-raw' in md.topics)"   # True
```

## 15a. llm-worker (chat, scheduler, worker)

The clinician pages' backend ([chart](../apps/analytics/llm-worker/README.md)): the chat and scheduler APIs that the BFF proxies at `/api/clinical`, and the worker that runs their tasks with a model. Needs Postgres (step 6; the `llm_serving` database), the BFF (step 9) for the pages, and the image from step 2 (`./gitops/local/build-local-images.sh llm-worker`).

The model runs on the host, outside minikube: one Ollama serving one small model for both tiers.

```bash
brew install ollama                 # once
./gitops/local/local-llm.sh         # starts Ollama if needed, pulls qwen2.5:3b, checks that a pod reaches it
```

The chart points both tiers at `host.minikube.internal` (an ExternalName Service), which minikube's cluster DNS resolves to the host.

The `llm_serving` database is created by the Postgres init script, which only runs on an empty volume. On an existing volume `setup-local.sh` runs it again (it is idempotent); by hand:

```bash
kubectl exec -n prod-postgres prod-postgres-0 -- bash /docker-entrypoint-initdb.d/init.sh
helm upgrade --install llm-worker gitops/apps/analytics/llm-worker \
  -f gitops/apps/analytics/llm-worker/values.yaml \
  -f gitops/apps/analytics/llm-worker/values-local.yaml \
  --namespace llm --create-namespace
```

A migration Job runs before every install and upgrade. The serving tables start empty; load the mock patients (generated wearable data, not real people) and check the APIs:

```bash
kubectl exec -n llm deploy/llm-worker-chat -- python -m llm_worker load-mock --end-night yesterday
kubectl port-forward -n llm svc/chat 8000 &
curl -s localhost:8000/api/patients | head -c 300   # the mock patients
```

Then open http://wearables.localhost as `admin@example.com` (step 9): the navigation shows Ask and Handover once the BFF and web include the clinician pages. Ask a question about a patient; the answer appears when the worker has finished the task (`kubectl logs -n llm deploy/llm-worker -f`).

## 16. Argo CD mode (optional)

Production deploys the applications with Argo CD (`gitops/setup/argocd/`): the secrets (`gitops/secrets`), Postgres, InfluxDB, Kafka, ClickHouse, db_lord, extraction-service, cloud-connector, importservice, mapper-validator, fhir-dummy, wearables-bff, the web frontend, llm-worker, Grafana and grafana-proxy. To try the same locally:

```bash
minikube start --driver=docker --cpus=4 --memory=12g --disk-size=40g
./gitops/local/setup-local.sh --argocd --revision feat/my-branch   # default revision: main
```

12 GB is recommended for Argo CD mode. 8 GB works but is tight: in a test, repeated updates ran out of memory once and the cluster recovered by itself. An existing cluster keeps its size, so delete it first to change this (`minikube delete` also deletes its data).

The script then installs Argo CD (pinned to v3.5.7) and applies `gitops/local/argocd/root-app.yaml`. This root application deploys the same chart as production, `gitops/setup/argocd/apps`, with its `values-local.yaml`. The chart creates the same applications as in production, but they pass `values.yaml` plus `values-local.yaml` to the charts, and deleting one also deletes its resources. The release names are the same as in Helm mode and production (the web frontend's release is `web`).

Like the production setup script, the script itself only installs what the applications need beforehand, then waits until all applications are synced and healthy:

- cert-manager and the internal CA,
- the Strimzi operator and Traefik (with its CRDs),
- the namespaces of the Dev Secrets and the ConfigMap `grafana-patient-dashboards`.

The Dev Secrets themselves come from the application `secrets`, which renders `gitops/secrets` with its `values-local.yaml` (step 2a). In production the same application deploys the SealedSecrets; the Sealed Secrets controller that decrypts them is production only.

Afterwards it installs Telegraf, Prometheus and db-stats-exporter with Helm, which are not managed by Argo CD in production either.

The applications sync in parallel, so some fail or restart at first until Kafka and Postgres are up (e.g. the db_lord migration). Argo CD retries a failed sync up to five times (`retry` in `gitops/setup/argocd/apps/templates/applications.yaml`), so the first run takes a few minutes longer than in Helm mode.

Use Helm mode (without `--argocd`) for day-to-day development: a change is in the cluster with one `helm upgrade`. Argo CD mode is slower, but behaves like production (automatic sync, self-heal, prune).

### Where things come from

- **Manifests** (chart templates and values files) come from the branch on GitHub given with `--revision`. Argo CD does not see local or unpushed changes: commit and push, then wait for the sync (up to about 3 minutes).
- **Images** come from your machine: every `values-local.yaml` sets `wearables-local/<service>:dev` with pull policy `Never`, so the images built by `build-local-images.sh` from your working tree are used, never the ones built from main.

Check out the same branch locally that you pass as `--revision`, otherwise the manifests and the code in the images come from different branches. After rebuilding an image, Argo CD sees no change (tag and manifest stay the same), so restart the deployment as in Helm mode:

```bash
./gitops/local/build-local-images.sh importservice
kubectl rollout restart deployment/importservice -n importservice
```

### Check

```bash
kubectl get applications -n argocd   # all SYNCED and HEALTHY, including wearables-local-root
helm list -A                         # only cert-manager, the internal CA, strimzi, traefik, telegraf, prometheus and db-stats-exporter: Argo CD renders the other charts itself
```

Argo CD UI:

```bash
kubectl port-forward -n argocd svc/argocd-server 8443:443   # https://localhost:8443, user admin
kubectl get secret argocd-initial-admin-secret -n argocd -o jsonpath='{.data.password}' | base64 -d
```

### Working in Argo CD mode

There are no Helm releases for the applications, so `helm uninstall` reports `release not found`. Deleting things by hand has these effects:

| Deleted | Result |
|---|---|
| A resource, e.g. `kubectl delete deployment importservice -n importservice` | Argo CD creates it again within seconds (self-heal). |
| An application, e.g. `kubectl delete application importservice -n argocd` | Its finalizer deletes its resources too, but the root application creates the application again, which then redeploys everything. |
| The root application `wearables-local-root` | All applications and their resources are removed and stay removed. |
| A namespace | Argo CD recreates the namespace and its resources, and the application `secrets` recreates its Dev Secrets (self-heal). |

Manual changes to a deployment are reverted the same way. To remove an application for good, delete it from `gitops/setup/argocd/apps/values.yaml` and push (prune removes it; this also removes it in production once it is on main). To change things by hand for a while, turn off automated sync for that application in the Argo CD UI first.

### Switching modes

The script switches in both directions:

- `--argocd` uninstalls existing Helm releases of the applications, then Argo CD creates them again.
- A run without `--argocd` deletes the root application, waits until the applications and their resources are gone, and installs the charts with Helm.

Both cause a downtime of the whole platform, and the volumes are created anew: the data of Postgres, InfluxDB, Kafka and Grafana and the cloud-connector volume (`connections.json`) are lost. Argo CD itself stays installed in Helm mode, without applications.

## 17. ML pipeline (optional)

Brings real (generated) readings into the lakehouse: `wearables-lp` → Spark raw → bronze → silver (streaming, lakeFS branch `processed`) → the Argo cron merges `processed` into `main` every 30 minutes.

It installs what the production Argo CD applications `ml-*` deploy, with the same charts, manifests and workflows: Argo Workflows, the Postgres setup workflow, SeaweedFS, lakeFS, the Spark operator and the jobs raw-to-bronze and bronze-to-silver. The Secrets are the Dev Secrets in `gitops/secrets/local/ml-pipeline-*` and `prod-postgres/postgres-setup-secrets.yaml`, with the names and keys of the SealedSecrets in `gitops/secrets/prod`. The local differences to production are flags in the script and the overlay `gitops/local/ml-spark-jobs`, which only changes the image pull policy and the pod sizes of the production jobs (see [Trade-offs](#trade-offs)).

This layer needs a bigger cluster than the platform: start minikube with `--memory=10g` (the Docker engine needs a bit more than that). Stop the `deploy/local` compose Spark containers first, and scale Grafana or the web frontend to 0 if memory is short. Signs that the cluster is too small: drivers killed with OOM (`minikube ssh -- sudo dmesg | grep -i 'killed process'`), or `kubectl` timing out.

```bash
minikube start --driver=docker --cpus=4 --memory=10g --disk-size=40g
./gitops/local/setup-local.sh              # platform and Dev Secrets
./gitops/local/setup-ml-local.sh           # ~15 min the first time (Spark image build); --from <step> to resume
```

Installed this layer before the Spark operator became a wrapper chart (`gitops/apps/ml-pipeline/spark-operator/Chart.yaml`)? Its RBAC was applied with `kubectl`, and Helm refuses to take it over. Delete it once, then run the script again from that step:

```bash
kubectl --context minikube delete -f gitops/apps/ml-pipeline/spark-operator/templates/rbac.yaml
./gitops/local/setup-ml-local.sh --skip-image --from spark-operator
```

Send data with the generator. Patient and case ids must be UUIDs. Without `minikube tunnel`, port-forward Traefik and add the port to the URL:

```bash
kubectl port-forward -n ingress svc/traefik 18080:80     # only without minikube tunnel; then use wearables.localhost:18080
python3 deploy/local/data-generator/generate.py --url http://wearables.localhost/import/ingest \
  --secret local-dev-app-jwt-secret-not-for-production \
  --patient-id 11111111-1111-4111-8111-000000000001 --case-id 22222222-2222-4222-8222-000000000001 \
  --backfill-hours 700
```

Check each stage:

```bash
kubectl get sparkapplications -n ml-pipeline-spark-jobs        # raw-to-bronze-stream, bronze-to-silver-stream RUNNING
kubectl get cronworkflows,workflows -n ml-pipeline-lakefs      # commit-and-merge Succeeded
kubectl logs -n ml-pipeline-spark-jobs bronze-to-silver-stream-driver | tail
```

## Stopping and resetting

```bash
minikube stop     # pause the cluster, everything is kept
minikube delete   # remove the cluster and all its data
```

To reset only the local lakeFS (e.g. after changing its key in the Dev Secrets), delete its state and run the ML setup again from the Postgres step. This deletes all silver data in lakeFS; bronze stays.

```bash
kubectl apply -f gitops/secrets/local/ml-pipeline-lakefs/ -f gitops/secrets/local/ml-pipeline-spark-jobs/
kubectl delete sparkapplication raw-to-bronze-stream bronze-to-silver-stream -n ml-pipeline-spark-jobs
kubectl scale deploy/lakefs -n ml-pipeline-lakefs --replicas=0
echo "fs.rm -r /buckets/lake-silver/_lakefs" | kubectl exec -i -n ml-pipeline-seaweedfs seaweedfs-master-0 -- \
  weed shell -master=localhost:9333 -filer=seaweedfs-filer.ml-pipeline-seaweedfs:8888
kubectl exec -n prod-postgres prod-postgres-0 -- psql -U postgres -c "DROP DATABASE lakefs WITH (FORCE)"
kubectl scale deploy/lakefs -n ml-pipeline-lakefs --replicas=1
./gitops/local/setup-ml-local.sh --skip-image --from postgres
```

The bronze → silver job keeps its checkpoint in lakeFS as well, so after the reset it processes all of bronze again into the new silver.
