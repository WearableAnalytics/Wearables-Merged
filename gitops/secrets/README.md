# Runtime Secrets

Every Kubernetes Secret that a chart in `gitops/apps` references but never creates is declared here, once. In production the values are encrypted with [Sealed Secrets](https://github.com/bitnami-labs/sealed-secrets), so they can live in this public repo. Locally they are plain Dev Secrets with dev-only values.

## What do you want to do?

| You want to … | Go to |
|---|---|
| **add a new secret**, or a new key to an existing one | [5. Add a new secret or key](#5-add-a-new-secret-or-key) |
| **set a new value** for an existing key, or rotate it | [4. Change or rotate a value](#4-change-or-rotate-a-value) |
| **replace the Sealing Key** (the private key in the cluster), e.g. because it leaked | [6. Rotate everything after a Sealing Key leak](#6-rotate-everything-after-a-sealing-key-leak) |

Everything else is in the [contents](#contents) below.

**Production access.** Commands marked *(prod)* run against the production cluster. It is reached with ssh; the address is not written down in this public repo. In the commands, replace `<prod>` with that ssh target. The scripts take the same thing as `KUBECTL`:

```bash
export KUBECTL="ssh <prod> kubectl"   # replace <prod>; used by migrate-from-cluster.sh
```

You need `kubeseal` and `jq` on your machine. Sealing works offline with the public certificate in this directory; it never needs cluster access.

## Contents

1. [How it works](#1-how-it-works)
2. [Runtime Secrets](#2-runtime-secrets)
3. [Shared Values](#3-shared-values)
4. [Change or rotate a value](#4-change-or-rotate-a-value)
5. [Add a new secret or key](#5-add-a-new-secret-or-key)
6. [Rotate everything after a Sealing Key leak](#6-rotate-everything-after-a-sealing-key-leak)
7. [Read a current value](#7-read-a-current-value)
8. [Take over an existing Secret](#8-take-over-an-existing-secret)
9. [Sealing Key: backup and restore](#9-sealing-key-backup-and-restore)
10. [Local development](#10-local-development)
11. [Troubleshooting](#11-troubleshooting)
12. [Possible later improvement](#12-possible-later-improvement)

## 1. How it works

```
 git (this directory)
   prod/<namespace>/<name>.yaml   SealedSecret, encrypted with sealed-secrets-cert.pem
        │
        ▼
 Argo CD application "secrets"    renders this chart (prune: false)
        │
        ▼
 SealedSecret <namespace>/<name>
        │  the Sealed Secrets controller (kube-system) decrypts it
        │  with the Sealing Key, which never leaves the cluster
        ▼
 Secret <namespace>/<name>        ownerReference → SealedSecret
        │
        ▼
 Pod                              reads it via env, envFrom or a volume
                                  at start only (restart after a change)
```

| Directory | Used by | Content |
|---|---|---|
| `prod/<namespace>/<name>.yaml` | production (`values.yaml`) | SealedSecrets: `kubeseal` output, encrypted |
| `local/<namespace>/<name>.yaml` | local Minikube (`values-local.yaml`) | Dev Secrets: plain Secrets with dev-only values |

The file name is the Secret name, the directory its namespace. A SealedSecret is bound to that namespace and name (strict scope): copied to another path, it cannot be decrypted.

Other files here:

| File | Purpose |
|---|---|
| `sealed-secrets-cert.pem` | Public certificate of the production Sealing Key. Safe to publish; anyone can encrypt with it, nobody can decrypt. |
| `shared-values.yaml` | Shared Values and their targets (section 3), plus Secrets that exist only in production. |
| `seal.sh` | Wrapper around `kubeseal`: `set`, `shared`, `delete`, `check`. Run `./gitops/secrets/seal.sh --help`. |
| `migrate-from-cluster.sh` | Reads the live production Secrets over `KUBECTL` and seals them locally: used for the takeover (section 8) and for resealing everything (section 6). Never prints a value, only short hashes. |

**Why a public repo.** Only names, namespaces and key names are visible, and they are already public in the charts. The accepted risk: if the Sealing Key leaks, every SealedSecret in the **whole git history** can be decrypted. A new key does not help against that; every real value must be changed (section 6).

**Git is the source of truth.** No other store holds the values. Plaintext exists only briefly on the machine of the person sealing. To read a current value, read it from the cluster (section 7).

## 2. Runtime Secrets

| Namespace / Secret | Keys | Read by | Restart after a change | State |
|---|---|---|---|---|
| `prod-postgres/prod-postgres-secret` | `POSTGRES_PASSWORD`, `DBLORD_PASSWORD`, `LLM_SERVING_PASSWORD`, (`LAKEFS_PASSWORD`, not set) | prod-postgres, **only on an empty volume** | none; a new password also needs `ALTER USER` (section 4) | sealed |
| `db-lord/db-lord-secrets` | `POSTGRES_SERVER`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `INFLUX_URL`, `INFLUX_ORG`, `INFLUX_BUCKET`, `INFLUX_TOKEN`, `CONTROL_WRITE_TOKEN`, `API_TOKEN_SERVICE_TOKEN`, `LEGACY_OPERATOR_TOKEN`, `CONTROL_BOOTSTRAP_ADMIN_EMAILS` | db-lord (Deployment and migration hook), db-stats-exporter | `deployment/db-lord -n db-lord`, `deployment/db-stats-exporter -n db-lord` | sealed |
| `wearables-bff/wearables-bff-secrets` | `JWT_SECRET`, `BREVO_API_KEY`, `CONTROL_WRITE_TOKEN`, `API_TOKEN_SERVICE_TOKEN`, `DATABASE_OPERATOR_TOKEN`, `ADMIN_EMAILS`, (`FHIR_USERNAME`, `FHIR_PASSWORD`, not set) | wearables-bff | `deployment/wearables-bff -n wearables-bff` | sealed |
| `monitoring/grafana-auth-secrets` | `APP_JWT_SECRET`, `GRAFANA_JWT_PRIVATE_KEY` | grafana-proxy | `deployment/grafana-proxy -n monitoring` | sealed |
| `importservice/importservice-secrets` | `JWT_SECRET` | importservice | `deployment/importservice -n importservice` | sealed |
| `cloud-connector/cloud-connector-secrets` | `JWT_SECRET`, `GARMIN_CLIENT_ID/SECRET`, `POLAR_CLIENT_ID/SECRET`, `GOOGLE_HEALTH_CLIENT_ID/SECRET`, `OURA_CLIENT_ID/SECRET`, `WHOOP_CLIENT_ID/SECRET`, `WITHINGS_CLIENT_ID/SECRET` | cloud-connector | `deployment/cloud-connector -n cloud-connector` | sealed |
| `extraction-service/extraction-service-secrets` | `DB_LORD_OPERATOR_TOKEN` | extraction-service | `deployment/extraction-service -n extraction-service` | sealed |
| `llm/llm-worker-secrets` | `WORKER_DB_PASSWORD`, `WORKER_LLM_API_KEY` | llm-worker (chat, scheduler, worker, migration hook) | `deployment/llm-worker-chat`, `deployment/llm-worker-scheduler`, `deployment/llm-worker -n llm` | sealed |
| `importservice/ingestion-signing` | `INGEST_SIGNING_KEY` | importservice | `deployment/importservice -n importservice` | sealed |
| `kafka/ingestion-signing` | `INGEST_SIGNING_KEY` | mapper-validator | `deployment/mapper-validator -n kafka` | sealed |
| `importservice/importservice-ingestion` | `INGEST_DATABASE_URL`, `INGEST_ARCHIVE_KEY`, `INFLUXDB_TOKEN`, optional `INGEST_ARCHIVE_OLD_KEYS` | importservice (all `optional: true`) | `deployment/importservice -n importservice` | **not created yet** (reliable-ingestion rollout) |
| `importservice/importservice-migration` | `INGEST_DATABASE_URL` | importservice migration job | – | **not created yet** |

Restart with `kubectl rollout restart <deployment> -n <namespace>` *(prod)*, then `kubectl rollout status <deployment> -n <namespace>`.

Not managed here: the ML pipeline secrets (Infisical), the `wearables-tls` certificates (cert-manager), the Strimzi CAs, the Argo CD secrets and the Telegraf Influx token (still a Helm value).

Polar Cloud reads its three keys from the mounted `cloud-connector/cloud-connector-secrets` Secret. The optional `POLAR_WEBHOOK_SECRET` is issued at registration. Cloud sharing becomes available after Kubernetes projects all three project credentials. See the [Polar registration procedure](../../docs/services/cloud-connector/providers.md#polar-flow-setup-and-verification).

## 3. Shared Values

A Shared Value is one secret value that must be identical in several Runtime Secrets, e.g. the App JWT Secret: wearables-bff signs tokens with it, and importservice, cloud-connector and grafana-proxy check them. They are declared in [`shared-values.yaml`](shared-values.yaml) as `namespace/secret/KEY` targets:

| Shared Value | Targets |
|---|---|
| `APP_JWT_SECRET` | wearables-bff `JWT_SECRET`, importservice `JWT_SECRET`, cloud-connector `JWT_SECRET`, grafana-auth `APP_JWT_SECRET` |
| `CONTROL_WRITE_TOKEN` | db-lord, wearables-bff |
| `API_TOKEN_SERVICE_TOKEN` | db-lord, wearables-bff |
| `LEGACY_OPERATOR_TOKEN` | db-lord `LEGACY_OPERATOR_TOKEN`, wearables-bff `DATABASE_OPERATOR_TOKEN`, extraction-service `DB_LORD_OPERATOR_TOKEN` |
| `INGEST_SIGNING_KEY` | importservice and kafka `ingestion-signing` |
| `DBLORD_DB_PASSWORD` | prod-postgres `DBLORD_PASSWORD`, db-lord `POSTGRES_PASSWORD` |
| `LLM_SERVING_DB_PASSWORD` | prod-postgres `LLM_SERVING_PASSWORD`, llm-worker `WORKER_DB_PASSWORD` (URL-safe: the chart puts it into `WORKER_DSN`), ml-pipeline `spark-pipeline-secrets` `VITALS_DB_PASSWORD` (gold_to_vitals; passed apart from `VITALS_DSN`) |

Always change them with `seal.sh shared <NAME>`: it seals the value into every target at once. `seal.sh set` refuses a key that belongs to a Shared Value, because changing one target alone breaks the services that compare them. `seal.sh check` reports a target that is missing in `prod/` or `local/`.

## 4. Change or rotate a value

Changing a value always takes the same steps. **Rotating** a secret means replacing it with a new value, for example because it leaked or is old. For that, the table below says per key where the new value comes from, what else has to change outside the Secret, and what the change breaks.

### Steps

1. **Get the new value.** For a rotation, the table says where it comes from. Pipe random values straight into `seal.sh`, so that they never show up on screen:

   ```bash
   openssl rand -base64 48 | tr -d '\n' | ./gitops/secrets/seal.sh shared APP_JWT_SECRET
   ```

2. **Seal it**, unless you already did in step 1:

   ```bash
   ./gitops/secrets/seal.sh set db-lord/db-lord-secrets INFLUX_TOKEN    # one key
   ./gitops/secrets/seal.sh shared APP_JWT_SECRET                       # a Shared Value, all targets
   ./gitops/secrets/seal.sh check
   ```

   Only that key changes in the file. Check with `git diff`: one `encryptedData` line per target.

3. **Commit, open a PR, merge** to `main`. Argo CD syncs `secrets` within about 3 minutes (or right away with *Refresh* in the UI), and the controller updates the Secret in place. A running pod keeps its old value, so the merge alone changes nothing.
4. **Check** *(prod)*: `kubectl get sealedsecret <name> -n <namespace>` shows `Synced=True`.
5. **Change the outside system**, if the table says so (for example `ALTER USER`).
6. **Restart the consumers** (table in section 2). For a Shared Value, restart all of them together.
7. **Revoke the old value**, if the table says so (old token, old API key, old client secret).

### What to change per key

| Value | New value from | Also change | Restart | Effect |
|---|---|---|---|---|
| `APP_JWT_SECRET` (Shared) | `openssl rand -base64 48` | – | wearables-bff, importservice, cloud-connector, grafana-proxy, **together** | **Every session and every case token becomes invalid.** Users log in again; the apps cannot upload until they get a new case token. |
| `CONTROL_WRITE_TOKEN`, `API_TOKEN_SERVICE_TOKEN` (Shared) | `openssl rand -base64 48` | – | db-lord and wearables-bff together | calls between them fail until both are restarted |
| `LEGACY_OPERATOR_TOKEN` (Shared) | `openssl rand -base64 48` | – | db-lord, wearables-bff, extraction-service together | as above |
| `INGEST_SIGNING_KEY` (Shared) | `openssl rand -base64 48` | – | importservice and mapper-validator together | there is no list of old keys: batches signed with the old key and not yet validated are rejected. Rotate at a quiet time. |
| `DBLORD_DB_PASSWORD` (Shared) | `openssl rand -hex 24` | `ALTER USER dblord` in prod-postgres (below) | db-lord, db-stats-exporter | new database connections of db-lord fail between `ALTER USER` and the restart |
| `LLM_SERVING_DB_PASSWORD` (Shared) | `openssl rand -hex 24` | `ALTER USER llm` in prod-postgres (below) | the three llm-worker deployments (gold_to_vitals needs none: each nightly run is a new pod) | new database connections of the llm-worker fail between `ALTER USER` and the restart; a gold_to_vitals run in that window fails and the next night's run picks up the new value |
| `prod-postgres-secret` `POSTGRES_PASSWORD` | `openssl rand -hex 24` | `ALTER USER postgres` in prod-postgres (below) | none | the Secret is only read on an empty volume |
| `INFLUX_TOKEN` | a new token in InfluxDB (UI: *Load Data → API Tokens*, read/write on the bucket) | delete the old token in InfluxDB after the restart | db-lord, db-stats-exporter | – |
| `BREVO_API_KEY` | a new key in the Brevo dashboard | delete the old key in Brevo after the restart | wearables-bff | – |
| `GRAFANA_JWT_PRIVATE_KEY` | `openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048` | nothing today: JWT auth is commented out in the Grafana chart. If it is enabled, Grafana must trust the new public key. | grafana-proxy | – |
| `*_CLIENT_SECRET` (cloud-connector) | a new client secret in the provider's developer portal (Garmin, Polar, Google, Oura, Whoop, Withings) | revoke the old secret in the portal after the restart | cloud-connector | – |
| `*_CLIENT_ID`, `ADMIN_EMAILS`, `CONTROL_BOOTSTRAP_ADMIN_EMAILS` | not secret: change only when the app or the people change | – | the consumer | – |
| `POSTGRES_SERVER/PORT/DB/USER`, `INFLUX_URL/ORG/BUCKET` | configuration, not secret | – | – | – |

### Database passwords

Postgres keeps its own copy of the password, so a new one has to go into the Secret and into Postgres. Keep it in a shell variable and pass it on stdin only. Keep the shell open until the last step:

```bash
PW="$(openssl rand -hex 24)"
printf '%s' "$PW" | ./gitops/secrets/seal.sh shared DBLORD_DB_PASSWORD
# PR, merge, check Synced=True, then:
printf "ALTER USER dblord WITH PASSWORD '%s';\n" "$PW" \
  | ssh <prod> kubectl exec -i -n prod-postgres prod-postgres-0 -- psql -U postgres -v ON_ERROR_STOP=1
unset PW
```

Then restart db-lord and db-stats-exporter right away. For the admin password use `seal.sh set prod-postgres/prod-postgres-secret POSTGRES_PASSWORD` and `ALTER USER postgres`. `lakefs_user` belongs to the ML team; its password is not in this Secret today.

### Without the wrapper

The same with raw `kubeseal` (it does not check Shared Values):

```bash
read -rs VALUE    # type the value, then Enter
printf '%s' "$VALUE" \
  | kubectl create secret generic db-lord-secrets -n db-lord --dry-run=client \
      --from-file=INFLUX_TOKEN=/dev/stdin -o json \
  | kubeseal --cert gitops/secrets/sealed-secrets-cert.pem --format yaml \
      --merge-into gitops/secrets/prod/db-lord/db-lord-secrets.yaml
unset VALUE
```

To remove a key: `./gitops/secrets/seal.sh delete <namespace>/<secret> <KEY>`.

## 5. Add a new secret or key

Do all of the following in one PR:

1. **The production value.** `./gitops/secrets/seal.sh set <namespace>/<secret> <KEY>` once per key. It creates `prod/<namespace>/<secret>.yaml` if it does not exist yet (with `helm.sh/resource-policy: keep` on the Secret).
2. **The Dev Secret.** Add the key with a dev-only value to `local/<namespace>/<secret>.yaml`, or create the file (copy an existing one). Values there are public; never put a real value there. If the Secret exists only in production, list it under `production-only` in `shared-values.yaml` instead.
3. **A Shared Value, if the same value is needed elsewhere.** Add the targets to `shared-values.yaml`, then seal them with `./gitops/secrets/seal.sh shared <NAME>` instead of step 1.
4. **The chart.** Reference the Secret in the service's chart (`secretKeyRef`, `envFrom` or a volume). The chart must never create it.
5. **The scripts.** Add a new Secret to `INVENTORY` in `migrate-from-cluster.sh`, so that section 6 reseals it too.
6. **This README.** Add it to the table in section 2.
7. **Check.** `./gitops/secrets/seal.sh check` reports nothing, and `helm template gitops/secrets` and `helm template gitops/secrets -f gitops/secrets/values-local.yaml` render the new file.

If the Secret already exists in production (created by hand or by a script), follow section 8 instead, or the controller refuses to overwrite it.

Merge, check `Synced=True`, then restart the consumer.

## 6. Rotate everything after a Sealing Key leak

The certificate `sealed-secrets-cert.pem` is public; a leaked certificate is harmless. This section is for a leak of the **Sealing Key**, the private key in `kube-system` (for example, a backup file that got out). With it, anyone can decrypt every SealedSecret in the git history, so:

1. a new Sealing Key, so that new values are not readable with the old one, and
2. new values for everything that is secret, because the old values are readable forever.

Do it in this order. The steps before the merge only change files.

**Planned key change without a leak:** do steps 1, 2, 3, 5, 7 and 8 only. The values stay the same, so nothing needs rotating (step 4) and no pod needs a restart (step 6).

**1. Generate a new Sealing Key.** In `gitops/apps/platform/sealed-secrets/values.yaml`, set the cutoff time to now (RFC 1123, from `date -R`):

```yaml
sealed-secrets:
  fullnameOverride: sealed-secrets-controller
  keyrenewperiod: "0"
  # Generate a new Sealing Key on start if the newest one is older (key leak, see gitops/secrets/README.md).
  keycutofftime: "Thu, 03 Dec 2026 16:00:00 +0100"
```

PR and merge. Argo CD restarts the controller with `--key-cutoff-time`, and it generates a new key, because its newest key is older than the cutoff. The old key stays active, so everything still decrypts. The value can stay in the file: once the new key exists, it has no further effect.

Check *(prod)*: there are now two keys.

```bash
kubectl get secret -n kube-system -l sealedsecrets.bitnami.com/sealed-secrets-key \
  -o custom-columns=NAME:.metadata.name,CREATED:.metadata.creationTimestamp
```

**2. Fetch the new certificate** (public) and commit it:

```bash
ssh <prod> kubectl get secret -n kube-system -l sealedsecrets.bitnami.com/sealed-secrets-key=active -o json \
  | jq -r '.items | sort_by(.metadata.creationTimestamp) | last | .data["tls.crt"]' \
  | base64 -d > gitops/secrets/sealed-secrets-cert.pem
git diff --stat gitops/secrets/sealed-secrets-cert.pem    # must have changed
```

From now on, everything is sealed with the new key.

**3. Reseal every file with the new key.** This keeps the current values, but encrypts them with the new key, including the keys that are not secret (`POSTGRES_PORT` and so on). It reads the live Secrets over `KUBECTL` and overwrites `prod/`:

```bash
./gitops/secrets/migrate-from-cluster.sh --all | tee ~/reseal-before.txt
./gitops/secrets/seal.sh check
```

Press Enter at a prompt for a key that does not exist yet. Ignore the `kubectl annotate` commands it prints at the end; they are for the takeover only. Keep `~/reseal-before.txt` locally (hashes, no values).

**4. Rotate every secret value** with the table in section 4, on top of the resealed files: every row except the last two, i.e. the Shared Values, both database passwords, `INFLUX_TOKEN`, `BREVO_API_KEY`, `GRAFANA_JWT_PRIVATE_KEY` and every `*_CLIENT_SECRET`. Plan the `APP_JWT_SECRET` effect (all case tokens invalid) with the team first.

**5. PR and merge** steps 3 and 4 together. Check *(prod)* that every SealedSecret is `Synced=True`:

```bash
kubectl get sealedsecrets -A
```

**6. Change the outside systems and restart** in the order of section 4: `ALTER USER` for both passwords, new tokens in InfluxDB, Brevo and the provider portals, then restart every consumer in the table of section 2. Then revoke the old tokens and client secrets.

**7. Retire the old key** *(prod)*. Only after step 5 shows every SealedSecret `Synced=True`. A key labelled anything other than `active` is no longer used by the controller:

```bash
kubectl get secret -n kube-system -l sealedsecrets.bitnami.com/sealed-secrets-key=active \
  -o custom-columns=NAME:.metadata.name,CREATED:.metadata.creationTimestamp
kubectl label secret <old-key-name> -n kube-system sealedsecrets.bitnami.com/sealed-secrets-key=compromised --overwrite
kubectl rollout restart deployment/sealed-secrets-controller -n kube-system
kubectl get sealedsecrets -A     # still all Synced=True
```

If a SealedSecret fails now, it was still encrypted with the old key: label the old key `active` again, restart the controller, reseal that file (step 3) and try again.

**8. Back up the new key** (section 9) and destroy every copy of the old backup. The old key can be deleted from the cluster later with `kubectl delete secret <old-key-name> -n kube-system`.

## 7. Read a current value

Git holds no plaintext. Read the value from the cluster *(prod)*:

```bash
kubectl get secret db-lord-secrets -n db-lord -o jsonpath='{.data.INFLUX_TOKEN}' | base64 -d; echo
```

This prints the value on your screen. Do not paste it anywhere. To compare values without showing them, use hashes:

```bash
./gitops/secrets/migrate-from-cluster.sh --hashes db-lord/db-lord-secrets
```

## 8. Take over an existing Secret

The controller refuses to overwrite a Secret it did not create. To bring a Secret that already exists in production (created by hand or by `scripts/bootstrap-runtime-secrets.sh`) under git, without downtime:

1. Add it to `INVENTORY` in `migrate-from-cluster.sh` if it is new, then seal the live values:

   ```bash
   ./gitops/secrets/migrate-from-cluster.sh <namespace>/<secret> | tee ~/takeover-before.txt
   ./gitops/secrets/seal.sh check
   ```

   Read the Shared Value warnings: differing hashes mean production is already inconsistent. Decide which value is right before the merge.

2. *(prod)* Mark the Secret as managed. On its own this changes nothing:

   ```bash
   kubectl annotate secret <secret> -n <namespace> sealedsecrets.bitnami.com/managed=true
   ```

3. PR and merge. The controller updates the existing Secret in place (same `creationTimestamp`) and adds an ownerReference to the SealedSecret. Labels and annotations are replaced by those of the SealedSecret, so `kubectl.kubernetes.io/last-applied-configuration` (often a plaintext copy) and Helm labels disappear.
4. Check *(prod)*: `Synced=True`, `kubectl get secret <secret> -n <namespace> -o jsonpath='{.metadata.ownerReferences[0].kind}'` prints `SealedSecret`, and `migrate-from-cluster.sh --hashes <namespace>/<secret>` matches step 1.
5. Restart the consumers only after the hashes match.

## 9. Sealing Key: backup and restore

There is exactly **one** Sealing Key: automatic renewal is off (`keyrenewperiod: "0"` in `gitops/apps/platform/sealed-secrets/values.yaml`). So there is exactly one thing to back up, and the certificate in this directory stays valid until someone renews the key on purpose (section 6).

Without the Sealing Key, nothing under `prod/` can be decrypted: after a cluster loss, every value would have to be set again by hand.

**Backup** *(prod)*. Never commit it and never paste it anywhere:

```bash
ssh <prod> kubectl get secret -n kube-system -l sealedsecrets.bitnami.com/sealed-secrets-key -o yaml \
  > <backup path outside the repo>/sealing-key.yaml
chmod 600 <backup path outside the repo>/sealing-key.yaml
```

Make a new backup after every key change.

**Restore** on a new cluster, before the SealedSecrets are synced (or at any time; the controller then retries):

```bash
ssh <prod> kubectl apply -f - < <backup path outside the repo>/sealing-key.yaml
ssh <prod> kubectl delete pod -n kube-system -l app.kubernetes.io/name=sealed-secrets
```

The key Secret carries the label `sealedsecrets.bitnami.com/sealed-secrets-key=active`; the controller loads every key with that label on start. If `kubectl apply` refuses the file because of `resourceVersion` or `uid`, remove those lines from a copy and apply that. Then check that `kubectl get sealedsecrets -A` shows `Synced=True` everywhere, and that the certificate in this directory still matches:

```bash
ssh <prod> kubectl get secret -n kube-system -l sealedsecrets.bitnami.com/sealed-secrets-key=active -o json \
  | jq -r '.items | sort_by(.metadata.creationTimestamp) | last | .data["tls.crt"]' | base64 -d \
  | diff - gitops/secrets/sealed-secrets-cert.pem && echo "certificate matches"
```

If the controller started before the key was restored, it generated a key of its own. Delete that one, then restart the controller.

## 10. Local development

Locally there is no controller and nothing is encrypted. `values-local.yaml` renders the Dev Secrets from `local/`: plain Secrets with values that are only valid on your machine, committed in plain text.

To change a Dev Secret, edit `local/<namespace>/<secret>.yaml`, then:

- **without `--argocd`:** run `./gitops/local/setup-local.sh --skip-build` again (or only the `helm upgrade --install secrets` command of step 2a);
- **with `--argocd`:** push the branch that the local Argo CD follows.

Then restart the consumer, as in production. See [`gitops/local/README.md`](../local/README.md), step 2a.

## 11. Troubleshooting

**SealedSecret is not `Synced`.** Look at the reason *(prod)*:

```bash
kubectl describe sealedsecret <name> -n <namespace>
kubectl logs -n kube-system deployment/sealed-secrets-controller --since=15m
```

- `no key could decrypt secret`: sealed with another certificate (check that `sealed-secrets-cert.pem` matches, section 9), or sealed for another namespace or name (strict scope: the path under `prod/` must match the Secret). Seal it again.
- `Resource "<name>" already exists and is not managed by SealedSecret`: the Secret existed before. Take it over with the annotation (section 8).

**Pods still have the old value.** Environment variables are read at container start. Restart the consumers (section 2); a value mounted as a file is updated after a short delay, but most services read it only at start too.

**A file was deleted, but the Secret is still there.** The `secrets` application has `prune: false`, on purpose: deleting a SealedSecret makes the controller delete the Secret it owns, which takes the service down. To remove a Secret for good, delete its file, merge, and then *(prod)* `kubectl delete sealedsecret <name> -n <namespace>`, which also deletes the Secret. To keep the Secret but stop managing it, remove its ownerReference with `kubectl patch` before deleting the SealedSecret.

**`seal.sh check` fails.** It names the missing Shared Value target, the missing Dev Secret, or a plaintext Secret under `prod/`. Fix the file; never commit a plaintext Secret under `prod/`.

## 12. Possible later improvement

Pods do not reload changed secrets; after every change someone runs `kubectl rollout restart`. [Reloader](https://github.com/stakater/Reloader) could restart the consumers automatically when a Secret changes. It is not installed, to keep the setup small.
