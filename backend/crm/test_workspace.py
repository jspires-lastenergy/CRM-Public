import io
import uuid
from datetime import timedelta
from unittest.mock import patch
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework.test import APIClient
from identity.models import User
from .models import Organization, Contact, Activity, NextAction, ReportAttachment, ReportDelivery, Opportunity
from .feature_services import business_today
from .reporting import dispatch_delivery


class WorkspaceTests(TestCase):
    def setUp(self):
        self.writer = User.objects.create_user('workspace', email='workspace@example.invalid', approved=True, role='contributor')
        self.viewer = User.objects.create_user('viewer', approved=True, role='viewer')
        self.client = APIClient()
        self.client.force_login(self.writer)
        self.org = Organization.objects.create(name='Workspace Company', owner=self.writer, created_by=self.writer, updated_by=self.writer)
        self.person = Contact.objects.create(organization=self.org, name='Person', email='person@example.invalid', location='Houston', created_by=self.writer, updated_by=self.writer)

    def report(self, **changes):
        data = {'activity_type': 'call', 'occurred_at': timezone.now().isoformat(), 'notes': 'Discussed requirements', 'next_steps': 'Send proposal', 'participants': [str(self.person.pk)], 'internal_attendees': [self.writer.pk], 'notify_users': [self.writer.pk], 'request_id': str(uuid.uuid4())} | changes
        return data, self.client.post(f'/api/organizations/{self.org.pk}/activities/', data, format='json')

    def inspect(self, entity, content):
        return self.client.post('/api/imports/inspect/', {'source': 'Legacy', 'entity': entity, 'file': SimpleUploadedFile('data.csv', content.encode())}, format='multipart')

    def commit(self, batch, mapping):
        preview = self.client.post(f'/api/imports/{batch}/preview/', {'mapping': mapping, 'default_owner': self.writer.pk}, format='json')
        self.assertEqual(preview.status_code, 200, preview.data)
        result = self.client.post(f'/api/imports/{batch}/commit/', {}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        return preview

    def test_report_participants_attachment_and_replay_atomicity(self):
        upload = self.client.post('/api/attachments/', {'file': SimpleUploadedFile('notes.txt', b'Meeting attachment')}, format='multipart')
        self.assertEqual(upload.status_code, 201, upload.data)
        data, response = self.report(attachment_ids=[upload.data['id']])
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['participant_names'], ['Person'])
        self.assertEqual(response.data['deliveries'][0]['status'], 'pending')
        self.assertEqual(self.client.post(f'/api/organizations/{self.org.pk}/activities/', data, format='json').status_code, 200)
        self.assertEqual((Activity.objects.count(), ReportDelivery.objects.count(), ReportAttachment.objects.count()), (1, 1, 1))
        data['notes'] = 'Changed retry'
        self.assertEqual(self.client.post(f'/api/organizations/{self.org.pk}/activities/', data, format='json').status_code, 409)
        self.client.force_login(self.viewer)
        download = self.client.get('/api/attachments/' + upload.data['id'] + '/')
        self.assertEqual(download.status_code, 200)
        self.assertIn('attachment;', download['Content-Disposition'])
        self.assertEqual(download.content, b'Meeting attachment')
        self.assertEqual(self.client.post('/api/attachments/', {}).status_code, 403)

    def test_activity_next_steps_are_atomic_linked_and_retry_safe_after_completion(self):
        steps = [{'title': 'Send proposal', 'assigned_to': self.writer.pk, 'due_date': str(business_today())}, {'title': 'Review requirements', 'assigned_to': self.writer.pk, 'due_date': str(business_today()+timedelta(days=3))}]
        payload, response = self.report(follow_ups=steps)
        self.assertEqual(response.status_code, 201, response.data)
        activity = Activity.objects.get()
        self.assertEqual(activity.follow_up_items.count(), 2)
        task = activity.follow_up_items.first()
        self.assertEqual(task.organization_id, self.org.pk)
        self.assertEqual(task.contact_id, self.person.pk)
        self.assertEqual(self.client.get(f'/api/actions/?assigned_to={self.writer.pk}').data['count'], 2)
        self.assertEqual(self.client.patch(f'/api/actions/{task.pk}/', {'status': 'completed', 'version': task.version}, format='json').status_code, 200)
        self.assertEqual(self.client.get(f'/api/actions/?assigned_to={self.writer.pk}').data['count'], 1)
        replay = self.client.post(f'/api/organizations/{self.org.pk}/activities/', payload, format='json')
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual((Activity.objects.count(), NextAction.objects.count(), ReportDelivery.objects.count()), (1, 2, 1))
        source = self.client.get(f'/api/organizations/{self.org.pk}/activities/?activity={activity.pk}')
        self.assertEqual(source.data['count'], 1)
        self.assertEqual(len(source.data['results'][0]['follow_up_items']), 2)

    def test_invalid_next_step_rejects_entire_activity(self):
        for steps in [[], [{'title': 'Missing deadline', 'assigned_to': self.writer.pk}], [{'title': 'Bad assignee', 'assigned_to': -1, 'due_date': str(business_today())}]]:
            response = self.report(follow_ups=steps)[1]
            self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Activity.objects.exists())
        self.assertFalse(NextAction.objects.exists())
        self.assertFalse(ReportDelivery.objects.exists())

    def test_intake_follow_up_and_summary_share_activity(self):
        raw = b'From: person@example.invalid\r\nTo: crm@example.invalid\r\nDate: Fri, 13 Nov 2026 12:00:00 -0600\r\nSubject: Follow-up\r\nMessage-ID: <workspace-integration@example.invalid>\r\n\r\nDiscuss requirements'
        item = self.client.post('/api/intake/', {'file': SimpleUploadedFile('email.eml', raw)}, format='multipart').data
        response = self.client.post(f"/api/intake/{item['id']}/", {'decision': 'accept', 'version': 1, 'organization': str(self.org.pk), 'contact': str(self.person.pk), 'activity_type': 'email', 'notify_users': [self.writer.pk], 'next_action': {'title': 'Reply', 'assigned_to': self.writer.pk, 'due_date': str(business_today())}}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(NextAction.objects.get().activity_id, Activity.objects.get().pk)
        self.assertEqual(ReportDelivery.objects.get().activity_id, Activity.objects.get().pk)

    def test_private_staged_attachment_and_invalid_file(self):
        upload = self.client.post('/api/attachments/', {'file': SimpleUploadedFile('notes.txt', b'Private staged file')}, format='multipart').data
        self.assertEqual(self.client.post('/api/attachments/', {'file': SimpleUploadedFile('bad.pdf', b'Not a PDF')}, format='multipart').status_code, 400)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get('/api/attachments/' + upload['id'] + '/').status_code, 404)

    def test_report_rejects_wrong_org_disabled_recipient_and_future_date(self):
        other = Organization.objects.create(name='Other', owner=self.writer, created_by=self.writer, updated_by=self.writer)
        foreign = Contact.objects.create(name='Foreign', organization=other, created_by=self.writer, updated_by=self.writer)
        self.assertEqual(self.report(participants=[str(foreign.pk)])[1].status_code, 400)
        self.assertEqual(self.report(occurred_at=(timezone.now() + timedelta(days=1)).isoformat())[1].status_code, 400)
        self.viewer.approved = False
        self.viewer.save()
        self.assertEqual(self.report(notify_users=[self.viewer.pk])[1].status_code, 400)
        self.assertFalse(Activity.objects.exists())
        self.assertFalse(ReportDelivery.objects.exists())

    @override_settings(REPORT_EMAIL_ENABLED=True, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', DEFAULT_FROM_EMAIL='crm@example.invalid')
    def test_delivery_isolated_per_recipient_and_not_repeated(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.report()
        item = ReportDelivery.objects.get()
        dispatch_delivery(item.pk)
        dispatch_delivery(item.pk)
        item.refresh_from_db()
        self.assertEqual((item.status, item.attempts), ('sent', 1))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.writer.email])
        self.assertIn('Send proposal', mail.outbox[0].body)

    @override_settings(REPORT_EMAIL_ENABLED=True, DEFAULT_FROM_EMAIL='crm@example.invalid')
    def test_uncertain_delivery_not_automatically_retried(self):
        self.report()
        item = ReportDelivery.objects.get()
        with patch('crm.reporting.EmailMessage.send', side_effect=TimeoutError):
            dispatch_delivery(item.pk)
            dispatch_delivery(item.pk)
        item.refresh_from_db()
        self.assertEqual((item.status, item.attempts), ('unknown', 1))

    @override_settings(REPORT_EMAIL_ENABLED=True, DEFAULT_FROM_EMAIL='crm@example.invalid')
    def test_offboarded_recipient_blocks_delivery(self):
        self.report()
        self.writer.is_active = False
        self.writer.save()
        item = ReportDelivery.objects.get()
        dispatch_delivery(item.pk)
        item.refresh_from_db()
        self.assertEqual(item.status, 'blocked')

    def test_dashboard_period_and_stale_rules(self):
        now = timezone.now()
        self.org.stage_id, self.org.lead = 'engaged', self.writer; self.org.save()
        Activity.objects.create(organization=self.org, author=self.writer, activity_type='call', occurred_at=now-timedelta(days=15), notes='Old call', request_id=uuid.uuid4())
        data = self.client.get('/api/dashboard/?days=7').data
        self.assertEqual((data['calls'], data['stale_count']), (0, 1))
        self.assertEqual(data['stale'][0]['id'], str(self.org.pk))
        self.assertEqual(data['kpi_items']['calls'], [])
        self.assertEqual(data['kpi_items']['organizations'][0]['organization'], str(self.org.pk))
        self.assertEqual(self.client.get('/api/organizations/?stale=true').data['count'], 1)
        self.report(notify_users=[])
        recent = self.client.get('/api/dashboard/?days=7').data
        self.assertEqual(len(recent['kpi_items']['calls']), 1)
        self.assertEqual(recent['kpi_items']['calls'][0]['organization'], str(self.org.pk))
        self.assertEqual(self.client.get('/api/activities/?activity_type=call&days=7').data['count'], 1)
        self.assertEqual(self.client.get('/api/dashboard/').data['stale_count'], 0)
        self.org.follow_up_date = business_today()-timedelta(days=1)
        self.org.save()
        self.assertEqual(self.client.get('/api/dashboard/').data['stale_count'], 1)
        self.assertEqual(self.client.get(f'/api/organizations/{self.org.pk}/').data['is_stale'], True)
        self.assertEqual(self.client.get('/api/organizations/?stale=true').data['count'], 1)
        # Closed, declined and on-hold organizations never need attention.
        self.org.stage_id = 'on-hold'
        self.org.save()
        self.assertEqual(self.client.get('/api/dashboard/').data['stale_count'], 0)
        self.assertEqual(self.client.get('/api/organizations/?stale=true').data['count'], 0)
        self.assertEqual(self.client.get('/api/dashboard/?days=bad').status_code, 400)
    def test_activity_feed_filters_and_read_access(self):
        self.report(notify_users=[])
        self.client.force_login(self.viewer)
        response = self.client.get('/api/activities/?activity_type=call&organization='+str(self.org.pk))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(self.client.get('/api/activities/?activity_type=meeting').data['count'], 0)
        self.assertEqual(self.client.get('/api/activities/?activity_type=bad').status_code, 400)
        self.client.logout()
        self.assertEqual(self.client.get('/api/activities/').status_code, 403)

    def test_calendar_activity_and_all_day_follow_up_status(self):
        activity_id = self.report(notify_users=[])[1].data['id']
        task = NextAction.objects.create(organization=self.org, activity_id=activity_id, title='Calendar task', due_date=business_today(), assigned_to=self.writer, created_by=self.writer, updated_by=self.writer, request_id=uuid.uuid4())
        response = self.client.get('/api/calendar/')
        self.assertEqual(response.status_code, 200, response.data)
        events = response.data['events']
        self.assertEqual({e['kind'] for e in events}, {'activity', 'follow_up'})
        due = next(e for e in events if e['id'] == 'task:' + str(task.pk))
        self.assertEqual(due['day'], str(task.due_date))
        self.assertTrue(due['all_day'])
        self.assertEqual(due['activity'], activity_id)
        self.assertFalse(response.data['google_connected'])
        self.client.patch(f'/api/actions/{task.pk}/', {'status': 'completed', 'version': 1}, format='json')
        self.assertFalse(any(e['kind'] == 'follow_up' for e in self.client.get('/api/calendar/').data['events']))
        self.assertTrue(any(e['status'] == 'completed' for e in self.client.get('/api/calendar/?include_completed=true').data['events']))

    def test_calendar_scope_includes_internal_attendees_and_team(self):
        activity_id = self.report(notify_users=[])[1].data['id']
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get('/api/calendar/').data['events'], [])
        self.assertEqual(len(self.client.get('/api/calendar/?scope=team').data['events']), 1)
        Activity.objects.get(pk=activity_id).internal_attendees.add(self.viewer)
        self.assertEqual(len(self.client.get('/api/calendar/').data['events']), 1)
        self.client.logout()
        self.assertEqual(self.client.get('/api/calendar/').status_code, 403)

    @override_settings(BUSINESS_TIME_ZONE='America/Chicago')
    def test_calendar_timezone_month_bounds_and_validation(self):
        from datetime import datetime, timezone as dtzone
        activity = Activity.objects.create(organization=self.org, author=self.writer, activity_type='meeting', occurred_at=datetime(2026, 11, 1, 4, 30, tzinfo=dtzone.utc), notes='Boundary meeting', request_id=uuid.uuid4())
        response = self.client.get('/api/calendar/?month=2026-11')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['grid_start'], '2026-10-26')
        self.assertEqual(response.data['grid_end'], '2026-12-07')
        event = next(e for e in response.data['events'] if e['activity'] == str(activity.pk))
        self.assertEqual(event['day'], '2026-10-31')
        self.assertEqual(self.client.get('/api/calendar/?month=2026-12').data['events'], [])
        for query in ['month=2026-13', 'month=bad', 'scope=other', 'include_completed=nonsense']:
            self.assertEqual(self.client.get('/api/calendar/?'+query).status_code, 400)

    def staged_email(self, message_id, subject='Supporting conversation'):
        raw = f'From: person@example.invalid\r\nTo: crm@example.invalid\r\nDate: Thu, 12 Nov 2026 12:00:00 -0600\r\nSubject: {subject}\r\nMessage-ID: <{message_id}@example.invalid>\r\n\r\nSupporting notes'
        response = self.client.post('/api/intake/', {'file': SimpleUploadedFile('source.eml', raw.encode())}, format='multipart')
        self.assertEqual(response.status_code, 201, response.data)
        return response.data['id']

    def test_multiple_staged_emails_link_atomically_and_replay_once(self):
        from .models import EmailIntake
        parent = self.report(notify_users=[])[1].data['id']
        emails = [self.staged_email('first'), self.staged_email('second')]
        payload, response = self.report(email_ids=emails, related_activity=parent)
        self.assertEqual(response.status_code, 201, response.data)
        activity = Activity.objects.get(pk=response.data['id'])
        self.assertEqual(activity.source_emails.count(), 2)
        self.assertEqual(EmailIntake.objects.filter(activity=activity, status='accepted', reviewed_by=self.writer, version=2).count(), 2)
        self.assertEqual(len(response.data['attached_emails']), 2)
        self.assertEqual(str(activity.related_activity_id), parent)
        replay = self.client.post(f'/api/organizations/{self.org.pk}/activities/', payload, format='json')
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(Activity.objects.count(), 2)
        self.assertEqual(self.client.get('/api/intake/?available=true').data['count'], 0)
        parent_data = self.client.get(f'/api/organizations/{self.org.pk}/activities/?activity={parent}').data['results'][0]
        self.assertEqual(str(parent_data['subsequent_activities'][0]['id']), str(activity.pk))
        book = load_workbook(io.BytesIO(self.client.get('/api/export/backup/').content))
        self.assertEqual(book['Attached emails'].max_row, 3)
        reports = list(book['Activity details'].values)
        child_row = next(row for row in reports[1:] if row[0] == str(activity.pk))
        self.assertEqual(child_row[reports[0].index('Related activity ID')], parent)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(f'/api/activities/').status_code, 200)
        self.assertEqual(self.client.get('/api/intake/'+emails[0]+'/').status_code, 403)

    def test_unavailable_or_other_employee_emails_cannot_be_attached(self):
        from .models import EmailIntake
        email = self.staged_email('foreign')
        EmailIntake.objects.filter(pk=email).update(uploaded_by=self.viewer)
        self.assertEqual(self.client.get('/api/intake/?available=true').data['count'], 0)
        self.assertEqual(self.report(email_ids=[email])[1].status_code, 400)
        EmailIntake.objects.filter(pk=email).update(uploaded_by=self.writer, status='dismissed')
        self.assertEqual(self.report(email_ids=[email])[1].status_code, 400)
        self.assertEqual(self.report(email_ids=[str(uuid.uuid4())])[1].status_code, 400)
        self.assertFalse(Activity.objects.exists())
        self.assertFalse(ReportDelivery.objects.exists())

    def test_cross_org_parent_and_duplicate_email_input_roll_back(self):
        from .models import EmailIntake
        parent = self.report(notify_users=[])[1].data['id']
        other = Organization.objects.create(name='Other parent', owner=self.writer, created_by=self.writer, updated_by=self.writer)
        Activity.objects.filter(pk=parent).update(organization=other)
        email = self.staged_email('rollback')
        self.assertEqual(self.report(email_ids=[email], related_activity=parent)[1].status_code, 400)
        self.assertEqual(self.report(email_ids=[email,email])[1].status_code, 400)
        self.assertEqual(EmailIntake.objects.get(pk=email).status, 'pending')
        self.assertEqual(Activity.objects.count(), 1)
        self.assertFalse(ReportDelivery.objects.exists())

    def test_contact_filters_and_richer_fields(self):
        self.assertEqual(self.client.get('/api/contacts/?location=hou&organization='+str(self.org.pk)).data['count'], 1)
        self.assertEqual(self.client.get('/api/contacts/?location=Chicago').data['count'], 0)
        response = self.client.patch(f'/api/organizations/{self.org.pk}/', {'locations': ['Houston', 'London'], 'subsegment': 'Mining', 'notes': 'Site requirements', 'version': 1}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['locations'], ['Houston', 'London'])
        self.assertEqual(self.client.patch(f'/api/organizations/{self.org.pk}/', {'stage': 'target', 'version': 2}, format='json').status_code, 400)

    def test_legacy_combined_columns_and_unknown_fields_preserved(self):
        batch = self.inspect('contacts', 'Company,First,Last,Email,Old rating\nWorkspace Company,Jane,Doe,jane@example.invalid,Important\n').data
        preview = self.commit(batch['id'], {'organization': ['Company'], 'name': ['First', 'Last'], 'email': ['Email']})
        self.assertEqual(preview.data['plan'][0]['unmapped_fields'], {'Old rating': 'Important'})
        contact = Contact.objects.get(email='jane@example.invalid')
        self.assertEqual(contact.name, 'Jane Doe')
        self.assertEqual(contact.legacy_fields, {'Old rating': 'Important'})
        self.assertEqual(self.client.post(f"/api/imports/{batch['id']}/commit/", {}, format='json').status_code, 200)
        self.assertEqual(Contact.objects.filter(email='jane@example.invalid').count(), 1)

    def test_activity_import_does_not_send_and_links_people(self):
        timestamp = (timezone.now()-timedelta(days=3)).isoformat()
        batch = self.inspect('activities', f'Company,Type,Date,Notes,People,Next\nWorkspace Company,call,{timestamp},Historical call,person@example.invalid,Send information\n').data
        self.commit(batch['id'], {'organization': 'Company', 'activity_type': 'Type', 'occurred_at': 'Date', 'notes': 'Notes', 'participant_emails': 'People', 'next_steps': 'Next'})
        activity = Activity.objects.get()
        self.assertEqual(list(activity.participants.all()), [self.person])
        self.assertEqual(activity.next_steps, 'Send information')
        self.assertFalse(ReportDelivery.objects.exists())

    def test_selected_worksheet_and_suggested_mapping(self):
        from openpyxl import Workbook
        book = Workbook()
        book.active.title = 'Instructions'
        book.create_sheet('Contacts').append(['Company', 'First name', 'Last name', 'Email'])
        book['Contacts'].append(['Workspace Company', 'New', 'Person', 'new@example.invalid'])
        buffer = io.BytesIO()
        book.save(buffer)
        response = self.client.post('/api/imports/inspect/', {'source': 'Workbook', 'entity': 'contacts', 'worksheet': 'Contacts', 'file': SimpleUploadedFile('legacy.xlsx', buffer.getvalue())}, format='multipart')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['mapping']['columns']['name'], ['First name', 'Last name'])
        self.commit(response.data['id'], response.data['mapping']['columns'])
        self.assertTrue(Contact.objects.filter(name='New Person').exists())

    def test_unknown_org_and_naive_dates_block_import(self):
        batch = self.inspect('activities', 'Company,Type,Date,Notes\nUnknown,call,2026-11-01T14:00:00,Old notes\n').data
        preview = self.client.post(f"/api/imports/{batch['id']}/preview/", {'mapping': {'organization': 'Company', 'activity_type': 'Type', 'occurred_at': 'Date', 'notes': 'Notes'}, 'default_owner': self.writer.pk}, format='json')
        self.assertEqual(preview.data['plan'][0]['action'], 'error')
        self.assertEqual(self.client.post(f"/api/imports/{batch['id']}/commit/", {}, format='json').status_code, 400)
        self.assertFalse(Activity.objects.exists())

    def test_retired_target_stage_preserves_history(self):
        import importlib
        from django.apps import apps
        from .models import StageHistory
        self.org.stage_id = 'target'
        self.org.save()
        original = StageHistory.objects.create(organization=self.org, stage_id='target', actor=self.writer)
        importlib.import_module('crm.migrations.0006_revised_relationship_stages').revise_stages(apps, None)
        self.org.refresh_from_db()
        original.refresh_from_db()
        self.assertEqual(self.org.stage_id, 'unclassified')
        self.assertEqual(original.stage_id, 'target')
        self.assertEqual(StageHistory.objects.filter(organization=self.org).count(), 2)

    def test_export_sorted_formula_safe_and_permission_scoped(self):
        self.person.name = '=HYPERLINK("bad")'
        self.person.legacy_fields = {'Prior score': 'High'}
        self.person.save()
        self.report()
        response = self.client.get('/api/export/')
        self.assertEqual(response.status_code, 200)
        book = load_workbook(io.BytesIO(response.content))
        self.assertEqual(book['Contacts']['G10'].value, '=HYPERLINK("bad")')
        self.assertEqual(book['Contacts']['G10'].data_type, 's')
        self.assertEqual(book['Contacts'].freeze_panes, 'G10')
        response = self.client.get('/api/export/backup/')
        self.assertEqual(response.status_code, 200)
        book = load_workbook(io.BytesIO(response.content))
        self.assertIn('Email deliveries', book.sheetnames)
        self.assertIn('Legacy fields', book.sheetnames)
        self.assertEqual(book['Contact details']['D2'].value, '=HYPERLINK("bad")')
        self.assertEqual(book['Contact details']['D2'].data_type, 's')
        self.client.force_login(self.viewer)
        book = load_workbook(io.BytesIO(self.client.get('/api/export/backup/').content))
        self.assertNotIn('Email deliveries', book.sheetnames)
        self.assertNotIn('Email intake', book.sheetnames)
        self.assertEqual(self.client.get('/api/export/').status_code, 200)
        self.client.logout()
        self.assertEqual(self.client.get('/api/export/').status_code, 403)
        self.assertEqual(self.client.get('/api/export/backup/').status_code, 403)
        self.assertEqual(self.client.get('/api/dashboard/').status_code, 403)


class DealTrackerLayoutTests(TestCase):
    """The Deal Tracker, Contacts and Activity Log follow the Commercial Workbook's columns."""
    def setUp(self):
        self.user = User.objects.create_user('tracker-writer', approved=True, role='contributor')
        self.client = APIClient(); self.client.force_login(self.user)

    def org(self, name, **fields):
        return Organization.objects.create(name=name, owner=self.user, created_by=self.user, updated_by=self.user, **fields)

    def log(self, org, milestone, days_ago, contact=None):
        return Activity.objects.create(organization=org, author=self.user, activity_type='email', occurred_at=timezone.now() - timedelta(days=days_ago),
                                       notes='Note', milestone=milestone, contact=contact, request_id=uuid.uuid4())

    def test_calculated_columns_follow_the_workbook_formulas(self):
        """The workbook's rules."""
        from datetime import date
        from .tracker import workbook_values
        today = date(2026, 11, 25)
        calc = lambda status='Target', stage='unclassified', level=None, last=None, due=None: workbook_values(status, stage, level, last, due, today)
        # Outreach Level is the highest milestone or the stage's floor: S1 (Engaged) implies a reply, later stages a meeting.
        self.assertEqual([calc(stage=s)['outreach_level'] for s in ['unclassified', 'engaged', 'qualified', 'closed', 'not-interested', 'on-hold']], [0, 2, 3, 3, 0, 0])
        self.assertEqual(calc(stage='engaged', level=4)['milestones'], {'Sent': 1, 'Reply': 1, 'Meeting': 1, 'NDA': 1, 'Site Screen': 0})
        # Stale only applies to Active deals untouched for more than 30 days.
        self.assertEqual([calc('Active', last=date(2026, 10, 25))['stale'], calc('Active', last=date(2026, 10, 26))['stale'], calc('Target', last=date(2026, 1, 1))['stale']], [1, 0, 0])
        self.assertEqual((calc(last=date(2026, 11, 20))['days_since'], calc()['days_since']), (5, None))
        # Overdue: a past Reply Due, unless the deal is Lost, Closed or On Hold.
        self.assertEqual([calc(s, due=date(2026, 11, 24))['overdue'] for s in ['Target', 'Active', 'Lost', 'Closed', 'On Hold']], [1, 1, 0, 0, 0])
        self.assertEqual(calc(due=date(2026, 11, 25))['overdue'], 0)

    def test_dashboard_headline_weeks_and_funnel(self):
        first, second = self.org('First Co'), self.org('Second Co')
        self.log(first, 'Sent', 40)                       # Outside the 30-day period; first touch 40 days ago.
        self.log(first, 'Reply', 3)
        meeting = self.log(second, 'Meeting', 2); meeting.activity_type = 'meeting'; meeting.save()
        self.log(second, 'NDA', 1)
        data = self.client.get('/api/dashboard/?scope=team&days=30').data
        self.assertEqual(data['trends']['headline'], {'touches': 3, 'reached': 2, 'dialogue': 2, 'meetings': 1})
        weeks = data['trends']['weeks']
        self.assertEqual(len(weeks), 8)
        self.assertEqual(sum(w['touches'] for w in weeks), 4)           # 40 days ago is inside the eight weeks.
        self.assertEqual(sum(w['new_counterparties'] for w in weeks), 2)
        self.assertEqual(sum(w['meetings'] for w in weeks), 1)
        team = data['owner_summary'][-1]
        self.assertEqual({k: team[k] for k in ['reached_out', 'replied', 'met', 'nda', 'site_screen']},
                         {'reached_out': 2, 'replied': 2, 'met': 1, 'nda': 1, 'site_screen': 0})
        self.assertEqual(self.client.get('/api/dashboard/?scope=team&days=all').data['trends']['headline']['touches'], 4)

    def test_outreach_funnel_follows_the_period(self):
        from .models import StageHistory
        def moved(org, stage, days_ago, previous='engaged'):
            entry = StageHistory.objects.create(organization=org, previous_stage_id=previous, stage_id=stage, actor=self.user)
            StageHistory.objects.filter(pk=entry.pk).update(created_at=timezone.now() - timedelta(days=days_ago))
        old = self.org('Old Co', stage_id='qualified'); self.log(old, 'Sent', 40); moved(old, 'qualified', 40)
        recent = self.org('Moved Co', stage_id='qualified'); moved(recent, 'qualified', 0)
        imported = self.org('Imported Co', stage_id='qualified'); moved(imported, 'qualified', 0, previous=None)  # an import, not a move
        replied = self.org('Replied Co'); self.log(replied, 'Reply', 5)
        funnel = lambda days: {k: self.client.get(f'/api/dashboard/?days={days}').data['owner_summary'][-1][k] for k in ['reached_out', 'replied', 'met', 'nda']}
        self.assertEqual(funnel(30), {'reached_out': 2, 'replied': 2, 'met': 1, 'nda': 0})
        self.assertEqual(funnel(7), funnel(30))
        self.assertEqual(funnel(90), {'reached_out': 3, 'replied': 3, 'met': 2, 'nda': 0})
        # All Time is the Deal Tracker's flags: the stage implies a meeting for every Qualified organization.
        self.assertEqual(funnel('all'), {'reached_out': 4, 'replied': 4, 'met': 3, 'nda': 0})
        tracker = self.client.get('/api/organizations/?scope=team').data['results']
        self.assertEqual(sum(o['workbook']['milestones']['Meeting'] for o in tracker), 3)

    def test_dashboard_matches_the_workbook_dashboard(self):
        engaged = self.org('Engaged Co', record_type='Offtake', stage_id='engaged', legacy_lead='Casey Reed', legacy_fields={'Status': 'Active'})
        self.org('Supply Co', record_type='Supply', legacy_lead='Casey Reed')
        self.org('Other Co', record_type='Offtake', legacy_lead='Other')
        self.log(engaged, 'Sent', 3)
        data = self.client.get('/api/dashboard/?scope=team&days=all').data
        self.assertEqual(data['stage_record_type'], 'Offtake')
        self.assertEqual(data['tracked_records'], 2)  # The stage table counts Offtake deals, as the workbook does.
        rows = {r['name']: r for r in data['owner_summary']}
        self.assertEqual({k: rows['Casey Reed'][k] for k in ['accounts', 'reached_out', 'replied', 'met', 'in_play']},
                         {'accounts': 2, 'reached_out': 1, 'replied': 1, 'met': 0, 'in_play': 1})
        self.assertEqual((rows['Other']['touches'], rows['Team']['accounts'], rows['Team']['touches']), (1, 3, 1))  # The author's touch goes to "Other".
        self.assertEqual((rows['Other']['emails'], rows['Team']['emails'], rows['Team']['calls']), (1, 1, 0))  # Split by channel, credited the same way.
        self.assertEqual(self.client.get('/api/dashboard/?scope=team&days=all').data['owner_summary'][-1]['touches'], 1)
        self.assertEqual(self.client.get('/api/dashboard/?scope=team&stage_record_type=all').data['tracked_records'], 3)

    def test_new_organizations_continue_the_deal_tracker_ids(self):
        self.org('Imported', tracker_id='ORG-009')
        Opportunity.objects.create(organization=self.org('Other', tracker_id='ORG-010'), title='Second row', external_id='ORG-1200', created_by=self.user, updated_by=self.user)
        created = self.client.post('/api/organizations/', {'name': 'Brand New'}, format='json')
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data['tracker_id'], 'ORG-1201')
        rows = self.client.get('/api/organizations/?sort=tracker_id').data['results']
        self.assertEqual([r['tracker_id'] for r in rows], ['ORG-009', 'ORG-010', 'ORG-1201'])

    def test_outreach_level_and_touches_come_from_the_activity_log(self):
        org = self.org('Reached', tracker_id='ORG-001')
        person = Contact.objects.create(organization=org, name='Ada', created_by=self.user, updated_by=self.user)
        self.log(org, 'Sent', 5)
        self.log(org, 'meeting', 2, contact=person)
        self.log(org, 'Not on the ladder', 1)
        row = self.client.get('/api/organizations/').data['results'][0]
        self.assertEqual(row['outreach_level'], 3)
        self.assertEqual(str(row['first_touch'])[:10], str((timezone.now() - timedelta(days=5)).date()))
        self.assertEqual(self.client.get(f'/api/organizations/{org.pk}/').data['outreach_level'], 3)
        contact = self.client.get('/api/contacts/').data['results'][0]
        self.assertEqual((contact['organization_tracker_id'], str(contact['last_touched'])[:10]), ('ORG-001', str((timezone.now() - timedelta(days=2)).date())))
        feed = self.client.get('/api/activities/').data['results']
        self.assertEqual({a['organization_tracker_id'] for a in feed}, {'ORG-001'})

    def test_lists_load_larger_pages_up_to_a_limit(self):
        Organization.objects.bulk_create([Organization(name=f'Org {i}', tracker_id=f'ORG-{i:03d}', owner=self.user, created_by=self.user, updated_by=self.user) for i in range(1, 231)])
        self.assertEqual(len(self.client.get('/api/organizations/').data['results']), 50)
        self.assertEqual(len(self.client.get('/api/organizations/?page_size=100&page=2').data['results']), 100)
        self.assertEqual(len(self.client.get('/api/organizations/?page_size=5000').data['results']), 200)

    def test_activity_log_entries_can_be_corrected_and_searched(self):
        org = self.org('Edited Co', tracker_id='ORG-050')
        entry = self.log(org, 'Sent', 3)
        when = (timezone.now() - timedelta(days=1)).replace(microsecond=0)
        response = self.client.patch(f'/api/activities/{entry.pk}/', {'activity_type': 'meeting', 'occurred_at': when.isoformat(), 'milestone': 'Meeting',
                                                                        'notes': 'Met the CFO.', 'next_steps': 'Send NDA'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        entry.refresh_from_db()
        self.assertEqual((entry.activity_type, entry.occurred_at, entry.milestone, entry.notes, entry.next_steps), ('meeting', when, 'Meeting', 'Met the CFO.', 'Send NDA'))
        self.assertEqual(self.client.get('/api/organizations/').data['results'][0]['outreach_level'], 3)
        from .models import AuditEvent
        self.assertTrue(AuditEvent.objects.filter(action='activity.updated', organization=org).exists())
        # Organization and author cannot be changed; dates cannot move into the future; the summary cannot be emptied.
        self.assertEqual(self.client.patch(f'/api/activities/{entry.pk}/', {'author': self.user.pk}, format='json').status_code, 400)
        self.assertEqual(self.client.patch(f'/api/activities/{entry.pk}/', {'occurred_at': (timezone.now() + timedelta(days=2)).isoformat()}, format='json').status_code, 400)
        self.assertEqual(self.client.patch(f'/api/activities/{entry.pk}/', {'notes': ''}, format='json').status_code, 400)
        self.log(self.org('Other Co', tracker_id='ORG-051'), '', 1)
        self.assertEqual([a['organization_name'] for a in self.client.get('/api/activities/?q=ORG-050').data['results']], ['Edited Co'])
        self.assertEqual([a['notes'] for a in self.client.get('/api/activities/?q=cfo').data['results']], ['Met the CFO.'])

    def test_workbook_lead_names_work_as_leads(self):
        self.user.first_name, self.user.last_name = 'Taylor', 'Brooks'
        self.user.save()
        other = User.objects.create_user('other-owner', email='other-owner@example.invalid', approved=True, role='contributor')
        Organization.objects.create(name='Named Lead', legacy_lead='Taylor Brooks', owner=other, created_by=other, updated_by=other)
        Organization.objects.create(name='Other Lead', legacy_lead='Casey Reed', owner=other, created_by=other, updated_by=other)
        Organization.objects.create(name='No Lead', owner=other, created_by=other, updated_by=other)
        names = lambda url: sorted(r['name'] for r in self.client.get(url).data['results'])
        self.assertEqual(names('/api/organizations/?lead=name:Casey%20Reed'), ['Other Lead'])
        self.assertEqual(names('/api/organizations/?lead=none'), ['No Lead'])
        self.assertEqual(names('/api/organizations/?scope=mine'), ['Named Lead'])
        self.assertEqual(self.client.get('/api/options/').data['lead_names'], ['Casey Reed', 'Taylor Brooks'])
        team = self.client.get('/api/dashboard/?scope=team&stage_record_type=all').data['owner_rollup']
        self.assertEqual([(r['name'], r['total']) for r in team], [('Casey Reed', 1), ('Taylor Brooks', 1), ('Unassigned', 1)])
        self.assertEqual(self.client.post('/api/saved-views/', {'name': 'Casey', 'filters': {'lead': 'name:Casey Reed'}}, format='json').status_code, 201)
