import uuid
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from identity.models import User
from .models import Activity, AuditEvent, Organization, WorkbookNameLink


class WorkbookNameLinkTests(TestCase):
    """Administrators link workbook names (Lead, Support, Activity Log Owner) to accounts, with a preview and an undo."""
    def setUp(self):
        self.admin = User.objects.create_user('names-admin', email='admin@example.invalid', approved=True, role='administrator')
        self.taylor = User.objects.create_user('taylor', email='taylor@example.invalid', first_name='Taylor', last_name='Brooks', approved=True, role='contributor')
        self.client = APIClient(); self.client.force_login(self.admin)
        make = lambda name, **f: Organization.objects.create(name=name, owner=self.admin, created_by=self.admin, updated_by=self.admin, **f)
        self.led = make('Led By Taylor', legacy_lead='Taylor Brooks')
        self.supported = make('Supported By Taylor', legacy_lead='Other', legacy_support='Casey Reed, Taylor Brooks')
        self.assigned = make('Already Assigned', legacy_lead='Taylor Brooks', lead=self.admin)
        self.other = make('Placeholder', legacy_lead='Other')
        self.activity = Activity.objects.create(organization=self.led, author=self.admin, activity_type='email', occurred_at=timezone.now(),
                                                notes='Sent', legacy_actor='Taylor Brooks', request_id=uuid.uuid4())

    def test_names_list_counts_records_and_suggests_the_matching_account(self):
        rows = {r['name']: r for r in self.client.get('/api/admin/workbook-names/').data}
        self.assertNotIn('Other', rows)
        self.assertEqual({k: rows['Taylor Brooks'][k] for k in ['lead', 'support', 'activities']}, {'lead': 2, 'support': 1, 'activities': 1})
        self.assertEqual((rows['Taylor Brooks']['suggested_user'], rows['Taylor Brooks']['linked_user']), (self.taylor.pk, None))

    def test_preview_then_link_then_unlink(self):
        preview = self.client.post('/api/admin/workbook-names/link/', {'name': 'Taylor Brooks', 'user': self.taylor.pk}, format='json')
        self.assertEqual(preview.data['changes'], {'lead': 1, 'support': 1, 'activities': 1})  # The already-assigned lead is left alone.
        self.assertFalse(WorkbookNameLink.objects.exists())
        linked = self.client.post('/api/admin/workbook-names/link/', {'name': 'Taylor Brooks', 'user': self.taylor.pk, 'apply': True}, format='json')
        self.assertTrue(linked.data['linked'])
        self.led.refresh_from_db(); self.assigned.refresh_from_db(); self.activity.refresh_from_db()
        self.assertEqual((self.led.lead, self.assigned.lead, self.activity.performed_by), (self.taylor, self.admin, self.taylor))
        self.assertIn(self.taylor, self.supported.support.all())
        self.assertEqual(AuditEvent.objects.filter(action='workbook_name.linked').count(), 2)
        rows = {r['name']: r for r in self.client.get('/api/admin/workbook-names/').data}
        self.assertEqual((rows['Taylor Brooks']['linked_user']['name'], rows['Casey Reed']['linked_user']), ('Taylor Brooks', None))
        # Linking again changes nothing further.
        self.assertEqual(self.client.post('/api/admin/workbook-names/link/', {'name': 'taylor house', 'user': self.taylor.pk}, format='json').data['changes'],
                         {'lead': 0, 'support': 0, 'activities': 0})
        self.client.post('/api/admin/workbook-names/unlink/', {'name': 'Taylor Brooks'}, format='json')
        self.led.refresh_from_db(); self.assigned.refresh_from_db(); self.activity.refresh_from_db()
        self.assertEqual((self.led.lead, self.assigned.lead, self.activity.performed_by), (None, self.admin, None))
        self.assertNotIn(self.taylor, self.supported.support.all())
        self.assertFalse(WorkbookNameLink.objects.filter(unlinked_at__isnull=True).exists())

    def test_exact_names_link_automatically_on_sign_in_but_never_after_an_unlink(self):
        Organization.objects.create(name='Ambiguous', owner=self.admin, created_by=self.admin, updated_by=self.admin, legacy_lead='Sam Same')
        for i in range(2):
            User.objects.create_user(f'same{i}', email=f'same{i}@example.invalid', first_name='Sam', last_name='Same', approved=True, role='contributor')
        self.client.force_login(self.taylor)  # Any sign-in links every exact match.
        self.led.refresh_from_db(); self.activity.refresh_from_db()
        self.assertEqual((self.led.lead, self.activity.performed_by), (self.taylor, self.taylor))
        self.assertIn(self.taylor, self.supported.support.all())
        self.assertTrue(AuditEvent.objects.filter(action='workbook_name.linked', changed_fields__endswith='automatic').exists())
        self.assertEqual(list(WorkbookNameLink.objects.values_list('name', flat=True)), ['Taylor Brooks'])  # Not Sam Same (two accounts) or Casey (none).
        self.client.force_login(self.admin)
        self.client.post('/api/admin/workbook-names/unlink/', {'name': 'Taylor Brooks'}, format='json')
        self.client.force_login(self.taylor)
        self.led.refresh_from_db()
        self.assertIsNone(self.led.lead)  # An administrator's unlink sticks.
        self.client.force_login(self.admin)
        relinked = self.client.post('/api/admin/workbook-names/link/', {'name': 'Taylor Brooks', 'user': self.taylor.pk, 'apply': True}, format='json')
        self.assertTrue(relinked.data['linked'])
        self.led.refresh_from_db()
        self.assertEqual(self.led.lead, self.taylor)

    def test_placeholders_other_accounts_and_non_admins_are_refused(self):
        self.assertEqual(self.client.post('/api/admin/workbook-names/link/', {'name': 'Other', 'user': self.taylor.pk}, format='json').status_code, 400)
        self.client.post('/api/admin/workbook-names/link/', {'name': 'Taylor Brooks', 'user': self.taylor.pk, 'apply': True}, format='json')
        clash = self.client.post('/api/admin/workbook-names/link/', {'name': 'Taylor Brooks', 'user': self.admin.pk}, format='json')
        self.assertEqual(clash.status_code, 400)
        self.client.force_login(self.taylor)
        self.assertEqual(self.client.get('/api/admin/workbook-names/').status_code, 403)

    def test_imports_map_a_linked_name_to_its_account(self):
        from .workbook_import import options
        WorkbookNameLink.objects.create(name='T. Brooks', user=self.taylor, created_by=self.admin)
        rows = {'Deal Tracker': [{'raw': {'Lead': 'T. Brooks', 'Stage': 'S0'}}], 'Activity Log': [{'raw': {'Owner': 'Taylor Brooks'}}]}
        self.assertEqual(options(rows)['owner_mapping'], {'T. Brooks': self.taylor.pk, 'Taylor Brooks': self.taylor.pk})
