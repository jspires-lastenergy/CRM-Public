-- Run while signed in as crm_migrator in crm, before migrations.
-- Defaults apply to objects created by this login, not by postgres or another owner.
BEGIN;
DO $$ BEGIN
  IF current_database() <> 'crm' OR current_user <> 'crm_migrator' THEN
    RAISE EXCEPTION 'Connect as crm_migrator to crm';
  END IF;
END $$;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO crm_runtime;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO crm_runtime;
COMMIT;
