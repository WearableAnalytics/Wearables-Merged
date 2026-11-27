"""Add scoped telemetry identity and versioned metric metadata."""

from alembic import op

revision = "f89ae5545f7a"
down_revision = "a8e3b9d47f20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA telemetry")
    op.create_unique_constraint("uq_cases_id_patient", "cases", ["id", "patient_id"])
    op.execute("""
        CREATE TABLE telemetry.scope (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            code text NOT NULL UNIQUE CHECK (code <> '')
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.dataset (
            scope_id uuid NOT NULL REFERENCES telemetry.scope(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            code text NOT NULL CHECK (code <> ''),
            PRIMARY KEY (scope_id, id),
            UNIQUE (scope_id, code)
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.bucket_alias (
            scope_id uuid NOT NULL,
            alias text NOT NULL CHECK (alias <> ''),
            dataset_id uuid NOT NULL,
            PRIMARY KEY (scope_id, alias),
            FOREIGN KEY (scope_id, dataset_id) REFERENCES telemetry.dataset(scope_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.subject (
            scope_id uuid NOT NULL REFERENCES telemetry.scope(id),
            subject_key uuid NOT NULL DEFAULT gen_random_uuid(),
            patient_id uuid NOT NULL REFERENCES public.patients(id) ON DELETE CASCADE,
            PRIMARY KEY (scope_id, subject_key),
            UNIQUE (scope_id, patient_id),
            UNIQUE (scope_id, subject_key, patient_id)
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.case_identity (
            scope_id uuid NOT NULL,
            case_key uuid NOT NULL DEFAULT gen_random_uuid(),
            subject_key uuid NOT NULL,
            case_id uuid NOT NULL,
            patient_id uuid NOT NULL,
            PRIMARY KEY (scope_id, case_key),
            FOREIGN KEY (scope_id, subject_key, patient_id)
                REFERENCES telemetry.subject(scope_id, subject_key, patient_id) ON DELETE CASCADE,
            FOREIGN KEY (case_id, patient_id) REFERENCES public.cases(id, patient_id) ON DELETE CASCADE,
            UNIQUE (scope_id, subject_key, case_key),
            UNIQUE (scope_id, case_id)
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.identity_alias (
            scope_id uuid NOT NULL,
            authority text NOT NULL CHECK (authority <> ''),
            alias text NOT NULL CHECK (alias <> ''),
            subject_key uuid NOT NULL,
            case_key uuid,
            PRIMARY KEY (scope_id, authority, alias),
            FOREIGN KEY (scope_id, subject_key)
                REFERENCES telemetry.subject(scope_id, subject_key) ON DELETE CASCADE,
            FOREIGN KEY (scope_id, subject_key, case_key)
                REFERENCES telemetry.case_identity(scope_id, subject_key, case_key) ON DELETE CASCADE
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.metric (
            id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            code text NOT NULL UNIQUE CHECK (code <> '')
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.metric_version (
            metric_id integer NOT NULL REFERENCES telemetry.metric(id),
            version integer NOT NULL CHECK (version > 0),
            coding_system text,
            coding_code text,
            value_kind text NOT NULL CHECK (value_kind IN ('numeric', 'boolean', 'text', 'coded')),
            temporal_kind text NOT NULL CHECK (temporal_kind IN ('instant', 'interval', 'unknown')),
            canonical_unit text,
            decimal_places smallint CHECK (decimal_places >= 0),
            permitted_aggregations text[] NOT NULL DEFAULT '{}',
            validity tstzrange NOT NULL CHECK (NOT isempty(validity)),
            PRIMARY KEY (metric_id, version),
            EXCLUDE USING gist (metric_id WITH =, validity WITH &&),
            CHECK ((coding_system IS NULL) = (coding_code IS NULL))
        )
    """)
    op.execute("""
        CREATE TABLE telemetry.source_metric_mapping (
            scope_id uuid NOT NULL REFERENCES telemetry.scope(id),
            provider text NOT NULL,
            source_metric text NOT NULL,
            source_unit text NOT NULL,
            input_schema text NOT NULL,
            mapping_version text NOT NULL,
            metric_id integer NOT NULL,
            metric_version integer NOT NULL,
            scale numeric NOT NULL DEFAULT 1 CHECK (scale <> 0),
            shift numeric NOT NULL DEFAULT 0,
            validity tstzrange NOT NULL CHECK (NOT isempty(validity)),
            PRIMARY KEY (scope_id, provider, source_metric, source_unit, input_schema, mapping_version, validity),
            EXCLUDE USING gist (scope_id WITH =, provider WITH =, source_metric WITH =,
                source_unit WITH =, input_schema WITH =, mapping_version WITH =, validity WITH &&),
            FOREIGN KEY (metric_id, metric_version) REFERENCES telemetry.metric_version(metric_id, version)
        )
    """)


def downgrade() -> None:
    for table in (
        "source_metric_mapping",
        "metric_version",
        "metric",
        "identity_alias",
        "case_identity",
        "subject",
        "bucket_alias",
        "dataset",
        "scope",
    ):
        op.execute(f"DROP TABLE telemetry.{table}")
    op.execute("DROP SCHEMA telemetry")
    op.drop_constraint("uq_cases_id_patient", "cases", type_="unique")
