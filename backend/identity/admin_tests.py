from django.test import TestCase
from rest_framework.test import APIClient
from identity.models import User, UserAccessEvent


class UserAdministrationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('admin', email='admin@example.invalid', role='administrator', approved=True)
        self.contributor = User.objects.create_user('writer', email='writer@example.invalid', role='contributor', approved=True)
        self.client = APIClient()
        self.url = f'/api/users/{self.contributor.pk}/'

    def test_contributor_cannot_read_admin_fields_or_escalate(self):
        self.client.force_login(self.contributor)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.patch(self.url, {'role': 'administrator'}).status_code, 403)
        self.contributor.refresh_from_db()
        self.assertEqual(self.contributor.role, 'contributor')

    def test_admin_can_disable_user_and_audit_change(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.patch(self.url, {'is_active': False, 'role': 'viewer', 'version': 1}, format='json').status_code, 200)
        self.contributor.refresh_from_db()
        self.assertFalse(self.contributor.is_active)
        self.assertEqual(UserAccessEvent.objects.get().changed_fields, 'is_active,role')

    def test_admin_cannot_set_password_or_unknown_role(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.patch(self.url, {'password': 'bad', 'version': 1}).status_code, 400)
        self.assertEqual(self.client.patch(self.url, {'role': 'superadmin', 'version': 1}).status_code, 400)
