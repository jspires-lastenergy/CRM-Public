"""Verify actual migrations + runtime CRUD/DDL separation on disposable PostgreSQL 17."""
from pathlib import Path
import subprocess
import sys
import time
import uuid


def main():
    image = sys.argv[1] if len(sys.argv) > 1 else 'crm-cloudrun:local'
    suffix = uuid.uuid4().hex[:12]
    network, database = 'crm-permissions-net-' + suffix, 'crm-permissions-db-' + suffix
    password = 'disposable-local-database-check'
    root = Path(__file__).resolve().parents[1]

    def run(args, **kwargs):
        return subprocess.run(args, check=True, capture_output=True, text=True, **kwargs)

    def sql_file(name, user):
        run(['docker', 'exec', '-i', database, 'psql', '--set=ON_ERROR_STOP=1', '--username=' + user,
             '--dbname=crm'], input=(root / 'deploy/gcp/sql' / name).read_text(encoding='utf-8'))

    def app(user, args):
        command = ['docker', 'run', '--rm', '--network', network]
        for key, value in {'APP_ENV': 'test', 'DEV_LOGIN_ENABLED': 'false',
                           'DJANGO_SECRET_KEY': 'disposable-check-not-live', 'POSTGRES_DB': 'crm',
                           'POSTGRES_USER': user, 'POSTGRES_PASSWORD': password, 'DB_HOST': 'database',
                           'DB_PORT': '5432', 'REPORT_EMAIL_ENABLED': 'false'}.items():
            command += ['--env', f'{key}={value}']
        return run(command + [image, *args])

    try:
        run(['docker', 'network', 'create', '--internal', network])
        run(['docker', 'run', '--detach', '--name', database, '--network', network, '--network-alias', 'database',
             '--env', 'POSTGRES_DB=crm', '--env', 'POSTGRES_PASSWORD=' + password, 'postgres:17-alpine'])
        for _ in range(100):
            # The entrypoint's temporary initialization server accepts Unix-socket
            # connections before POSTGRES_DB exists. TCP starts only afterward.
            if subprocess.run(['docker', 'exec', '--env', 'PGPASSWORD=' + password, database,
                               'psql', '-h', '127.0.0.1', '-U', 'postgres', '-d', 'crm',
                               '--set=ON_ERROR_STOP=1', '-c', 'SELECT 1'], capture_output=True).returncode == 0:
                break
            time.sleep(0.2)
        else:
            raise AssertionError('Disposable PostgreSQL did not start')
        sql_file('00-runtime-role.sql', 'postgres')
        sql_file('01-migration-role.sql', 'postgres')
        # Model Cloud SQL built-in logins assigned ONLY their custom database role.
        run(['docker', 'exec', '-i', database, 'psql', '--set=ON_ERROR_STOP=1', '-U', 'postgres', '-d', 'crm'], input=f"""
CREATE ROLE crm_app LOGIN PASSWORD '{password}' NOCREATEDB NOCREATEROLE;
CREATE ROLE crm_migrator LOGIN PASSWORD '{password}' NOCREATEDB NOCREATEROLE;
GRANT crm_runtime TO crm_app;
GRANT crm_schema_manager TO crm_migrator;
""")
        sql_file('02-default-grants.sql', 'crm_migrator')
        app('crm_migrator', ['python', 'manage.py', 'migrate', '--noinput'])
        sql_file('03-finalize-grants.sql', 'crm_migrator')
        app('crm_app', ['python', '-c', """
import os
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
import django
django.setup()
from django.db import connection, transaction, ProgrammingError
from identity.models import User
u=User.objects.create_user('permission-check', email='check@example.invalid', approved=True)
User.objects.filter(pk=u.pk).update(first_name='Updated')
assert User.objects.get(pk=u.pk).first_name == 'Updated'
User.objects.filter(pk=u.pk).delete()
for statement in ['CREATE TABLE public.must_not_create (id integer)', 'SELECT * FROM public.django_migrations']:
    try:
        with transaction.atomic():
            with connection.cursor() as c: c.execute(statement)
    except ProgrammingError as error:
        assert error.__cause__.sqlstate == '42501'
    else: raise AssertionError('Unexpected runtime privilege: '+statement)
"""])
        print('Cloud Run database check passed: restricted migrator applied all migrations; runtime CRUD works; runtime DDL and migration-history access denied.')
    except subprocess.CalledProcessError as error:
        # These subprocesses use disposable credentials only, never company secrets.
        print(error.stderr or error.stdout, file=sys.stderr)
        raise
    finally:
        subprocess.run(['docker', 'rm', '--force', database], capture_output=True)
        subprocess.run(['docker', 'network', 'rm', network], capture_output=True)


if __name__ == '__main__':
    main()
