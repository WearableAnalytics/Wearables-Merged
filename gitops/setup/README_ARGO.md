# Production setup with Argo CD

Production runs on Argo CD. Argo CD deploys almost every chart straight from `main`, and the secrets come from SealedSecrets in git. A few components are still installed by hand (with Helm or `kubectl`), because they have to exist before Argo CD, or because they have not been moved to Argo CD yet.

This README explains how the setup fits together, which parts are still manual, and how to set up a new cluster with [`setup-argo.sh`](setup-argo.sh).

- The old setup without Argo CD (`setup-script.sh`, `.env`) is described in [README.md](README.md). It is outdated, because it still creates secrets with `scripts/bootstrap-runtime-secrets.sh`.
- For a local cluster, see [gitops/local/README.md](../local/README.md) (`setup-local.sh --argocd`).

## Contents

1. [How it works](#1-how-it-works)
2. [What Argo CD deploys, and what is manual](#2-what-argo-cd-deploys-and-what-is-manual)
3. [Secrets](#3-secrets)
4. [Set up a new cluster](#4-set-up-a-new-cluster)
5. [Day-to-day changes](#5-day-to-day-changes)
6. [Notes and open points](#6-notes-and-open-points)

## 1. How it works

```
 git (main)                         cluster
 ──────────                         ───────
 gitops/setup/argocd/root-app.yaml ─► Application wearables-root   (applied once by hand)
                                         │ renders gitops/setup/argocd/apps
                                         ▼
 gitops/setup/argocd/apps/values.yaml ─► one Application per entry ──► Helm chart under gitops/apps/…
 gitops/secrets/prod/…  (SealedSecret) ─► Application secrets ──► Sealed Secrets controller ──► Secret
```

- **App of apps.** `root-app.yaml` creates the application `wearables-root`. It renders the small chart `gitops/setup/argocd/apps`, which creates one Argo CD application per entry in its `values.yaml`.
- **Sync.** Every application syncs automatically from `main`, with self-heal. Most also prune. Stateful ones have `prune: false` (Postgres, InfluxDB, Kafka, Traefik, Sealed Secrets, secrets).
- **The root application does not manage itself.** After a change to `root-app.yaml`, apply it again with `kubectl apply -f gitops/setup/argocd/root-app.yaml`.
- **Image versions.** The Argo CD Image Updater deploys the newest `X.Y.Z` image of each service. For details, see [argocd/README.md](argocd/README.md).

## 2. What Argo CD deploys, and what is manual

### Deployed by Argo CD

| Application | Chart | Namespace |
|---|---|---|
| `sealed-secrets` | `gitops/apps/platform/sealed-secrets` | `kube-system` |
| `secrets` | `gitops/secrets` | (one per secret) |
| `argocd-image-updater` | `gitops/apps/platform/argocd-image-updater` | `argocd` |
| `traefik` | `gitops/network/ingresscontroller` | `ingress` |
| `prod-postgres` | `gitops/apps/platform/prod-postgres` | `prod-postgres` |
| `influxdb` | `gitops/apps/monitoring/influxdb` | `influx` |
| `kafka` | `gitops/apps/platform/kafka` (incl. the topics) | `kafka` |
| `mapper-validator` | `gitops/apps/services/mapper-validator` | `kafka` |
| `db-lord` | `gitops/apps/services/db-lord` | `db-lord` |
| `extraction-service` | `gitops/apps/services/extraction-service` | `extraction-service` |
| `cloud-connector` | `gitops/apps/services/cloud-connector` | `cloud-connector` |
| `importservice` | `gitops/apps/services/importservice` | `importservice` |
| `wearables-bff` | `gitops/apps/services/wearables-bff` | `wearables-bff` |
| `web-frontend` | `gitops/apps/web-frontend` (release `web`) | `web` |
| `llm-worker` | `gitops/apps/analytics/llm-worker` | `llm` |
| `grafana` | `gitops/apps/monitoring/grafana` | `grafana` |
| `grafana-proxy` | `gitops/apps/monitoring/grafana-proxy` | `monitoring` |

The list is `gitops/setup/argocd/apps/values.yaml`.

### Installed by hand (`setup-argo.sh` does this on a new cluster)

| Component | How | Why not Argo CD |
|---|---|---|
| Argo CD itself | `kubectl apply`, v3.6.1 | it is the deployer |
| cert-manager | `kubectl apply`, v1.13.0 | its CRDs must exist before the charts that create Certificates |
| Traefik CRDs | `kubectl apply -k` | needed by every IngressRoute and Middleware |
| ClusterIssuer `letsencrypt-prod` | rendered from `gitops/network/ingresscontroller` | it is turned off in the `traefik` application (`clusterIssuer.enabled: false`) |
| Strimzi Kafka operator | Helm release `strimzi-cluster-operator` in `kafka`, 0.49.1 | its CRDs must exist before `kafka` |
| Shared ingress resources | Helm release `ingress` in `ingress` (`gitops/network/ingress`): IngressClass `traefik`, `redirect-to-https`, `long-timeout`, certificate `wearables-cert` | not moved yet |
| Sealing Key | restored from a backup | it must never be in git |
| Telegraf | Helm release `telegraf` in `telegraf` | its Influx token is still a Helm value; it moves to Argo CD together with a SealedSecret |
| db-stats-exporter | Helm release `db-stats-exporter` in `db-lord` | not moved yet |
| Prometheus | Helm release `prometheus` in `prometheus` | not moved yet |

### Provided by the cluster (not part of this repo)

- the storage class `cinder-csi` (OpenStack Cinder CSI)
- the network plugin (Cilium) and the OpenStack load balancer for the Traefik service
- the DNS entry for `wearables.charite.de`

The ML pipeline (`ml-pipeline-*`) is deployed by the `ml-*` applications (production only, see `gitops/apps/ml-pipeline/README.md`). `bayes-platform` belongs to another team and has its own setup.

## 3. Secrets

Secrets are never created by hand and are never in `.env`:

- Every runtime secret is a **SealedSecret** in `gitops/secrets/prod/<namespace>/<secret>.yaml`. It is encrypted with the public certificate `gitops/secrets/sealed-secrets-cert.pem`, so it is safe in the public repo.
- The application `secrets` deploys the SealedSecrets. The **Sealed Secrets controller** in `kube-system` decrypts them into normal Secrets with the **Sealing Key**, the only private key, which exists only in the cluster and in a backup.
- The charts only reference these Secrets; no chart creates one.

| You want to … | Go to |
|---|---|
| add a new secret, or a key | [secrets README, section 5](../secrets/README.md#5-add-a-new-secret-or-key) |
| set a new value | [secrets README, section 4](../secrets/README.md#4-change-or-rotate-a-value) |
| replace the Sealing Key (e.g. it leaked) | [secrets README, section 6](../secrets/README.md#6-rotate-everything-after-a-sealing-key-leak) |
| back up or restore the Sealing Key | [secrets README, section 9](../secrets/README.md#9-sealing-key-backup-and-restore) |

**Keep a current backup of the Sealing Key.** Without it, a new cluster cannot decrypt anything in `gitops/secrets/prod/`, and every value has to be set again.

## 4. Set up a new cluster

### What you need

- `kubectl` with a context for the new cluster, `helm`, `jq` and `openssl`
- the **backup of the Sealing Key** (secrets README, section 9). If there is none, see [Without a backup](#without-a-backup).
- a contact email for Let's Encrypt (`ACME_EMAIL`)
- a password for the InfluxDB admin user (`INFLUX_ADMIN_PASSWORD`, at least 8 characters). It is only needed if InfluxDB starts on an empty volume.

The script runs against the **current kubectl context** and asks before it changes anything. It can be run again: every step is skipped or repeated without harm.

### Run it

```bash
ACME_EMAIL=<email> ./gitops/setup/setup-argo.sh --sealing-key <backup path outside the repo>/sealing-key.yaml
```

If a variable is not set, the script asks for it. Secret values are never printed and are never passed as command arguments.

### What the script does

1. **Checks** the tools, the context, and that the storage class `cinder-csi` exists.
2. **Before Argo CD:**
   - installs cert-manager, the Traefik CRDs and the ClusterIssuer `letsencrypt-prod`
   - installs the Strimzi operator and the shared ingress resources (`gitops/network/ingress` with `host: wearables.charite.de`, `httpOnly: false`)
   - creates the namespaces of all SealedSecrets
3. **Restores the Sealing Key** into `kube-system` before the controller starts, so that the controller loads it instead of creating a new one. It first checks that the backup belongs to `gitops/secrets/sealed-secrets-cert.pem`, and removes the fields that belonged to the old cluster (`resourceVersion`, `uid`, …).
4. **Installs Argo CD** and applies `root-app.yaml`. It waits until the Sealed Secrets controller runs and checks that its key matches the certificate in git. Then it waits until every application is `Synced` and `Healthy`. The applications sync in parallel and retry (up to 5 times), so some fail at first, e.g. the db_lord migration before Postgres is up.
5. **After the applications:**
   - **InfluxDB:** if it is not set up yet (empty volume), the script runs `influx setup` with org, bucket and token from the sealed `db-lord-secrets`, so db_lord can use the same token right away.
   - **Telegraf:** installed with that org, bucket and token.
   - **db-stats-exporter and Prometheus:** installed.

### After the script

1. **DNS.** Point `wearables.charite.de` to the external IP of the Traefik service (`kubectl get service traefik -n ingress`). cert-manager then gets the certificates through HTTP-01. Until then, HTTPS fails.
2. **Check:**

   ```bash
   kubectl get applications -n argocd        # all Synced / Healthy
   kubectl get sealedsecrets -A              # all Synced=True
   kubectl get certificates -A               # all Ready=True (after DNS)
   ```

3. **Argo CD UI:**

   ```bash
   kubectl port-forward -n argocd svc/argocd-server 8080:443   # https://localhost:8080, user admin
   kubectl get secret argocd-initial-admin-secret -n argocd -o jsonpath='{.data.password}' | base64 -d; echo
   ```

4. **Data.** The script does not restore any data: Postgres, InfluxDB, Kafka and Grafana start empty, unless their volumes were restored first.

### Without a backup

If the Sealing Key is lost, no value in git can be decrypted. In that case:

1. Run `./gitops/setup/setup-argo.sh --new-key`. The controller creates a new key. The script writes its certificate to `gitops/secrets/sealed-secrets-cert.pem` and stops.
2. Back up the new key right away (secrets README, section 9).
3. Set **every** value again with `./gitops/secrets/seal.sh set …` and `./gitops/secrets/seal.sh shared …` (secrets README, sections 4 and 5). The old values cannot be read any more. Passwords of an existing database have to match the database.
4. Commit the certificate and the files, open a PR and merge to `main`.
5. Run `./gitops/setup/setup-argo.sh --sealing-key <new backup>`. It restores the same key again, which changes nothing, and continues with the applications.

## 5. Day-to-day changes

| Change | How |
|---|---|
| A chart or its values | PR to `main`. Argo CD syncs within about 3 minutes (or *Refresh* in the UI). |
| A new service version | Build a release tag (`X.Y.Z`); the Image Updater deploys it. |
| A secret | [gitops/secrets/README.md](../secrets/README.md) |
| A new application | Add it to `gitops/setup/argocd/apps/values.yaml`, then PR. |
| A manual component | `helm upgrade` with the same arguments as in `setup-argo.sh` (release name, namespace, values). For Telegraf, run the script again; it is the only way that does not put the token on the command line. |

Do not change Argo CD resources by hand: self-heal reverts them. To change something by hand for a while, turn off automated sync for that application in the Argo CD UI first.

## 6. Notes and open points

- **Versions.** The script pins the versions that production ran on 2026-12-03. The Traefik CRDs are the same as in `gitops/local/setup-local.sh` (traefik-helm-chart v28.0.0). Production runs Traefik v3.8; whether these CRDs are enough for it has not been checked.
- **Not tested on a real cluster.** The script has been checked for syntax, and the rendered templates and the key restore were tested offline. A full run needs an empty cluster.
- **The Telegraf token** is still a Helm value. In production it may differ from `INFLUX_TOKEN` in `db-lord-secrets`; on a new cluster the script uses the one from `db-lord-secrets`.
- **`web/wearables-cert`** exists in production, but no chart creates it (the `web-frontend` chart has no Certificate template). On a new cluster, `web/web-https` therefore has no own certificate. HTTPS presumably still works, because Traefik picks a matching certificate from another namespace (as it does today for `wearables-bff` and `monitoring`).
