-- Run as postgres in crm. Safe to repeat for the existing restricted group.
BEGIN;
DO $$ BEGIN
  IF current_database() <> 'crm' THEN
    RAISE EXCEPTION 'Select crm before running this script';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'crm_runtime') THEN
    CREATE ROLE crm_runtime NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
  END IF;
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'crm_runtime'
             AND (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)) THEN
    RAISE EXCEPTION 'Existing runtime group has unexpected privileges; ask IT to review';
  END IF;
END $$;
GRANT CONNECT ON DATABASE crm TO crm_runtime;
GRANT USAGE ON SCHEMA public TO crm_runtime;
COMMIT;
