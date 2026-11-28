CREATE TABLE IF NOT EXISTS telemetry.dashboard_grant (
    user_id uuid NOT NULL REFERENCES public.control_users(id),
    scope_id uuid NOT NULL,
    subject_key uuid NOT NULL,
    granted_by uuid NOT NULL REFERENCES public.control_users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz,
    revoked_at timestamptz,
    PRIMARY KEY (user_id, scope_id, subject_key),
    FOREIGN KEY (scope_id, subject_key)
        REFERENCES telemetry.subject(scope_id, subject_key) ON DELETE CASCADE,
    CHECK (expires_at IS NULL OR expires_at > created_at)
);
