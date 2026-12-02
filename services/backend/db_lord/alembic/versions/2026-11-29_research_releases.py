"""Add study authority and verified research release state."""

from alembic import op

revision = "46a9b3e7cc19"
down_revision = "b9ea4c9b987a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA research")
    op.execute("""
        CREATE TABLE research.study (
            scope_id uuid NOT NULL REFERENCES telemetry.scope(id),
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            code text NOT NULL,
            PRIMARY KEY (scope_id, id),
            UNIQUE (scope_id, code)
        )
    """)
    op.execute("""
        CREATE TABLE research.study_version (
            scope_id uuid NOT NULL,
            study_id uuid NOT NULL,
            version integer NOT NULL CHECK (version > 0),
            protocol jsonb NOT NULL,
            analysis_timezone text NOT NULL,
            purpose text NOT NULL,
            retention interval NOT NULL CHECK (retention > interval '0'),
            PRIMARY KEY (scope_id, study_id, version),
            UNIQUE (scope_id, study_id, version, purpose),
            FOREIGN KEY (scope_id, study_id) REFERENCES research.study(scope_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE research.enrollment (
            scope_id uuid NOT NULL,
            study_id uuid NOT NULL,
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            subject_key uuid NOT NULL,
            participant_key uuid NOT NULL DEFAULT gen_random_uuid(),
            effective tstzrange NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
            status text NOT NULL CHECK (status IN ('active', 'completed', 'withdrawn')),
            PRIMARY KEY (scope_id, study_id, id),
            UNIQUE (scope_id, study_id, participant_key),
            FOREIGN KEY (scope_id, study_id) REFERENCES research.study(scope_id, id),
            FOREIGN KEY (scope_id, subject_key) REFERENCES telemetry.subject(scope_id, subject_key),
            CHECK (NOT isempty(effective) AND NOT lower_inf(effective)
                AND lower_inc(effective) AND NOT upper_inc(effective)),
            EXCLUDE USING gist (scope_id WITH =, study_id WITH =, subject_key WITH =, effective WITH &&)
        )
    """)
    op.execute("""
        CREATE TABLE research.cohort_version (
            scope_id uuid NOT NULL,
            study_id uuid NOT NULL,
            study_version integer NOT NULL,
            cohort_id uuid NOT NULL,
            version integer NOT NULL CHECK (version > 0),
            name text NOT NULL,
            inclusion jsonb NOT NULL,
            PRIMARY KEY (scope_id, study_id, cohort_id, version),
            FOREIGN KEY (scope_id, study_id, study_version)
                REFERENCES research.study_version(scope_id, study_id, version)
        )
    """)
    op.execute("""
        CREATE TABLE research.cohort_membership (
            scope_id uuid NOT NULL,
            study_id uuid NOT NULL,
            cohort_id uuid NOT NULL,
            cohort_version integer NOT NULL,
            enrollment_id uuid NOT NULL,
            effective tstzrange NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
            revision bigint GENERATED ALWAYS AS IDENTITY,
            assignment_reason text NOT NULL,
            study_arm text,
            PRIMARY KEY (revision),
            FOREIGN KEY (scope_id, study_id, cohort_id, cohort_version)
                REFERENCES research.cohort_version(scope_id, study_id, cohort_id, version),
            FOREIGN KEY (scope_id, study_id, enrollment_id)
                REFERENCES research.enrollment(scope_id, study_id, id),
            CHECK (NOT isempty(effective) AND NOT lower_inf(effective)
                AND lower_inc(effective) AND NOT upper_inc(effective)),
            EXCLUDE USING gist (scope_id WITH =, study_id WITH =, cohort_id WITH =, cohort_version WITH =,
                enrollment_id WITH =, effective WITH &&)
        )
    """)
    op.execute("""
        CREATE TABLE research.consent_event (
            revision bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            scope_id uuid NOT NULL,
            study_id uuid NOT NULL,
            enrollment_id uuid NOT NULL,
            purpose text NOT NULL,
            allowed boolean NOT NULL,
            effective_at timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
            actor_id uuid NOT NULL REFERENCES public.control_users(id),
            FOREIGN KEY (scope_id, study_id, enrollment_id) REFERENCES research.enrollment(scope_id, study_id, id)
        )
    """)
    op.execute("""
        CREATE INDEX consent_event_latest
        ON research.consent_event (scope_id, study_id, enrollment_id, purpose, effective_at DESC, revision DESC)
    """)
    op.execute("""
        CREATE TABLE research.access_grant (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            scope_id uuid NOT NULL,
            study_id uuid NOT NULL,
            purpose text NOT NULL,
            user_id uuid NOT NULL REFERENCES public.control_users(id),
            approved_by uuid NOT NULL REFERENCES public.control_users(id),
            validity tstzrange NOT NULL CHECK (NOT isempty(validity)),
            revoked_at timestamptz,
            FOREIGN KEY (scope_id, study_id) REFERENCES research.study(scope_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE research.linkage_approval (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            scope_id uuid NOT NULL,
            left_study_id uuid NOT NULL,
            right_study_id uuid NOT NULL,
            project_id uuid NOT NULL,
            approved_by uuid NOT NULL REFERENCES public.control_users(id),
            validity tstzrange NOT NULL CHECK (NOT isempty(validity)),
            revoked_at timestamptz,
            FOREIGN KEY (scope_id, left_study_id) REFERENCES research.study(scope_id, id),
            FOREIGN KEY (scope_id, right_study_id) REFERENCES research.study(scope_id, id),
            CHECK (left_study_id < right_study_id)
        )
    """)
    op.execute("""
        CREATE TABLE research.dataset_release (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            scope_id uuid NOT NULL,
            study_id uuid NOT NULL,
            study_version integer NOT NULL,
            purpose text NOT NULL,
            generation_id uuid NOT NULL UNIQUE,
            manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest) = 'object'),
            expected_rows bigint NOT NULL CHECK (expected_rows >= 0),
            content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
            staged_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
            verified_at timestamptz,
            published_at timestamptz,
            revoked_at timestamptz,
            expires_at timestamptz NOT NULL,
            UNIQUE (scope_id, study_id, id),
            CHECK (published_at IS NULL OR (verified_at IS NOT NULL AND verified_at <= published_at)),
            FOREIGN KEY (scope_id, study_id, study_version, purpose)
                REFERENCES research.study_version(scope_id, study_id, version, purpose)
        )
    """)
    op.execute("""
        CREATE TABLE research.release_subject (
            scope_id uuid NOT NULL,
            study_id uuid NOT NULL,
            release_id uuid NOT NULL,
            enrollment_id uuid NOT NULL,
            participant_key uuid NOT NULL DEFAULT gen_random_uuid(),
            PRIMARY KEY (release_id, enrollment_id),
            UNIQUE (release_id, participant_key),
            FOREIGN KEY (scope_id, study_id, release_id)
                REFERENCES research.dataset_release(scope_id, study_id, id),
            FOREIGN KEY (scope_id, study_id, enrollment_id)
                REFERENCES research.enrollment(scope_id, study_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE research.analysis_run (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            release_id uuid NOT NULL REFERENCES research.dataset_release(id),
            user_id uuid NOT NULL REFERENCES public.control_users(id),
            query_revision text NOT NULL,
            parameters jsonb NOT NULL,
            result_reference text,
            recorded_at timestamptz NOT NULL DEFAULT transaction_timestamp()
        )
    """)
    op.execute("""
        CREATE FUNCTION research.authorized_generation(p_release uuid, p_user uuid)
        RETURNS uuid LANGUAGE sql STABLE AS $$
            SELECT r.generation_id
            FROM research.dataset_release r
            JOIN public.control_users u ON u.id = p_user AND u.status = 'approved'
            WHERE r.id = p_release
                AND r.published_at <= statement_timestamp()
                AND r.expires_at > statement_timestamp()
                AND r.revoked_at IS NULL
                AND EXISTS (
                    SELECT 1 FROM research.access_grant g
                    WHERE (g.scope_id, g.study_id, g.purpose) = (r.scope_id, r.study_id, r.purpose)
                        AND g.user_id = p_user AND g.revoked_at IS NULL
                        AND g.validity @> statement_timestamp()
                )
                AND NOT EXISTS (
                    SELECT 1
                    FROM research.release_subject s
                    WHERE s.release_id = r.id AND NOT COALESCE((
                        SELECT c.allowed
                        FROM research.consent_event c
                        WHERE (c.scope_id, c.study_id, c.enrollment_id, c.purpose) =
                            (s.scope_id, s.study_id, s.enrollment_id, r.purpose)
                            AND c.effective_at <= statement_timestamp()
                            AND c.recorded_at <= statement_timestamp()
                        ORDER BY c.effective_at DESC, c.revision DESC LIMIT 1
                    ), false)
                )
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION research.authorized_generation(uuid, uuid) FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP FUNCTION research.authorized_generation(uuid, uuid)")
    for table in (
        "analysis_run",
        "release_subject",
        "dataset_release",
        "linkage_approval",
        "access_grant",
        "consent_event",
        "cohort_membership",
        "cohort_version",
        "enrollment",
        "study_version",
        "study",
    ):
        op.execute(f"DROP TABLE research.{table}")
    op.execute("DROP SCHEMA research")
