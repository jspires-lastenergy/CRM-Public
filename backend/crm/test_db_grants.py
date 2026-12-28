import io
from unittest import mock
from django.db import connection
from django.test import TestCase
from . import db_grants

ROLE = 'crm_test_runtime_grants'


class FinalizeGrantsTests(TestCase):
    """The migration job's permission step (deploy/gcp/sql/03-finalize-grants.sql), against a real PostgreSQL role (created and dropped with the test's transaction)."""

    def setUp(self):
        with connection.cursor() as cursor:
            cursor.execute(f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{ROLE}') THEN CREATE ROLE {ROLE} NOLOGIN; END IF; END $$")
            cursor.execute('SELECT current_user, current_database()')
            self.user, self.database = cursor.fetchone()

    def can(self, table, privilege):
        with connection.cursor() as cursor:
            cursor.execute('SELECT has_table_privilege(%s, %s, %s)', [ROLE, table, privilege])
            return cursor.fetchone()[0]

    def test_other_logins_change_nothing(self):
        with mock.patch.multiple(db_grants, RUNTIME=ROLE):
            self.assertFalse(db_grants.finalize_grants())
        self.assertFalse(self.can('crm_organization', 'SELECT'))

    def test_migration_login_grants_tables_but_not_migration_history(self):
        out = io.StringIO()
        with mock.patch.multiple(db_grants, MIGRATOR=self.user, DATABASE=self.database, RUNTIME=ROLE):
            self.assertTrue(db_grants.finalize_grants(stdout=out))
        for privilege in ['SELECT', 'INSERT', 'UPDATE', 'DELETE']:
            self.assertTrue(self.can('crm_organization', privilege), privilege)
        self.assertFalse(self.can('django_migrations', 'SELECT'))
        self.assertIn(ROLE, out.getvalue())

    def test_the_migrate_command_runs_it(self):
        from django.core.management import call_command
        out = io.StringIO()
        with mock.patch.multiple(db_grants, MIGRATOR=self.user, DATABASE=self.database, RUNTIME=ROLE):
            call_command('migrate', '--noinput', stdout=out)
        self.assertEqual(out.getvalue().count('Database permissions finalized'), 1)
        self.assertTrue(self.can('crm_organization', 'SELECT'))

    def test_migration_login_on_the_wrong_database_fails_the_migration(self):
        with mock.patch.multiple(db_grants, MIGRATOR=self.user, DATABASE='some_other_db', RUNTIME=ROLE):
            with self.assertRaises(RuntimeError):
                db_grants.finalize_grants()
        self.assertFalse(self.can('crm_organization', 'SELECT'))
