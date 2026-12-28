"""deploy/gcp/sql/03-finalize-grants.sql, run by the migration job itself after every successful migration.

Cloud Run's migration job signs in as crm_migrator, the login the SQL file requires, so the release scripts no
longer pause for it. Anywhere else (local development, tests, the website's own login) this does nothing. If a grant
fails, migrate fails, the job fails, and the release scripts stop before deploying the website.
"""
from django.db import connections, transaction

DATABASE, MIGRATOR, RUNTIME = 'crm', 'crm_migrator', 'crm_runtime'


def finalize_grants(using='default', stdout=None, **kwargs):
    connection = connections[using]
    if connection.vendor != 'postgresql':
        return False
    with connection.cursor() as cursor:
        cursor.execute('SELECT current_user, current_database()')
        user, database = cursor.fetchone()
    if user != MIGRATOR:
        return False
    if database != DATABASE:
        raise RuntimeError(f'{MIGRATOR} is connected to {database}, not {DATABASE}: permissions were not finalized.')
    quoted = connection.ops.quote_name(RUNTIME)
    with transaction.atomic(using=using), connection.cursor() as cursor:
        cursor.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {quoted}')
        cursor.execute(f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {quoted}')
        cursor.execute(f'REVOKE ALL ON TABLE public.django_migrations FROM {quoted}')
    if stdout:
        stdout.write(f'Database permissions finalized for {RUNTIME}.')
    return True
