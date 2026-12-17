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

- `external` (default): Services without a selector plus an EndpointSlice pointing at `llm.<tier>.address`, a model server outside the cluster (production: a GPU VM; local: Ollama on the host). Moving the model only changes the address.
- `in-cluster`: one Ollama Deployment per tier on a GPU node (`llm.inCluster`). Not used yet.

## Values to set

| Value | Production | Local (`values-local.yaml`) |
|---|---|---|
| `llm.light/heavy.address` | GPU VM IP (**placeholder** `192.0.2.10`) | host IP from `gitops/local/local-llm.sh` |
| `llm.light/heavy.model` | **placeholder**, decided with the GPU | `qwen2.5:3b` for both |
| `secretRef` | `llm-worker-secrets`: `WORKER_DSN`, `WORKER_LLM_API_KEY`, `WORKER_DB_LORD_TOKEN` | Dev Secret in `gitops/secrets/local/llm` |
| `worker.templates` | empty = all; set it to split a clinical pool from a chat pool | – |
| `networkPolicy` | on: only `wearables-bff` pods reach `chat` and `scheduler` (they trust the user name the BFF sends); needs a CNI that enforces it | same |

Environment variable names and meanings: the service README, section *Settings*.

## Install

`worker.enabled` is false in production until the model host exists (`llm.*.address` is a placeholder); locally it is
on. How it is installed (Helm locally, Argo CD) is described with the components that need it.

## Tests

```bash
python -m pytest gitops/apps/analytics/llm-worker/tests   # helm template only, no cluster
```
