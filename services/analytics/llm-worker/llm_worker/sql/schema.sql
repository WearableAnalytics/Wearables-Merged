-- llm_serving schema for llm-worker, applied by `migrate` as user llm (owner of llm_serving).
-- Idempotent: creates a new database and upgrades an existing one.
BEGIN;

CREATE SCHEMA IF NOT EXISTS tasks;
CREATE SCHEMA IF NOT EXISTS scheduler;
CREATE SCHEMA IF NOT EXISTS vitals;
CREATE SCHEMA IF NOT EXISTS patient_context;

-- tasks: the task queue (chat questions, scheduled shift reviews)
CREATE TABLE IF NOT EXISTS tasks.task_runs (
    task_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    template       text NOT NULL,
    params         jsonb NOT NULL DEFAULT '{}',
    prompt         text NOT NULL,
    trigger        text NOT NULL CONSTRAINT task_runs_trigger_check CHECK (trigger IN ('chat', 'schedule')),
    submitted_by   text NOT NULL,
    priority       integer NOT NULL DEFAULT 10,
    dedup_key      text UNIQUE,
    supersede_key  text,
    expires_at     timestamptz,
    state          text NOT NULL DEFAULT 'pending' CONSTRAINT task_runs_state_check
                   CHECK (state IN ('pending', 'processing', 'finished', 'failed', 'superseded', 'expired')),
    attempts       integer NOT NULL DEFAULT 0,
    run_after      timestamptz NOT NULL DEFAULT now(),
    locked_by      text,
    locked_until   timestamptz,
    answer         text,
    result         jsonb,
    error          text,
    model          text,
    spec_versions  jsonb,
    created_at     timestamptz NOT NULL DEFAULT now(),
    started_at     timestamptz,
    finished_at    timestamptz
);
CREATE INDEX IF NOT EXISTS task_runs_open
    ON tasks.task_runs (priority, run_after, task_id) WHERE state IN ('pending', 'processing');
CREATE INDEX IF NOT EXISTS task_runs_pending_by_supersede_key
    ON tasks.task_runs (supersede_key) WHERE state = 'pending';

CREATE TABLE IF NOT EXISTS tasks.notifications (
    notification_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    task_id         bigint NOT NULL REFERENCES tasks.task_runs (task_id),
    patient_id      text NOT NULL,
    night_date      date NOT NULL,
    verdict         text NOT NULL,
    explanation     text,
    rule_id         integer,
    slot_at         timestamptz,
    reasons         jsonb NOT NULL DEFAULT '[]',
    created_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT notifications_task_patient_key UNIQUE (task_id, patient_id)
);

-- scheduler: clinician watch rules; rule_versions and rule_events are append-only
CREATE TABLE IF NOT EXISTS scheduler.cohorts (
    cohort_id    integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name         text NOT NULL,
    owner        text NOT NULL,
    patient_ids  text[] NOT NULL DEFAULT '{}',
    created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scheduler.rules (
    rule_id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name             text NOT NULL,
    owner            text NOT NULL,
    cohort_id        integer NOT NULL REFERENCES scheduler.cohorts (cohort_id),
    status           text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'active', 'paused', 'archived')),
    current_version  integer NOT NULL DEFAULT 1,
    muted_until      timestamptz,
    activated_at     timestamptz,
    source           text NOT NULL DEFAULT 'form' CHECK (source IN ('form', 'chat')),
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scheduler.rule_versions (
    rule_id     integer NOT NULL REFERENCES scheduler.rules (rule_id),
    version     integer NOT NULL,
    spec        jsonb NOT NULL,
    created_by  text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (rule_id, version)
);

CREATE TABLE IF NOT EXISTS scheduler.rule_slots (
    rule_id      integer NOT NULL REFERENCES scheduler.rules (rule_id),
    version      integer NOT NULL,
    slot_at      timestamptz NOT NULL,
    task_id      bigint NOT NULL REFERENCES tasks.task_runs (task_id),
    enqueued_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (rule_id, slot_at)
);

CREATE TABLE IF NOT EXISTS scheduler.rule_events (
    event_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rule_id   integer NOT NULL REFERENCES scheduler.rules (rule_id),
    action    text NOT NULL,
    actor     text NOT NULL,
    detail    jsonb NOT NULL DEFAULT '{}',
    at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS rule_events_by_rule ON scheduler.rule_events (rule_id, event_id);

CREATE OR REPLACE FUNCTION scheduler.append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '%.% is append-only', TG_TABLE_SCHEMA, TG_TABLE_NAME;
END;
$$;
CREATE OR REPLACE TRIGGER rule_versions_append_only
    BEFORE UPDATE OR DELETE ON scheduler.rule_versions FOR EACH ROW EXECUTE FUNCTION scheduler.append_only();
CREATE OR REPLACE TRIGGER rule_events_append_only
    BEFORE UPDATE OR DELETE ON scheduler.rule_events FOR EACH ROW EXECUTE FUNCTION scheduler.append_only();

-- v1 (nightly_* tables, staging copies and their commit function) is replaced, not migrated: drop it.
DROP SCHEMA IF EXISTS vitals_staging CASCADE;
DROP FUNCTION IF EXISTS vitals.commit_batch(text);
DROP TABLE IF EXISTS vitals.nightly_flags, vitals.nightly_deviations, vitals.nightly_features;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = 'vitals' AND table_name = 'sync_batches' AND column_name = 'night_from') THEN
        DROP TABLE vitals.sync_batches CASCADE;
    END IF;
END $$;

-- vitals: gold serving tables, written by the gold job or load-mock, read by the worker
CREATE TABLE IF NOT EXISTS vitals.sync_batches (
    batch_id         text PRIMARY KEY,
    schema_version   integer NOT NULL DEFAULT 2,
    catalog_version  integer NOT NULL,
    source           text NOT NULL,
    covers_from      date NOT NULL,
    covers_to        date NOT NULL,
    status           text NOT NULL CHECK (status IN ('staged', 'committed', 'rejected')),
    staged_at        timestamptz NOT NULL DEFAULT now(),
    committed_at     timestamptz
);

CREATE TABLE IF NOT EXISTS vitals.patients (
    patient_id           text PRIMARY KEY,
    timezone             text NOT NULL,
    last_complete_night  date,
    last_data_at         timestamptz,
    batch_id             text NOT NULL REFERENCES vitals.sync_batches (batch_id)
);

CREATE TABLE IF NOT EXISTS vitals.sources (
    patient_id    text NOT NULL,
    source_key    text NOT NULL,
    platform      text NOT NULL,
    device_class  text NOT NULL CHECK (device_class IN ('watch', 'ring', 'band', 'strap', 'phone')),
    label         text NOT NULL,
    first_seen    date NOT NULL,
    last_seen     date NOT NULL,
    batch_id      text NOT NULL REFERENCES vitals.sync_batches (batch_id),
    PRIMARY KEY (patient_id, source_key)
);

CREATE TABLE IF NOT EXISTS vitals.source_offers (
    patient_id         text NOT NULL,
    source_key         text NOT NULL,
    name               text NOT NULL,
    kind               text NOT NULL CHECK (kind IN ('series', 'summary')),
    context            text NOT NULL CHECK (context IN ('sleep', 'rest', 'exercise', 'any')),
    median_interval_s  integer CHECK (median_interval_s > 0),
    batch_id           text NOT NULL REFERENCES vitals.sync_batches (batch_id),
    PRIMARY KEY (patient_id, source_key, name, kind, context),
    FOREIGN KEY (patient_id, source_key) REFERENCES vitals.sources (patient_id, source_key) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS vitals.episodes (
    patient_id  text NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('sleep', 'exercise')),
    start_at    timestamptz NOT NULL,
    end_at      timestamptz NOT NULL CHECK (end_at > start_at),
    source_key  text NOT NULL,
    inferred    boolean NOT NULL DEFAULT false,
    batch_id    text NOT NULL REFERENCES vitals.sync_batches (batch_id),
    PRIMARY KEY (patient_id, kind, start_at)
);

CREATE TABLE IF NOT EXISTS vitals.series_5min (
    patient_id    text NOT NULL,
    signal        text NOT NULL,
    bucket_start  timestamptz NOT NULL CONSTRAINT series_5min_bucket_aligned
                      CHECK (extract(epoch FROM bucket_start) = floor(extract(epoch FROM bucket_start) / 300) * 300),
    mean          double precision NOT NULL,
    min           double precision NOT NULL,
    max           double precision NOT NULL,
    n             integer NOT NULL CHECK (n > 0),
    covered_s     integer NOT NULL CHECK (covered_s BETWEEN 1 AND 300),
    context       text NOT NULL CHECK (context IN ('sleep', 'rest', 'exercise')),
    source_key    text NOT NULL,
    batch_id      text NOT NULL REFERENCES vitals.sync_batches (batch_id),
    PRIMARY KEY (patient_id, signal, bucket_start)
);

CREATE TABLE IF NOT EXISTS vitals.daily_values (
    patient_id       text NOT NULL,
    metric           text NOT NULL,
    day              date NOT NULL,
    value            double precision,
    n                integer,
    coverage         double precision NOT NULL DEFAULT 0 CONSTRAINT daily_values_coverage_fraction
                         CHECK (coverage BETWEEN 0 AND 1),
    kind             text NOT NULL CHECK (kind IN ('series', 'summary')),
    source_key       text NOT NULL,
    baseline_median  double precision,
    baseline_scale   double precision,
    baseline_n       integer,
    z                double precision,
    batch_id         text NOT NULL REFERENCES vitals.sync_batches (batch_id),
    PRIMARY KEY (patient_id, metric, day)
);
CREATE INDEX IF NOT EXISTS daily_values_by_metric ON vitals.daily_values (metric, day, z);

-- patient_context: descriptive context (mock now; db_lord / FHIR later)
CREATE TABLE IF NOT EXISTS patient_context.profiles (
    patient_id    text PRIMARY KEY,
    birth_year    integer NOT NULL,
    sex           text NOT NULL,
    display_name  text
);

CREATE TABLE IF NOT EXISTS patient_context.entries (
    entry_id    integer PRIMARY KEY,
    patient_id  text NOT NULL REFERENCES patient_context.profiles (patient_id),
    kind        text NOT NULL CHECK (kind IN ('condition', 'medication', 'encounter', 'note')),
    ts          timestamp,
    text        text NOT NULL
);
CREATE INDEX IF NOT EXISTS entries_by_patient ON patient_context.entries (patient_id, ts);

CREATE TABLE IF NOT EXISTS patient_context.encounters (
    encounter_id  text PRIMARY KEY,
    patient_id    text NOT NULL,
    status        text NOT NULL,
    class         text NOT NULL,
    type          text NOT NULL,
    reason        text,
    period_start  timestamptz NOT NULL,
    period_end    timestamptz,
    practitioner  text,
    location      text,
    source        text NOT NULL DEFAULT 'mock'
);
CREATE INDEX IF NOT EXISTS encounters_by_patient ON patient_context.encounters (patient_id, period_start);

COMMIT;
