# Deployment flow and adding a new service

How a service gets from the repository to the local minikube cluster and to the production cluster (de.NBI), and
every file a new service has to be added to. `llm-worker` (`gitops/apps/analytics/llm-worker`) is a complete example.

An analysis that lives in its own repository is a plugin and needs only one entry: [ADDING-A-PLUGIN.md](ADDING-A-PLUGIN.md).

## 1. The three ways a service is deployed

| Target | Who deploys | Image | Values |
|---|---|---|---|
| Local, Helm mode (`gitops/local/setup-local.sh`) | the script, `helm upgrade --install` per chart | built into minikube by `gitops/local/build-local-images.sh` as `wearables-local/<service>:dev`, `pullPolicy: Never` | chart `values.yaml` + `values-local.yaml` |
| Local, Argo CD mode (`setup-local.sh --argocd [--revision <branch>]`) | Argo CD in minikube, reading the pushed branch from GitHub | same local image | root app `gitops/local/argocd/root-app.yaml` → `gitops/setup/argocd/apps` with `values.yaml` + `values-local.yaml` |
| Production (de.NBI) | Argo CD, root app `gitops/setup/argocd/root-app.yaml`, revision `main` | `ghcr.io/wearableanalytics/<image>`, published by CI; the newest `X.Y.Z` is set by argocd-image-updater | chart `values.yaml` only |

The ML pipeline is also deployed by Argo CD in production (the `ml-*` applications); locally it has its own script,
`gitops/local/setup-ml-local.sh` (`gitops/local/README.md`, step 17).

## 2. CI/CD

- `.github/workflows/publish-images.yml`: one matrix entry per image. Pull requests and pushes to `stage/ws2627`
  build and secret-scan only. Pushes to `main` publish `ghcr.io/wearableanalytics/<image>` tagged with the commit
  SHA and `latest`, plus `X.Y.Z` when the build context has a `VERSION` file (`X.Y` from the file, `Z` = commits to
  the context since the file last changed; `-stage` suffix off main). A service is only rebuilt when its context (or
  the workflow) changed in the push.
- `.github/workflows/stage-checks.yml`: lint and tests per service, selected with `dorny/paths-filter`, plus
  `gitops/secrets/seal.sh check`.
- `.github/workflows/cd.yml`: `helm lint` on every `Chart.yaml` under `gitops/apps`.
- argocd-image-updater (production only): watches the images listed in its values and writes the newest plain
  `X.Y.Z` tag into the Argo CD Application as Helm parameters (`image.tag`). Git keeps `tag: latest`.

The first image of a new service is published when its CI entry reaches `main`, while Argo CD creates the application
from the same merge: its pods may show `ImagePullBackOff` for a few minutes until the image exists.

## 3. Checklist: adding a service

Example names: service `llm-worker`, namespace `llm`, build context `services/analytics/llm-worker`.

1. **Build context** with a `Dockerfile` and a `VERSION` file (e.g. `0.1`), so CI produces `X.Y.Z` tags the
   image updater can follow.
2. **Helm chart** `gitops/apps/<group>/<service>/` with `Chart.yaml`, `templates/`, and
   - `values.yaml` (production): `image.repository: ghcr.io/wearableanalytics/<image>`, `tag: "latest"`,
     `pullPolicy: Always`, `secretRef` to a Secret the chart does not create, non-secret settings under `config`.
   - `values-local.yaml`: only the differences, at least
     `image: {repository: wearables-local/<service>, tag: dev, pullPolicy: Never}`, smaller resources, one replica.
3. **Secrets** (charts never create them): the dev values in `gitops/secrets/local/<namespace>/<name>.yaml`, and
   the production Secret sealed with `gitops/secrets/seal.sh set <namespace>/<name> <KEY>` into
   `gitops/secrets/prod/<namespace>/<name>.yaml`. A value that another Secret must hold too (a database password, a
   shared token) is a Shared Value: add it to `gitops/secrets/shared-values.yaml` and seal it with
   `seal.sh shared <NAME>`. Keep such a value in its own key; a key that embeds it (e.g. a full DSN) cannot be shared.
   List the Secret in `gitops/secrets/README.md`, section 2.
4. **Database** (only if the service needs one): add it to `databases:` in
   `gitops/apps/platform/prod-postgres/values.yaml` and `values-local.yaml`, with its password key in
   `prod-postgres-secret` (a Shared Value with the service's Secret). The init script only runs on an empty volume:
   on an existing volume, run it once after prod-postgres restarted with the new key (it is idempotent):
   `kubectl exec -n prod-postgres prod-postgres-0 -- bash /docker-entrypoint-initdb.d/init.sh`.
   `setup-local.sh` does this locally.
5. **Argo CD app list** `gitops/setup/argocd/apps/values.yaml` → `apps:` add `name`, `path`, `namespace`
   (`prune: false` for anything with state, `productionOnly: true` if it must not run locally, `releaseName` if the
   Helm release name differs).
6. **Local overrides of the app list** `gitops/setup/argocd/apps/values-local.yaml`: only if the local app list must
   differ.
7. **Local script** `gitops/local/setup-local.sh`: add `<app>:<release>:<namespace>` to `ARGOCD_APPS` (otherwise
   `--argocd` does not wait for it and a mode switch leaves it behind) and add the Helm-mode install step; document
   the step in `gitops/local/README.md`.
8. **Local image** `gitops/local/build-local-images.sh`: add `"<service>:<build context>"` to `SERVICES` and to the
   usage text.
9. **CI image** `.github/workflows/publish-images.yml`: add `{image: wearables-<service>, context: <build context>}`
   to the matrix and the context to both `paths:` lists (push and pull_request), or the workflow never starts for
   it. Add the tests to `stage-checks.yml` (paths filter + job), including chart tests if the chart has any.
10. **Image updater** `gitops/apps/platform/argocd-image-updater/values.yaml` → `images:` add
    `{application: <Argo CD app name>, image: ghcr.io/wearableanalytics/wearables-<service>}`. The application name
    must be the one from step 5.

## 4. Checking it

```bash
helm lint gitops/apps/<group>/<service>
helm template t gitops/apps/<group>/<service> -f gitops/apps/<group>/<service>/values.yaml \
  -f gitops/apps/<group>/<service>/values-local.yaml | kubectl apply --dry-run=client -f -
./gitops/secrets/seal.sh check
./gitops/local/build-local-images.sh <service>
./gitops/local/setup-local.sh --skip-build                     # Helm mode
./gitops/local/setup-local.sh --argocd --revision <branch>     # Argo CD mode, after pushing the branch
kubectl get applications -n argocd                             # Synced / Healthy
```

## 5. Known local pitfalls

- Switching Helm → Argo CD mode: `helm uninstall kafka` leaves KafkaTopics stuck in Terminating (Strimzi topic
  finalizer) — clear the finalizers; the Kafka PVC `data-0-kafka-dual-role-0` survives and the new broker fails with
  "Invalid cluster.id" — delete the PVC and the pod.
- minikube cannot get more memory than Docker Desktop allows: if `minikube start --memory=8g` fails, raise Docker's
  limit or start with less (the platform alone fits in about 6 GiB).
- The `deploy/local` docker compose Spark containers restart with Docker and compete for the same memory.
