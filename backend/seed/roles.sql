-- Read-only role for the agent. Run as a database owner/superuser.
-- Change the password and the database name before using this outside local dev.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_ro') THEN
    CREATE ROLE agent_ro LOGIN PASSWORD 'agent_ro_password';
  ELSE
    ALTER ROLE agent_ro WITH LOGIN PASSWORD 'agent_ro_password';
  END IF;
END
$$;

-- Local Docker database is named "shop". Change this line if your database has another name.
GRANT CONNECT ON DATABASE shop TO agent_ro;
GRANT USAGE ON SCHEMA public TO agent_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO agent_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO agent_ro;

ALTER ROLE agent_ro SET statement_timeout = '5s';
ALTER ROLE agent_ro SET default_transaction_read_only = on;
ALTER ROLE agent_ro SET idle_in_transaction_session_timeout = '10s';

-- Make sure the role cannot create objects in public.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM agent_ro;
REVOKE USAGE ON SCHEMA app_meta FROM agent_ro;
