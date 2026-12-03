-- Run manually as the migration owner after version 20261203000100.
-- Replace the placeholder only in your private SQL Editor session.
BEGIN;

DO $$
DECLARE
    login_password constant text := '<GANTI_DENGAN_PASSWORD_KUAT>';
BEGIN
    IF login_password !~ '^[A-Za-z0-9_-]{32,}$' THEN
        RAISE EXCEPTION 'Use a randomly generated password of at least 32 URL-safe characters';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'voiceattend_app') THEN
        RAISE EXCEPTION 'voiceattend_app already exists';
    END IF;

    EXECUTE format(
        'CREATE ROLE voiceattend_app LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD %L',
        login_password
    );
END;
$$;

GRANT voiceattend_backend TO voiceattend_app;

-- Readiness only needs to check whether a required version is present.
GRANT SELECT (version) ON voiceattend.schema_migrations TO voiceattend_app;

COMMIT;
