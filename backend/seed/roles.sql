-- Read-only role for the agent. Run as a database owner/superuser.
-- seed.py replaces __AGENT_RO_PASSWORD__ with AGENT_RO_PASSWORD
-- (local default: agent_ro_password). Use a strong password outside local dev.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_ro') THEN
    CREATE ROLE agent_ro LOGIN PASSWORD '__AGENT_RO_PASSWORD__';
  ELSE
    ALTER ROLE agent_ro WITH LOGIN PASSWORD '__AGENT_RO_PASSWORD__';
  END IF;
END
$$;

-- Grant CONNECT on the current database (shop locally, neondb on Neon).
DO $$
BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO agent_ro', current_database());
END
$$;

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
