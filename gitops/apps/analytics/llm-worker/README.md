# llm-worker chart

Deploys the semantic task worker ([`services/analytics/llm-worker`](../../../../services/analytics/llm-worker/README.md)) into namespace `llm`, from one image:

| Component | What it does | Service |
|---|---|---|
| `migrate` (hook Job) | `python -m llm_worker migrate` before every install / upgrade (Argo CD: PreSync) | – |
| `worker` | claims and runs tasks; the only component that calls a model | – |
| `chat` | chat API (the pages are in `services/web`, through the BFF) | `chat:8000` |
| `scheduler` | watch rules API, and the tick that enqueues shift reviews (1 replica) | `scheduler:8001` |
| `llm-light`, `llm-heavy` | the two model tiers; the worker only knows these names | `:11434` |

Neither page is exposed outside the cluster: `kubectl port-forward -n llm svc/chat 8000`.

## Model endpoints (`llm.mode`)

- `service` (production and local): ExternalName Services pointing at `llm.<tier>.host`, a DNS name on the same port: in production the cluster's shared Ollama (`ollama.bayes-llm.svc.cluster.local`), locally the host (`host.minikube.internal`).
- `external`: Services without a selector plus an EndpointSlice pointing at `llm.<tier>.address`, an IPv4 address outside the cluster (e.g. a GPU VM). Helm installs only: Argo CD excludes EndpointSlices by default and never applies them. An EndpointSlice also must not point at another Service's ClusterIP.
- `in-cluster`: one Ollama Deployment per tier on a GPU node (`llm.inCluster`). Not used yet.

## Values to set

| Value | Production | Local (`values-local.yaml`) |
|---|---|---|
| `llm.mode` | `service` | `service` |
| `llm.light/heavy.host` | `ollama.bayes-llm.svc.cluster.local` | `host.minikube.internal` |
| `llm.light/heavy.model` | `gemma4:26b-a4b` for both | `qwen2.5:3b` for both |
| `secretRef` | `llm-worker-secrets`: `WORKER_DB_PASSWORD` (the chart builds `WORKER_DSN` from it and `database`), `WORKER_LLM_API_KEY` | Dev Secret in `gitops/secrets/local/llm` |
| `worker.templates` | empty = all; set it to split a clinical pool from a chat pool | – |
| `networkPolicy` | on: only `wearables-bff` pods reach `chat` and `scheduler` (they trust the user name the BFF sends); needs a CNI that enforces it | same |

Environment variable names and meanings: the service README, section *Settings*.

## Install

- **Local:** `gitops/local/local-llm.sh` (Ollama on the host), then `gitops/local/setup-local.sh` (Helm) or
  `setup-local.sh --argocd --revision <branch>` (Argo CD). See `gitops/local/README.md`.
- **Production:** Argo CD application `llm-worker` (`gitops/setup/argocd/apps/values.yaml`), image tags from the image
  updater. The `llm_serving` database comes from `prod-postgres`; its init script runs only on an empty volume, so on
  an existing volume run it once after `prod-postgres` restarted with `LLM_SERVING_PASSWORD` (it is idempotent):

  ```bash
  kubectl exec -n prod-postgres prod-postgres-0 -- bash /docker-entrypoint-initdb.d/init.sh
  ```

  Then sync `llm-worker` again if its migration Job gave up before the database existed.
- **Turning it off:** `worker.enabled: false` stops the model calls and keeps the APIs; removing the application
  stops everything. The `llm_serving` database is kept.

## Tests

```bash
python -m pytest gitops/apps/analytics/llm-worker/tests   # helm template only, no cluster
```
