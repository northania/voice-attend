BEGIN;

CREATE ROLE voiceattend_backend NOLOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE SCHEMA voiceattend;
REVOKE ALL ON SCHEMA voiceattend FROM PUBLIC, anon, authenticated, service_role;
GRANT USAGE ON SCHEMA voiceattend TO voiceattend_backend;

CREATE TABLE voiceattend.schema_migrations (
    version text PRIMARY KEY CHECK (version ~ '^[0-9]{14}$'),
    name text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE voiceattend.students (
    id uuid PRIMARY KEY,
    nim text NOT NULL UNIQUE CHECK (nim COLLATE "C" ~ '^[0-9]{10}$'),
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 60
        AND name !~ '^[[:space:]]|[[:space:]]$'),
    registered_at timestamptz NOT NULL CHECK (isfinite(registered_at)),
    consent_at timestamptz NOT NULL CHECK (isfinite(consent_at) AND consent_at <= registered_at),
    consent_version text NOT NULL CHECK (consent_version ~ '[^[:space:]]'),
    consent_text text NOT NULL CHECK (consent_text ~ '[^[:space:]]')
);

CREATE TABLE voiceattend.voice_profiles (
    student_id uuid PRIMARY KEY REFERENCES voiceattend.students (id) ON DELETE RESTRICT,
    embedding real[] NOT NULL,
    model_revision text NOT NULL CHECK (model_revision ~ '[^[:space:]]'),
    pipeline_version text NOT NULL CHECK (pipeline_version ~ '[^[:space:]]'),
    created_at timestamptz NOT NULL CHECK (isfinite(created_at)),
    CONSTRAINT voice_profiles_embedding_valid CHECK ((
        array_ndims(embedding) = 1
        AND array_lower(embedding, 1) = 1
        AND cardinality(embedding) = 192
        AND '-Infinity'::real < ALL (embedding)
        AND 'Infinity'::real > ALL (embedding)
    ) IS TRUE)
);

CREATE TABLE voiceattend.admin_sessions (
    id uuid PRIMARY KEY,
    token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
    created_at timestamptz NOT NULL CHECK (isfinite(created_at)),
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at) AND expires_at > created_at),
    revoked_at timestamptz CHECK (isfinite(revoked_at) AND revoked_at >= created_at)
);

CREATE TABLE voiceattend.api_operations (
    id uuid PRIMARY KEY,
    scope text NOT NULL CHECK (scope ~ '[^[:space:]]'),
    key uuid NOT NULL,
    request_hash bytea NOT NULL CHECK (octet_length(request_hash) = 32),
    state text NOT NULL CHECK (state IN ('running', 'retryable', 'done')),
    lease_until timestamptz CHECK (isfinite(lease_until) AND lease_until > created_at),
    fence bigint NOT NULL CHECK (fence > 0),
    http_status smallint CHECK (http_status BETWEEN 100 AND 599),
    response_body jsonb CHECK (jsonb_typeof(response_body) = 'object'),
    created_at timestamptz NOT NULL CHECK (isfinite(created_at)),
    expires_at timestamptz NOT NULL CHECK (expires_at = created_at + interval '24 hours'),
    cleanup_pending boolean NOT NULL,
    cleanup_keys text[] NOT NULL DEFAULT '{}'::text[],
    CONSTRAINT api_operations_scope_key_unique UNIQUE (scope, key),
    CONSTRAINT api_operations_lease_state CHECK ((state = 'running') = (lease_until IS NOT NULL)),
    CONSTRAINT api_operations_response_state CHECK (
        ((http_status IS NULL) = (response_body IS NULL))
        AND (state = 'done' OR http_status IS NULL)
    )
);

CREATE TABLE voiceattend.enrollment_recordings (
    student_id uuid NOT NULL REFERENCES voiceattend.students (id) ON DELETE RESTRICT,
    slot smallint NOT NULL CHECK (slot BETWEEN 1 AND 3),
    operation_id uuid NOT NULL REFERENCES voiceattend.api_operations (id) ON DELETE RESTRICT,
    object_key text NOT NULL UNIQUE CHECK (object_key ~ '[^[:space:]]'),
    media_type text NOT NULL CHECK (media_type ~ '[^[:space:]]'),
    byte_size integer NOT NULL CHECK (byte_size > 0),
    duration_ms integer NOT NULL CHECK (duration_ms BETWEEN 2000 AND 30000),
    sha256 text NOT NULL CHECK (sha256 COLLATE "C" ~ '^[0-9a-fA-F]{64}$'),
    created_at timestamptz NOT NULL CHECK (isfinite(created_at)),
    PRIMARY KEY (student_id, slot)
);

CREATE TABLE voiceattend.sessions (
    id uuid PRIMARY KEY,
    meeting_number integer NOT NULL CHECK (meeting_number > 0),
    session_date date NOT NULL,
    starts_at timestamptz NOT NULL CHECK (isfinite(starts_at)),
    ends_at timestamptz NOT NULL CHECK (isfinite(ends_at)),
    closed_at timestamptz,
    closed_by uuid REFERENCES voiceattend.admin_sessions (id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL CHECK (isfinite(created_at)),
    CONSTRAINT sessions_date_meeting_unique UNIQUE (session_date, meeting_number),
    CONSTRAINT sessions_time_order CHECK (created_at < starts_at AND starts_at < ends_at),
    CONSTRAINT sessions_wib_date CHECK (
        session_date = (starts_at AT TIME ZONE 'Asia/Jakarta')::date
        AND session_date = (ends_at AT TIME ZONE 'Asia/Jakarta')::date
    ),
    CONSTRAINT sessions_manual_close CHECK (
        ((closed_at IS NULL) = (closed_by IS NULL))
        AND (closed_at IS NULL OR (starts_at <= closed_at AND closed_at < ends_at))
    )
);

CREATE TABLE voiceattend.verification_attempts (
    id uuid PRIMARY KEY,
    operation_id uuid NOT NULL UNIQUE REFERENCES voiceattend.api_operations (id) ON DELETE RESTRICT,
    session_id uuid NOT NULL REFERENCES voiceattend.sessions (id) ON DELETE RESTRICT,
    student_id uuid NOT NULL REFERENCES voiceattend.students (id) ON DELETE RESTRICT,
    submitted_at timestamptz NOT NULL CHECK (isfinite(submitted_at)),
    finished_at timestamptz CHECK (isfinite(finished_at) AND submitted_at <= finished_at),
    state text NOT NULL CHECK (state IN ('pending', 'quality_rejected', 'decided', 'failed')),
    quality_passed boolean,
    model_result text CHECK (model_result IN ('HADIR', 'ULANGI', 'TOLAK')),
    claim_score double precision CHECK (
        claim_score > '-Infinity'::double precision AND claim_score < 'Infinity'::double precision
    ),
    margin double precision CHECK (
        margin > '-Infinity'::double precision AND margin < 'Infinity'::double precision
    ),
    reason_code text CHECK (reason_code ~ '[^[:space:]]'),
    duration_ms integer CHECK (duration_ms >= 0),
    CONSTRAINT verification_attempts_state_fields CHECK (
        CASE state
            WHEN 'pending' THEN finished_at IS NULL AND model_result IS NULL
            WHEN 'quality_rejected' THEN finished_at IS NOT NULL
                AND quality_passed IS FALSE AND model_result IS NULL
            WHEN 'decided' THEN finished_at IS NOT NULL
                AND quality_passed IS TRUE AND model_result IS NOT NULL
            WHEN 'failed' THEN finished_at IS NOT NULL
                AND reason_code IS NOT NULL AND model_result IS NULL
            ELSE false
        END
        AND (state = 'decided' OR (claim_score IS NULL AND margin IS NULL))
    )
);

CREATE TABLE voiceattend.attendance (
    session_id uuid NOT NULL REFERENCES voiceattend.sessions (id) ON DELETE RESTRICT,
    student_id uuid NOT NULL REFERENCES voiceattend.students (id) ON DELETE RESTRICT,
    status text NOT NULL CHECK (status IN ('HADIR', 'TIDAK_HADIR')),
    source text NOT NULL CHECK (source IN ('voice', 'manual')),
    recorded_at timestamptz NOT NULL CHECK (isfinite(recorded_at)),
    updated_at timestamptz NOT NULL CHECK (isfinite(updated_at) AND updated_at >= recorded_at),
    PRIMARY KEY (session_id, student_id),
    CONSTRAINT attendance_voice_present CHECK (source <> 'voice' OR status = 'HADIR')
);

CREATE TABLE voiceattend.attendance_corrections (
    id uuid PRIMARY KEY,
    session_id uuid NOT NULL,
    student_id uuid NOT NULL,
    admin_session_id uuid NOT NULL REFERENCES voiceattend.admin_sessions (id) ON DELETE RESTRICT,
    previous_status text CHECK (previous_status IN ('HADIR', 'TIDAK_HADIR')),
    new_status text NOT NULL CHECK (new_status IN ('HADIR', 'TIDAK_HADIR')),
    reason text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 500
        AND reason !~ '^[[:space:]]|[[:space:]]$'),
    created_at timestamptz NOT NULL CHECK (isfinite(created_at)),
    FOREIGN KEY (session_id, student_id)
        REFERENCES voiceattend.attendance (session_id, student_id) ON DELETE RESTRICT
);

CREATE INDEX students_registered_at_id_idx ON voiceattend.students (registered_at, id);
CREATE INDEX sessions_starts_at_idx ON voiceattend.sessions (starts_at);
CREATE INDEX sessions_ends_at_idx ON voiceattend.sessions (ends_at);
CREATE INDEX enrollment_recordings_operation_idx ON voiceattend.enrollment_recordings (operation_id);
CREATE INDEX verification_attempts_session_student_time_idx
    ON voiceattend.verification_attempts (session_id, student_id, submitted_at DESC);
CREATE INDEX attendance_corrections_session_student_time_idx
    ON voiceattend.attendance_corrections (session_id, student_id, created_at DESC);
CREATE INDEX admin_sessions_expiry_idx ON voiceattend.admin_sessions (expires_at);
CREATE INDEX api_operations_running_lease_idx ON voiceattend.api_operations (lease_until)
    WHERE state = 'running';
CREATE INDEX api_operations_cleanup_pending_idx ON voiceattend.api_operations (created_at)
    WHERE cleanup_pending;

-- Verify the complete enrollment at transaction end, after its dependent rows are inserted.
CREATE FUNCTION voiceattend.check_enrollment_complete() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM voiceattend.voice_profiles WHERE student_id = NEW.id
    ) OR (
        SELECT count(*) FROM voiceattend.enrollment_recordings WHERE student_id = NEW.id
    ) <> 3 THEN
        RAISE EXCEPTION 'Enrollment requires a voice profile and three recordings'
            USING ERRCODE = '23514', CONSTRAINT = 'students_complete_enrollment';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER students_complete_enrollment
AFTER INSERT ON voiceattend.students
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION voiceattend.check_enrollment_complete();

CREATE FUNCTION voiceattend.keep_session_closure() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog
AS $$
BEGIN
    IF OLD.closed_at IS NOT NULL AND (
        NEW.closed_at IS DISTINCT FROM OLD.closed_at
        OR NEW.closed_by IS DISTINCT FROM OLD.closed_by
    ) THEN
        RAISE EXCEPTION 'A closed session cannot be reopened or reclosed'
            USING ERRCODE = '23514', CONSTRAINT = 'sessions_closure_is_final';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER sessions_closure_is_final
BEFORE UPDATE OF closed_at, closed_by ON voiceattend.sessions
FOR EACH ROW EXECUTE FUNCTION voiceattend.keep_session_closure();

REVOKE ALL ON ALL TABLES IN SCHEMA voiceattend FROM PUBLIC, anon, authenticated, service_role;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA voiceattend FROM PUBLIC, anon, authenticated, service_role;

-- The migration ledger remains owner-only. Domain tables also use RLS.
DO $$
DECLARE
    table_name text;
BEGIN
    FOREACH table_name IN ARRAY ARRAY[
        'students', 'voice_profiles', 'enrollment_recordings', 'sessions',
        'verification_attempts', 'attendance', 'attendance_corrections',
        'admin_sessions', 'api_operations'
    ] LOOP
        EXECUTE format('ALTER TABLE voiceattend.%I ENABLE ROW LEVEL SECURITY', table_name);
        EXECUTE format('ALTER TABLE voiceattend.%I FORCE ROW LEVEL SECURITY', table_name);
        EXECUTE format(
            'CREATE POLICY backend_access ON voiceattend.%I TO voiceattend_backend USING (true) WITH CHECK (true)',
            table_name
        );
        EXECUTE format('GRANT SELECT, INSERT ON voiceattend.%I TO voiceattend_backend', table_name);
    END LOOP;
END;
$$;

GRANT UPDATE (closed_at, closed_by) ON voiceattend.sessions TO voiceattend_backend;
GRANT UPDATE (finished_at, state, quality_passed, model_result, claim_score, margin, reason_code, duration_ms)
    ON voiceattend.verification_attempts TO voiceattend_backend;
GRANT UPDATE (status, source, updated_at) ON voiceattend.attendance TO voiceattend_backend;
GRANT UPDATE (revoked_at) ON voiceattend.admin_sessions TO voiceattend_backend;
GRANT UPDATE (state, lease_until, fence, http_status, response_body, cleanup_pending, cleanup_keys),
    DELETE ON voiceattend.api_operations TO voiceattend_backend;
GRANT EXECUTE ON FUNCTION voiceattend.check_enrollment_complete(),
    voiceattend.keep_session_closure() TO voiceattend_backend;

INSERT INTO voiceattend.schema_migrations (version, name)
VALUES ('20261203000100', 'initial_voiceattend');

COMMIT;
