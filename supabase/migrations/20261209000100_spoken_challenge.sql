BEGIN;

CREATE TABLE voiceattend.spoken_challenges (
    id uuid PRIMARY KEY,
    student_id uuid NOT NULL REFERENCES voiceattend.students (id) ON DELETE RESTRICT,
    session_id uuid NOT NULL REFERENCES voiceattend.sessions (id) ON DELETE RESTRICT,
    issued_at timestamptz NOT NULL CHECK (isfinite(issued_at)),
    expires_at timestamptz NOT NULL CHECK (
        issued_at < expires_at AND expires_at <= issued_at + interval '2 minutes'
    ),
    state text NOT NULL CHECK (state IN ('issued', 'superseded', 'claimed')),
    issue_operation_id uuid NOT NULL UNIQUE REFERENCES voiceattend.api_operations (id) ON DELETE RESTRICT,
    claimed_operation_id uuid UNIQUE REFERENCES voiceattend.api_operations (id) ON DELETE RESTRICT,
    code_envelope bytea CHECK (octet_length(code_envelope) = 35),
    CHECK ((state = 'claimed') = (claimed_operation_id IS NOT NULL)),
    UNIQUE (id, claimed_operation_id, session_id, student_id)
);

CREATE UNIQUE INDEX spoken_challenges_issued_pair_idx
    ON voiceattend.spoken_challenges (session_id, student_id) WHERE state = 'issued';
CREATE INDEX spoken_challenges_live_envelope_idx
    ON voiceattend.spoken_challenges (expires_at) WHERE code_envelope IS NOT NULL;

ALTER TABLE voiceattend.spoken_challenges ENABLE ROW LEVEL SECURITY;
ALTER TABLE voiceattend.spoken_challenges FORCE ROW LEVEL SECURITY;
CREATE POLICY backend_access ON voiceattend.spoken_challenges TO voiceattend_backend
    USING (true) WITH CHECK (true);
REVOKE ALL ON voiceattend.spoken_challenges FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT ON voiceattend.spoken_challenges TO voiceattend_backend;
GRANT UPDATE (state, claimed_operation_id, code_envelope) ON voiceattend.spoken_challenges TO voiceattend_backend;

ALTER TABLE voiceattend.verification_attempts
    ADD COLUMN challenge_id uuid UNIQUE,
    ADD COLUMN code_check text CHECK (code_check IN ('not_run', 'matched', 'mismatch', 'unreadable')),
    ADD COLUMN stt_pipeline text CHECK (stt_pipeline ~ '[^[:space:]]'),
    ADD CONSTRAINT verification_attempts_challenge_claim_fk
        FOREIGN KEY (challenge_id, operation_id, session_id, student_id)
        REFERENCES voiceattend.spoken_challenges (id, claimed_operation_id, session_id, student_id),
    ADD CONSTRAINT verification_attempts_code_fields CHECK (
        CASE WHEN challenge_id IS NULL THEN code_check IS NULL AND stt_pipeline IS NULL
        ELSE code_check IS NOT NULL AND stt_pipeline IS NOT NULL AND
            CASE state
                WHEN 'decided' THEN code_check = 'matched'
                WHEN 'challenge_rejected' THEN code_check IN ('mismatch', 'unreadable')
                WHEN 'failed' THEN code_check = 'not_run' OR (code_check = 'matched' AND quality_passed IS TRUE)
                ELSE code_check = 'not_run'
            END
        END
    ),
    DROP CONSTRAINT verification_attempts_state_check,
    ADD CONSTRAINT verification_attempts_state_check CHECK (
        state IN ('pending', 'quality_rejected', 'challenge_rejected', 'decided', 'failed')
    ),
    DROP CONSTRAINT verification_attempts_state_fields,
    ADD CONSTRAINT verification_attempts_state_fields CHECK (
        CASE state
            WHEN 'pending' THEN finished_at IS NULL AND model_result IS NULL
            WHEN 'quality_rejected' THEN finished_at IS NOT NULL
                AND quality_passed IS FALSE AND model_result IS NULL
            WHEN 'challenge_rejected' THEN finished_at IS NOT NULL AND challenge_id IS NOT NULL
                AND quality_passed IS TRUE AND model_result IS NULL AND reason_code IS NOT NULL
            WHEN 'decided' THEN finished_at IS NOT NULL
                AND quality_passed IS TRUE AND model_result IS NOT NULL
            WHEN 'failed' THEN finished_at IS NOT NULL
                AND reason_code IS NOT NULL AND model_result IS NULL
            ELSE false
        END
        AND (state = 'decided' OR (claim_score IS NULL AND margin IS NULL))
    );

GRANT UPDATE (code_check) ON voiceattend.verification_attempts TO voiceattend_backend;

INSERT INTO voiceattend.schema_migrations (version, name)
VALUES ('20261209000100', 'spoken_challenge');

COMMIT;
