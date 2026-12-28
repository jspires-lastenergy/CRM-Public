-- Run as postgres in crm, then assign this custom role to a new
-- built-in login named crm_migrator through Cloud SQL Users.
BEGIN;
DO $$ BEGIN
  IF current_database() <> 'crm' THEN
    RAISE EXCEPTION 'Select crm before running this script';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'crm_schema_manager') THEN
    CREATE ROLE crm_schema_manager NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'crm_schema_manager'
             AND (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)) THEN
    RAISE EXCEPTION 'Existing migration group has unexpected privileges; ask IT to review';
  END IF;
END $$;
GRANT CONNECT ON DATABASE crm TO crm_schema_manager;
GRANT USAGE, CREATE ON SCHEMA public TO crm_schema_manager;
COMMIT;
