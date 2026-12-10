CREATE TABLE private.login_attempts (
    key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT pg_catalog.statement_timestamp()
);

CREATE INDEX login_attempts_key_created_at_idx
    ON private.login_attempts (key, created_at);

CREATE INDEX login_attempts_created_at_idx
    ON private.login_attempts (created_at);

CREATE FUNCTION private.register_login_failure(key text)
RETURNS void
LANGUAGE sql
SECURITY DEFINER
SET search_path = ''
AS $$
    DELETE FROM private.login_attempts
    WHERE created_at < pg_catalog.statement_timestamp() - interval '1 day';

    INSERT INTO private.login_attempts (key) VALUES ($1);
$$;

CREATE FUNCTION private.login_blocked(key text, "max" integer, "window" interval)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
    SELECT count(*) >= $2
    FROM (
        SELECT 1
        FROM private.login_attempts AS attempt
        WHERE attempt.key = $1
          AND attempt.created_at > pg_catalog.statement_timestamp() - $3
        LIMIT $2
    ) AS recent;
$$;

REVOKE ALL ON TABLE private.login_attempts FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION private.register_login_failure(text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION private.login_blocked(text, integer, interval) FROM PUBLIC, anon, authenticated;
