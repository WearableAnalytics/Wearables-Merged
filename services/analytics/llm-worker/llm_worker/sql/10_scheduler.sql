-- Watch rules configured by clinicians. A rule version is append-only; `rules` is the only mutable table.
CREATE SCHEMA IF NOT EXISTS scheduler;

CREATE TABLE IF NOT EXISTS scheduler.cohorts (
    cohort_id    integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name         text NOT NULL,
    owner        text NOT NULL,
    patient_ids  text[] NOT NULL DEFAULT '{}',  -- later: a db_lord context (ward)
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
    activated_at     timestamptz,  -- slots before it are never enqueued (no backfill on activation or resume)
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

CREATE OR REPLACE FUNCTION scheduler.append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '%.% is append-only', TG_TABLE_SCHEMA, TG_TABLE_NAME;
END;
$$;

CREATE OR REPLACE TRIGGER rule_versions_append_only
    BEFORE UPDATE OR DELETE ON scheduler.rule_versions
    FOR EACH ROW EXECUTE FUNCTION scheduler.append_only();

-- One row per (rule, shift slot) that was enqueued: the scheduler never enqueues a slot twice.
CREATE TABLE IF NOT EXISTS scheduler.rule_slots (
    rule_id      integer NOT NULL REFERENCES scheduler.rules (rule_id),
    version      integer NOT NULL,
    slot_at      timestamptz NOT NULL,
    task_id      bigint NOT NULL REFERENCES tasks.task_runs (task_id),
    enqueued_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (rule_id, slot_at)
);

-- Who changed a rule's state and when: status changes, mutes, runs from the page. Versions record their own author.
CREATE TABLE IF NOT EXISTS scheduler.rule_events (
    event_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rule_id   integer NOT NULL REFERENCES scheduler.rules (rule_id),
    action    text NOT NULL,  -- active, paused, archived, mute, unmute, run_now
    actor     text NOT NULL,
    detail    jsonb NOT NULL DEFAULT '{}',
    at        timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS rule_events_by_rule ON scheduler.rule_events (rule_id, event_id);

CREATE OR REPLACE TRIGGER rule_events_append_only
    BEFORE UPDATE OR DELETE ON scheduler.rule_events
    FOR EACH ROW EXECUTE FUNCTION scheduler.append_only();
