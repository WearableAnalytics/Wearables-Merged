-- The task queue: one table for every kind of task (chat questions, scheduled shift reviews).
CREATE SCHEMA IF NOT EXISTS tasks;

CREATE TABLE IF NOT EXISTS tasks.task_runs (
    task_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    template       text NOT NULL,
    params         jsonb NOT NULL DEFAULT '{}',
    prompt         text NOT NULL,
    trigger        text NOT NULL CONSTRAINT task_runs_trigger_check CHECK (trigger IN ('chat', 'schedule')),
    submitted_by   text NOT NULL,
    priority       integer NOT NULL DEFAULT 10,  -- lower runs first
    dedup_key      text UNIQUE,                  -- the same key is enqueued once
    supersede_key  text,                         -- a newer task with this key replaces a pending one
    expires_at     timestamptz,                  -- not run after this (e.g. once the next shift has started)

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
    ON tasks.task_runs (priority, run_after, task_id)
    WHERE state IN ('pending', 'processing');

CREATE INDEX IF NOT EXISTS task_runs_pending_by_supersede_key
    ON tasks.task_runs (supersede_key) WHERE state = 'pending';

-- Written only by tasks that may notify (the catalog decides; the worker enforces it). One task can notify several
-- patients, each once.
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
