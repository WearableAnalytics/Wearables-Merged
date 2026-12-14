-- Descriptive context, later from db_lord / FHIR. Conditions, medications and notes in one table.
CREATE SCHEMA IF NOT EXISTS patient_context;

CREATE TABLE IF NOT EXISTS patient_context.profiles (
    patient_id  text PRIMARY KEY,
    birth_year  integer NOT NULL,
    sex         text NOT NULL,
    display_name text                           -- mock patients only (P-0xx); real names come from db_lord
);
ALTER TABLE patient_context.profiles ADD COLUMN IF NOT EXISTS display_name text;

CREATE TABLE IF NOT EXISTS patient_context.entries (
    entry_id    integer PRIMARY KEY,
    patient_id  text NOT NULL REFERENCES patient_context.profiles (patient_id),
    kind        text NOT NULL CHECK (kind IN ('condition', 'medication', 'encounter', 'note')),
    ts          timestamp,                     -- NULL for standing facts (a known condition)
    text        text NOT NULL
);

CREATE INDEX IF NOT EXISTS entries_by_patient ON patient_context.entries (patient_id, ts);

-- Encounters (visits): FHIR Encounter later; mock rows (source = 'mock') until then. For the patient panel only.
-- No foreign key to profiles: real patients (from the gold job and db_lord) have no profile row.
CREATE TABLE IF NOT EXISTS patient_context.encounters (
    encounter_id  text PRIMARY KEY,
    patient_id    text NOT NULL,
    status        text NOT NULL,                -- FHIR Encounter.status: planned, in-progress, finished, ...
    class         text NOT NULL,                -- FHIR v3 ActCode: AMB, EMER, IMP, VR, HH
    type          text NOT NULL,
    reason        text,
    period_start  timestamptz NOT NULL,
    period_end    timestamptz,
    practitioner  text,
    location      text,
    source        text NOT NULL DEFAULT 'mock'  -- 'mock' or the FHIR server it came from
);

CREATE INDEX IF NOT EXISTS encounters_by_patient ON patient_context.encounters (patient_id, period_start);
