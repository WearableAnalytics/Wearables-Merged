# llm-worker: LLM task queue

Clinicians' questions (chat) and scheduled shift reviews (scheduler) become **tasks** in one PostgreSQL queue. A
worker claims them by priority and runs them; only structured SQL conditions can notify a clinician, the model only
explains.

```
chat ──────────┐                                            ┌─► answer + result   (tasks.task_runs)
               ├─► submit ─► catalog ─► tasks.task_runs ─► worker ─┤
scheduler tick ┘   (checks template,     (pending)    (claim by   └─► notifications (tasks.notifications,
                    trigger, params)                   priority)      scheduled shift_review only)
```

## Layout

| Part | Files | Owner |
| --- | --- | --- |
| Queue contract | `sql/`, `tasks/model.py`, `tasks/catalog.py`, `tasks/repository.py`, `ports.py`, `scheduler/rule.py`, `scheduler/slots.py`, `testing/` | shared: change only together |
| Serving data contract | `sql/20_vitals.sql`, `vitals/catalog.yaml`, `signals.py`, `mock/` | shared: change only together |
| Submitting tasks | chat API, scheduler tick and rules API | see [Submitting tasks](#submitting-tasks) |
| Running tasks | worker loop, template handlers, model access | see [Running tasks](#running-tasks) |

Rules of the contract:

- **Templates are defined once**, in `tasks/catalog.py`: name, who may submit it (`triggers`), priority, batch size and
  the params model. Submitting checks a request against it; the worker runs a handler per catalog entry.
- **`params` select the data, the prompt only carries the question.** Params are stored resolved (concrete dates), so a
  task reads the same nights whenever it runs.
- **Only a `shift_review` started by the schedule may notify** (`catalog.may_notify`), whatever a handler returns.
- **The contract never imports the model stack** (LOTUS, pandas, torch): the chat and scheduler processes stay small.
- **Ports** (`ports.py`) are what one side needs from the other: `RuleSource` (the worker reads rules, the scheduler
  stores them), `PatientLookup` (the chat checks a patient has data) and `VitalsReader` (everything reads the gold
  serving data through it). Each has an in-memory fake in
  `testing/fakes.py` and contract tests in `testing/contracts.py` that every implementation must pass.

## Queue

`tasks.task_runs` is claimed with `FOR UPDATE SKIP LOCKED`:

| Column / call | Meaning |
| --- | --- |
| `priority` | lower runs first; from the catalog |
| `dedup_key` | the same key is enqueued once (a rule's shift slot) |
| `supersede_key` + `supersede_pending()` | a newer task replaces older *pending* ones with the key; running ones finish |
| `expires_at` | not run after this; marked `expired` at the next claim |
| lease (`locked_until`) | an expired lease is claimed again by another worker; the old one can no longer write back |
| `fail()` | retried with exponential backoff until `max_attempts`, then `failed` |
| `defer()` | back to the queue later without using an attempt (data not there yet) |

States: `pending → processing → finished | failed`, or `superseded` / `expired` without running.

## Serving data

The gold job writes the `vitals` schema; the worker and the APIs only read it, **through `VitalsReader`**
(`ports.py`, models in `vitals/model.py`). Only `vitals/pg.py` queries the tables, so when the schema changes after
research, `sql/20_vitals.sql`, `vitals/pg.py` and the writers (gold job, `mock/load.py`) change, and the readers
do not; `InMemoryVitalsReader` and `PgVitalsReader` pass the same contract tests (`testing/contracts.py`).

Names and meanings (units, which direction is worse, caveats) are in `vitals/catalog.yaml`, never hard-coded
elsewhere.

| Table | One row per |
| --- | --- |
| `patients` | patient: timezone, last complete night (closed and synced) |
| `sources`, `source_offers` | device a patient wears; what it delivers (series or vendor summary), in which context, how often |
| `episodes` | sleep or exercise period |
| `series_5min` | patient, series signal and 5-minute bucket: mean / min / max, readings, context, source; no row = no readings |
| `daily_values` | patient, metric and day (night metrics: the main sleep, dated by the wake-up day): value, coverage, kind, source, baseline, z |

A metric is **missing** on a day when the patient's device offers it but `value` is NULL or coverage is low, and **not
evaluable** when no device of the patient offers it (`source_offers`). Wearables differ: HRV is SDNN on Apple and
RMSSD elsewhere, some devices give SpO2 only as a nightly average, some give no series at all.

`load-mock` fills the schema from `mock/scenarios/` (one hand-written patient each) through six mock device profiles
(`mock/devices.py`: Apple Watch, Garmin, Polar, Fitbit / Pixel via Google Health, Oura Ring, WHOOP), with their
intervals by context and their gaps.

## Commands

`python -m llm_worker <command>`; each command is a module in `llm_worker/commands/` that registers itself.

| Command | Does |
| --- | --- |
| `migrate` | create or upgrade every schema (`llm_worker/sql/*.sql` in name order, idempotent) |
| `load-mock [--days N] [--series-days N] [--end-night D]` | replace the serving data with the mock scenarios; `--end-night yesterday` moves their dates so the data ends then |

## Submitting tasks

Two processes queue tasks; neither imports a model or the semantic stack. Every entry point goes through
`tasks/service.py` `submit`, which checks the request against the catalog (template, trigger, params) and sets the
priority.

| Process | Command | What it queues |
|---|---|---|
| Chat (`web/app.py`) | `python -m llm_worker web` | `patient_explain` for the patient selected in the page and a range of at most 14 nights (default: the last 7 with data) |
| Scheduler (`scheduler/api.py`, `scheduler/tick.py`) | `python -m llm_worker scheduler` | `shift_review` for each active rule's latest due shift slot; "run now" from the page (a report, never a notification) |

- **Chat routing** (`tasks/router.py`) is by rules, without a model. The patient is never read from the text; the text
  may set the number of nights ("last 3 nights"), a range picked in the form wins. Dates are fixed before queueing,
  so a task reads the same data whenever it runs. Standing requests ("watch ... every shift") are refused with a
  pointer to the scheduler page.
- **Tick**: one scheduler replica enqueues (advisory lock). Per rule only the latest due slot, never a backlog after
  downtime or a pause; a slot is queued once (dedup key per rule, version and slot), a newer slot supersedes the rule's
  pending review, and a review expires when the next slot starts. `python -m llm_worker scheduler tick --at <time>`
  runs one tick as if it were that time.
- **Rules** are versioned: a change adds a version, the old ones stay. Status: draft → active ⇄ paused → archived.
  Status changes, mutes and runs from the page are recorded with who did it (`scheduler.rule_events`, append-only);
  "run now" clicks within the same minute get the same review.
- **Patients** come from `VitalsReader` (`patients.py`); the chat checks the patient's latest complete night.
- **Pages** are in `services/web` (see [Pages](#pages)); the APIs serve none.

API (errors are `{"detail": "..."}`, request validation errors FastAPI's 422):

| Chat | Scheduler |
|---|---|
| `GET /api/status`, `GET /api/patients` | `GET /api/patients`, `GET/POST /api/cohorts` |
| `POST /api/chat` → 201 `{task_id, template, params, notice}` | `GET/POST /api/rules`, `GET/PUT /api/rules/{id}` |
| `GET /api/tasks?trigger&template&submitted_by&limit`, `GET /api/tasks/{id}` | `POST /api/rules/{id}/activate\|pause\|archive\|mute\|run-now` (body `user`) |
| | `GET /api/rules/{id}/reports`, `GET /api/rules/{id}/events`, `GET /api/notifications` |

## Running tasks

| Command | Does |
| --- | --- |
| `run` | claim batches until stopped (SIGTERM finishes the batch in hand) |
| `once` | drain the queue, then exit |
| `fake-llm [--host H] [--port 11434]` | an OpenAI-compatible stand-in that answers with the evidence ids it was given |

The worker claims a batch, runs the template's handler without holding a connection, then writes the outcome:
`finished` with an output, `deferred` (retry later, no attempt used) or `failed` (retried with backoff until
`WORKER_MAX_ATTEMPTS`, unless final). Notifications are written with the result and logged after the commit;
only `schedule` runs of a template that notifies may write them.

| Template | Reads | Output (`llm_worker/tasks/output.py`) |
| --- | --- | --- |
| `shift_review` | the rule version (scheduler tables, or `WORKER_RULES_FILE` when set), the cohort's daily values for `window_nights` | `ShiftReviewOutput`: one verdict per patient with reasons, missing nights and the metric grid; no LLM |
| `patient_explain` | daily values for the range, 5-minute excerpts of the most deviating night, patient context | `PatientExplainOutput`: the same grid, excerpts, evidence and an LLM summary that cites evidence ids |

Verdicts: `deviates` (meets a rule condition, or differs from the patient's own baseline), `no_data` (the device
offers the metric but the value is missing or below the coverage floor), `not_evaluable` (no device measures it),
`as_expected`. Evidence ids are `d<days ago>:<metric>`, `s<days ago>:<signal>` and `c:<context entry>`; a summary
that cites no valid id is replaced by the deviating values themselves.

A deviating patient in a scheduled `shift_review` is notified unless the rule is not active, muted or has
notifications off, the patient's data does not reach the night before the shift (`stale_data`: reported, never sent),
the patient was notified for this rule within its `cooldown_hours`, or already for the same night
(`already_notified`). The reason is in the report (`not_notified`).

Models: `WORKER_LLM_LIGHT_*` and `WORKER_LLM_HEAVY_*` override `WORKER_LLM_BASE_URL` / `WORKER_LLM_MODEL` per tier.

`rules.local.yaml` holds one cohort and one rule for running the worker without the scheduler
(`WORKER_RULES_FILE=/app/rules.local.yaml docker compose up worker`). The chart deploys the worker only when `worker.enabled` is true (local
values).

### Pages

The clinician pages live in `services/web` (`src/features/clinical`): ask about one patient over a range of nights,
and the shift handover with its watch rules and patient groups. The BFF serves these APIs to them under
`/api/clinical/{chat,scheduler}` (`CLINICAL_CHAT_API_URL`, `CLINICAL_SCHEDULER_API_URL`) and fills in the user from
the session. To work on the pages without a database: `uv run python -m tests.ui_stub chat|scheduler --port 8100|8101`
answers with the JSON in `tests/fixtures/api/`, which `uv run python -m tests.fixtures.api.generate` rebuilds from the
real handlers. The web tests load the same JSON.

## Local stack

Everything on the mock data, with a fake model; Docker and Node 20+. The mock data ends yesterday
(`MOCK_END_NIGHT=2026-03-14` keeps the scenarios' own dates).

| Port | Process |
| --- | --- |
| 5173 | clinician pages (`services/web`, Vite) |
| 3001 | BFF (`services/backend/wearables-bff`) |
| 8090 | stand-in for db_lord's `/control` API, so the BFF can sign in without db_lord |
| 8000 / 8001 | chat / scheduler APIs |
| 55433 | PostgreSQL (`WORKER_PG_PORT`) |

```bash
# 1. queue, chat, scheduler, worker, fake model (from services/analytics/llm-worker)
docker compose up --build -d

# 2. BFF (from services/backend/wearables-bff), two terminals
npm ci
npm run dev:control-stub
npm run dev:clinical          # settings: dev/clinical-local.env

# 3. pages (from services/web)
npm ci
cp .env.example .env          # proxies /api to the BFF on :3001
npm run dev                   # http://localhost:5173, sign in with any email
```

Then open `/clinical/ask` (question about one patient) or `/clinical/handover` (rules, patient groups, shift report).
Without signing in: `curl localhost:8000/api/patients`, `POST localhost:8000/api/chat`, `localhost:8001/api/rules`.

The scheduler ticks every 30 s and queues each active rule's latest shift slot since its activation, so a new rule's
first scheduled review (the only kind that notifies) comes at its next shift. To get one now, move the activation of
rule 1 back a day in the local database; the next tick queues the latest past slot and the worker runs it. A review
whose patients have no data for the night before the shift reports them but notifies nobody.

```bash
docker compose exec postgres \
  psql -U worker -d worker -c "UPDATE scheduler.rules SET activated_at = now() - interval '1 day' WHERE rule_id = 1"
```

"Run now" on the rule page needs no tick; it writes a report, never a notification. Logs:
`docker compose logs -f worker scheduler`; stop with `docker compose down -v`. One pass over the queue:
`docker compose run --rm worker python -m llm_worker once`.

## Development

```bash
uv sync
uv run pytest -q          # needs Docker for a throwaway PostgreSQL (testcontainers)
uv run ruff check . && uv run ruff format --check .
docker compose up --build # the whole stack on the mock data (see Local stack)
```

Write the test first, then the code. Time is injected (`testing.fakes.FixedClock`); tests never sleep.

Settings are environment variables with the prefix `WORKER_` (`llm_worker/settings.py`), e.g. `WORKER_DSN`.
