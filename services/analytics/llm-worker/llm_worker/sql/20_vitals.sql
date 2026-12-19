-- Gold serving tables (v2): written by the gold job, or by `load-mock` from the mock scenarios. Derived and
-- rebuildable; the worker and the APIs only read them. Names (signals, metrics): llm_worker/vitals/catalog.yaml.
--
--   patients       where each patient's data stands (timezone, last complete night)
--   sources        the devices a patient wears; source_offers: what each delivers, how often, in which context
--   episodes       sleep and exercise periods
--   series_5min    5-minute buckets of the series signals, one chosen source per patient, signal and bucket
--   daily_values   one value per patient, metric and day, with coverage, source and the personal baseline
CREATE SCHEMA IF NOT EXISTS vitals;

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

CREATE TABLE IF NOT EXISTS vitals.sync_batches (
    batch_id         text PRIMARY KEY,
    schema_version   integer NOT NULL DEFAULT 2,
    catalog_version  integer NOT NULL,
    source           text NOT NULL,             -- e.g. mock:<n scenarios>; later the lakeFS commit
    covers_from      date NOT NULL,
    covers_to        date NOT NULL,
    status           text NOT NULL CHECK (status IN ('staged', 'committed', 'rejected')),
    staged_at        timestamptz NOT NULL DEFAULT now(),
    committed_at     timestamptz
);

CREATE TABLE IF NOT EXISTS vitals.patients (
    patient_id           text PRIMARY KEY,
    timezone             text NOT NULL,            -- days and nights are local to the patient
    last_complete_night  date,                     -- the latest night that is closed and synced; NULL = none yet
    last_data_at         timestamptz,
    batch_id             text NOT NULL REFERENCES vitals.sync_batches (batch_id)
);

CREATE TABLE IF NOT EXISTS vitals.sources (
    patient_id    text NOT NULL,
    source_key    text NOT NULL,
    platform      text NOT NULL,                   -- apple_health, garmin_connect, oura, ...
    device_class  text NOT NULL CHECK (device_class IN ('watch', 'ring', 'band', 'strap', 'phone')),
    label         text NOT NULL,                   -- e.g. "Garmin watch"; never a serial number
    first_seen    date NOT NULL,
    last_seen     date NOT NULL,
    batch_id      text NOT NULL REFERENCES vitals.sync_batches (batch_id),
    PRIMARY KEY (patient_id, source_key)
);

-- A metric a device never offers is not evaluable for that patient; one it offers but did not deliver is missing.
CREATE TABLE IF NOT EXISTS vitals.source_offers (
    patient_id         text NOT NULL,
    source_key         text NOT NULL,
    name               text NOT NULL,              -- a series signal (kind series) or a metric (kind summary)
    kind               text NOT NULL CHECK (kind IN ('series', 'summary')),
    context            text NOT NULL CHECK (context IN ('sleep', 'rest', 'exercise', 'any')),
    median_interval_s  integer CHECK (median_interval_s > 0),   -- observed spacing of the readings; series only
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
    inferred    boolean NOT NULL DEFAULT false,    -- derived by the pipeline, not a session the device recorded
    batch_id    text NOT NULL REFERENCES vitals.sync_batches (batch_id),
    PRIMARY KEY (patient_id, kind, start_at)
);

-- Empty buckets are absent: a gap in the rows is a gap in the readings.
CREATE TABLE IF NOT EXISTS vitals.series_5min (
    patient_id    text NOT NULL,
    signal        text NOT NULL,
    bucket_start  timestamptz NOT NULL CONSTRAINT series_5min_bucket_aligned
                      CHECK (extract(epoch FROM bucket_start) = floor(extract(epoch FROM bucket_start) / 300) * 300),
    mean          double precision NOT NULL,       -- cumulative signals (steps): the count in the bucket
    min           double precision NOT NULL,
    max           double precision NOT NULL,
    n             integer NOT NULL CHECK (n > 0),  -- readings in the bucket
    covered_s     integer NOT NULL CHECK (covered_s BETWEEN 1 AND 300),
    context       text NOT NULL CHECK (context IN ('sleep', 'rest', 'exercise')),
    source_key    text NOT NULL,
    batch_id      text NOT NULL REFERENCES vitals.sync_batches (batch_id),
    PRIMARY KEY (patient_id, signal, bucket_start)
);

-- Night metrics: the main sleep, dated by the wake-up day. value NULL = offered but nothing usable that day.
CREATE TABLE IF NOT EXISTS vitals.daily_values (
    patient_id       text NOT NULL,
    metric           text NOT NULL,
    day              date NOT NULL,
    value            double precision,
    n                integer,                      -- readings behind a series value; NULL for a vendor summary
    coverage         double precision NOT NULL DEFAULT 0 CONSTRAINT daily_values_coverage_fraction
                         CHECK (coverage BETWEEN 0 AND 1),
    kind             text NOT NULL CHECK (kind IN ('series', 'summary')),
    source_key       text NOT NULL,
    baseline_median  double precision,
    baseline_scale   double precision,             -- 1.4826 * MAD, floored by the catalog's min_scale
    baseline_n       integer,                      -- days behind the baseline
    z                double precision,             -- (value - baseline_median) / baseline_scale
    batch_id         text NOT NULL REFERENCES vitals.sync_batches (batch_id),
    PRIMARY KEY (patient_id, metric, day)
);

CREATE INDEX IF NOT EXISTS daily_values_by_metric ON vitals.daily_values (metric, day, z);
