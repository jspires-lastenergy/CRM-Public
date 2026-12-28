-- The migration job runs these statements itself after every migration (backend/crm/db_grants.py). By hand: only when a
-- release script asks (an image from before December 11, 2026). Run as crm_migrator in crm.
BEGIN;
DO $$ BEGIN
  IF current_database() <> 'crm' OR current_user <> 'crm_migrator' THEN
    RAISE EXCEPTION 'Connect as crm_migrator to crm';
  END IF;
  IF to_regclass('public.django_migrations') IS NULL THEN
    RAISE EXCEPTION 'Run Django migrations before finalizing grants';
  END IF;
END $$;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO crm_runtime;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO crm_runtime;
REVOKE ALL ON TABLE public.django_migrations FROM crm_runtime;
COMMIT;
