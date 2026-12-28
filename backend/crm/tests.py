import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from django.conf import settings
from django.db import close_old_connections, connections
from django.db.models.deletion import ProtectedError
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from identity.models import User
from .models import Organization, Activity, AuditEvent


class WorkflowTests(TestCase):
    def setUp(self):
        self.writer = User.objects.create_user('writer', email='writer@example.invalid', password='local-test-password', role='contributor', approved=True)
        self.viewer = User.objects.create_user('viewer', email='viewer@example.invalid', password='local-test-password', role='viewer', approved=True)
        self.client = APIClient()
        self.client.force_login(self.writer)
        self.organization = Organization.objects.create(name='Test Company', owner=self.writer, created_by=self.writer, updated_by=self.writer)
        self.url = f'/api/organizations/{self.organization.pk}/'
        self.activity_url = self.url + 'activities/'

    def activity(self):
        return {'activity_type': 'email', 'occurred_at': timezone.now().isoformat(), 'notes': 'Commercial introduction.', 'request_id': str(uuid.uuid4())}

    def test_unauthenticated_reads_and_writes_rejected(self):
        self.client.logout()
        for url in ['/api/organizations/', '/api/users/', self.url, self.activity_url]:
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url, {}, format='json').status_code, 403)

    def test_viewer_can_read_but_cannot_write(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.get('/api/users/').status_code, 200)
        self.assertEqual(self.client.post('/api/organizations/', {'name': 'Denied', 'owner': self.writer.pk}).status_code, 403)
        self.assertEqual(self.client.patch(self.url, {'name': 'Denied', 'version': 1}).status_code, 403)
        self.assertEqual(self.client.post(self.activity_url, self.activity(), format='json').status_code, 403)

    def test_complete_contributor_workflow_persists_attribution_and_audit(self):
        response = self.client.post('/api/organizations/', {'name': 'New Organization', 'website': 'https://example.com', 'owner': self.viewer.pk}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        org = Organization.objects.get(pk=response.data['id'])
        self.assertEqual(org.owner_id, self.viewer.pk)
        self.assertEqual(org.created_by_id, self.writer.pk)
        activity = self.client.post(f'/api/organizations/{org.pk}/activities/', self.activity(), format='json')
        self.assertEqual(activity.status_code, 201, activity.data)
        self.assertEqual(Activity.objects.get(pk=activity.data['id']).author_id, self.writer.pk)
        self.client.logout()
        self.client.force_login(self.writer)
        self.assertEqual(self.client.get(f'/api/organizations/{org.pk}/').data['name'], 'New Organization')
        self.assertEqual(AuditEvent.objects.filter(organization=org).count(), 2)
        self.assertNotIn('Commercial introduction', str(list(AuditEvent.objects.values())))

    def test_disabled_user_existing_session_is_denied(self):
        self.writer.is_active = False
        self.writer.save()
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertIsNone(self.client.get('/api/session/').json()['user'])

    def test_unapproved_user_existing_session_is_denied(self):
        self.writer.approved = False
        self.writer.save()
        self.assertEqual(self.client.get('/api/users/').status_code, 403)

    def test_role_change_takes_effect_on_existing_session(self):
        self.writer.role = 'viewer'
        self.writer.save()
        self.assertEqual(self.client.patch(self.url, {'name': 'No', 'version': 1}).status_code, 403)

    def test_role_escalation_fields_rejected(self):
        self.assertEqual(self.client.post('/api/organizations/', {'name': 'Bad', 'owner': self.writer.pk, 'role': 'administrator'}, format='json').status_code, 400)
        self.assertEqual(self.client.patch('/api/users/', {'role': 'administrator'}, format='json').status_code, 405)
        self.writer.refresh_from_db()
        self.assertEqual(self.writer.role, 'contributor')

    def test_invalid_names_urls_owners_and_unknown_fields(self):
        invalid = [
            {'name': '   ', 'owner': self.writer.pk},
            {'name': 'A', 'website': 'javascript:alert(1)', 'owner': self.writer.pk},
            {'name': 'A', 'website': 'ftp://example.com', 'owner': self.writer.pk},
            {'name': 'A', 'owner': 999999},
            {'name': 'A', 'owner': self.writer.pk, 'created_by': self.viewer.pk},
        ]
        for data in invalid:
            self.assertEqual(self.client.post('/api/organizations/', data, format='json').status_code, 400, data)

    def test_inactive_and_unapproved_owners_rejected(self):
        for field in ['is_active', 'approved']:
            setattr(self.viewer, field, False)
            self.viewer.save()
            self.assertEqual(self.client.post('/api/organizations/', {'name': 'A', 'owner': self.viewer.pk}).status_code, 400)
            self.assertNotIn(self.viewer.pk, [u['id'] for u in self.client.get('/api/users/').data])
            setattr(self.viewer, field, True)


    def test_malformed_payloads_are_validation_errors(self):
        for data in [[{'name': 'Wrong shape'}], None, 'text', 123]:
            self.assertEqual(self.client.post('/api/organizations/', data, format='json').status_code, 400)
            self.assertEqual(self.client.patch(self.url, data, format='json').status_code, 400)
            self.assertEqual(self.client.post(self.activity_url, data, format='json').status_code, 400)

    def test_activity_validation_and_author_spoofing(self):
        for change in [{'activity_type': 'invalid'}, {'occurred_at': 'bad'}, {'notes': ' '}, {'notes': 'x' * 10001}, {'request_id': 'bad'}, {'author': self.viewer.pk}]:
            data = self.activity() | change
            self.assertEqual(self.client.post(self.activity_url, data, format='json').status_code, 400, change)

    def test_ownership_changes_version_and_audit(self):
        response = self.client.patch(self.url, {'owner': self.viewer.pk, 'version': 1}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['version'], 2)
        self.assertEqual(AuditEvent.objects.get().changed_fields, 'owner')
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.updated_by_id, self.writer.pk)

    def test_stale_edit_conflicts_without_overwrite_or_extra_audit(self):
        self.assertEqual(self.client.patch(self.url, {'name': 'First', 'version': 1}, format='json').status_code, 200)
        self.assertEqual(self.client.patch(self.url, {'name': 'Stale', 'version': 1}, format='json').status_code, 409)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'First')
        self.assertEqual(AuditEvent.objects.count(), 1)

    def test_missing_version_is_rejected(self):
        self.assertEqual(self.client.patch(self.url, {'name': 'No version'}).status_code, 400)

    def test_noop_update_does_not_change_version_or_audit(self):
        response = self.client.patch(self.url, {'name': self.organization.name, 'version': 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['version'], 1)
        self.assertFalse(AuditEvent.objects.exists())

    def test_retried_activity_is_idempotent(self):
        data = self.activity()
        first = self.client.post(self.activity_url, data, format='json')
        second = self.client.post(self.activity_url, data, format='json')
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(Activity.objects.count(), 1)
        self.assertEqual(AuditEvent.objects.count(), 1)
        data['notes'] = 'Changed payload'
        self.assertEqual(self.client.post(self.activity_url, data, format='json').status_code, 409)

    def test_relationships_protect_users_and_organizations(self):
        self.client.post(self.activity_url, self.activity(), format='json')
        with self.assertRaises(ProtectedError):
            self.writer.delete()
        with self.assertRaises(ProtectedError):
            self.organization.delete()

    def test_hard_delete_and_activity_edits_not_exposed(self):
        self.assertEqual(self.client.delete(self.url).status_code, 405)
        self.assertEqual(self.client.patch(self.activity_url, {}).status_code, 405)

    def test_search_and_pagination(self):
        self.assertEqual(self.client.get('/api/organizations/?q=Test').data['count'], 1)
        self.assertEqual(self.client.get('/api/organizations/?q=absent').data['count'], 0)

    def test_csrf_required_for_authenticated_mutations(self):
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(self.writer)
        self.assertEqual(client.post('/api/organizations/', {'name': 'CSRF', 'owner': self.writer.pk}).status_code, 403)
        token = client.get('/api/session/').json()['csrfToken']
        self.assertEqual(client.post('/api/organizations/', {'name': 'CSRF', 'owner': self.writer.pk}, HTTP_X_CSRFTOKEN=token).status_code, 201)


class ConcurrentEditTests(TransactionTestCase):
    def test_two_simultaneous_edits_have_one_winner(self):
        user = User.objects.create_user('writer', email='writer@example.invalid', approved=True, role='contributor')
        org = Organization.objects.create(name='Original', owner=user, created_by=user, updated_by=user)
        clients = [APIClient(), APIClient()]
        for client in clients:
            client.force_login(user)
        barrier = Barrier(2)

        def edit(index):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return clients[index].patch(f'/api/organizations/{org.pk}/', {'name': f'Edit {index}', 'version': 1}, format='json').status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(edit, [0, 1]))
        self.assertEqual(sorted(results), [200, 409])
        org.refresh_from_db()
        self.assertEqual(org.version, 2)
        self.assertEqual(AuditEvent.objects.count(), 1)
