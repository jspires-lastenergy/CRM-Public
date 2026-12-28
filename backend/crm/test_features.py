import io
import uuid
from datetime import timedelta
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from identity.models import User
from crm.models import Organization, Contact, NextAction, StageHistory, AuditEvent, ImportBatch, ExternalReference, EmailIntake, Activity
from crm.feature_services import business_today


class FeatureTests(TestCase):
    def setUp(self):
        self.writer = User.objects.create_user('features', email='features@example.invalid', approved=True, role='contributor')
        self.viewer = User.objects.create_user('reader', email='reader@example.invalid', approved=True, role='viewer')
        self.client = APIClient()
        self.client.force_login(self.writer)
        self.org = Organization.objects.create(name='Feature Company', owner=self.writer, created_by=self.writer, updated_by=self.writer)
        self.other = Organization.objects.create(name='Other Company', owner=self.writer, created_by=self.writer, updated_by=self.writer)

    def contact(self, **overrides):
        data = {'organization': str(self.org.pk), 'name': 'Test Contact', 'email': 'contact@example.invalid'} | overrides
        return self.client.post('/api/contacts/', data, format='json')

    def action(self, **overrides):
        data = {'organization': str(self.org.pk), 'title': 'Follow up', 'assigned_to': self.writer.pk, 'due_date': str(business_today()), 'request_id': str(uuid.uuid4())} | overrides
        return self.client.post('/api/actions/', data, format='json')

    def test_pilot_stages_and_existing_records_unclassified(self):
        stages = self.client.get('/api/stages/').data
        self.assertEqual([s['name'] for s in stages], ['N/A', 'Reached Out', 'Engaged', 'Not Interested', 'Qualified', 'Closed', 'On Hold'])
        self.assertEqual(self.org.stage_id, 'unclassified')
        response = self.client.patch(f'/api/organizations/{self.org.pk}/', {'stage': 'engaged', 'version': 1}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        history = StageHistory.objects.get(organization=self.org)
        self.assertEqual((history.previous_stage_id, history.stage_id, history.actor_id), ('unclassified', 'engaged', self.writer.pk))
        stale = self.client.patch(f'/api/organizations/{self.org.pk}/', {'stage': 'closed', 'version': 1}, format='json')
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(StageHistory.objects.count(), 1)

    def test_contact_creation_normalization_duplicates_and_version(self):
        response = self.contact(email='CONTACT@example.invalid')
        self.assertEqual(response.status_code, 201, response.data)
        pk = response.data['id']
        self.assertEqual(response.data['email'], 'contact@example.invalid')
        self.assertEqual(self.contact().status_code, 400)
        self.assertEqual(self.contact(organization=str(self.other.pk)).status_code, 201)
        self.assertEqual(self.client.patch(f'/api/contacts/{pk}/', {'job_title': 'Director', 'version': 1}, format='json').status_code, 200)
        self.assertEqual(self.client.patch(f'/api/contacts/{pk}/', {'name': 'Stale', 'version': 1}, format='json').status_code, 409)
        self.assertEqual(self.client.patch(f'/api/contacts/{pk}/', {'organization': str(self.other.pk), 'version': 2}, format='json').status_code, 400)
        self.assertTrue(AuditEvent.objects.filter(action='contact.updated').exists())

    def test_action_attribution_completion_reopen_and_retry(self):
        response = self.action()
        self.assertEqual(response.status_code, 201, response.data)
        item = NextAction.objects.get(pk=response.data['id'])
        self.assertEqual(item.created_by_id, self.writer.pk)
        payload = {'organization': str(self.org.pk), 'title': 'Follow up', 'assigned_to': self.writer.pk, 'due_date': str(business_today()), 'request_id': str(item.request_id)}
        self.assertEqual(self.client.post('/api/actions/', payload, format='json').status_code, 200)
        self.assertEqual(NextAction.objects.count(), 1)
        url = f'/api/actions/{item.pk}/'
        result = self.client.patch(url, {'status': 'completed', 'version': 1}, format='json')
        self.assertEqual(result.status_code, 200)
        self.assertIsNotNone(result.data['completed_at'])
        completed_at = result.data['completed_at']
        edited = self.client.patch(url, {'title': 'Updated title', 'version': 2}, format='json')
        self.assertEqual(edited.data['completed_at'], completed_at)
        self.assertEqual(self.client.patch(url, {'status': 'open', 'version': 1}, format='json').status_code, 409)
        self.assertEqual(self.client.patch(url, {'status': 'open', 'version': 3}, format='json').status_code, 200)
        item.refresh_from_db()
        self.assertIsNone(item.completed_at)

    def test_contact_cannot_cross_organization_in_action_or_activity(self):
        contact = self.contact().data
        self.assertEqual(self.action(organization=str(self.other.pk), contact=contact['id']).status_code, 400)
        result = self.client.post(f'/api/organizations/{self.other.pk}/activities/', {'contact': contact['id'], 'activity_type': 'call', 'occurred_at': timezone.now().isoformat(), 'notes': 'No', 'request_id': str(uuid.uuid4())}, format='json')
        self.assertEqual(result.status_code, 400)

    def test_action_validation_disabled_assignee_and_protected_fields(self):
        for data in [{'title': '  '}, {'due_date': 'bad'}, {'assigned_to': 999999}, {'status': 'bad'}, {'completed_at': timezone.now().isoformat()}]:
            self.assertEqual(self.action(**data).status_code, 400, data)
        self.viewer.is_active = False
        self.viewer.save()
        self.assertEqual(self.action(assigned_to=self.viewer.pk).status_code, 400)

    def test_reports_filters_and_next_due_reconcile(self):
        yesterday = business_today() - timedelta(days=1)
        self.action(due_date=str(yesterday))
        self.action(due_date=str(business_today() + timedelta(days=2)))
        self.action(organization=str(self.other.pk), status='completed')
        result = self.client.get('/api/reports/').data
        self.assertEqual((result['organizations'], result['open_actions'], result['overdue_actions'], result['due_next_seven_days']), (2, 2, 1, 1))
        self.assertEqual(sum(row['count'] for row in result['by_stage']), 2)
        # An overdue next-step task puts the organization under Needs Follow-Up, not the Reply Due "Overdue" filter.
        self.assertEqual(self.client.get('/api/organizations/?follow_up=overdue').data['count'], 0)
        rows = self.client.get('/api/organizations/?stale=true').data['results']
        self.assertIn(str(self.org.pk), [row['id'] for row in rows])
        self.assertEqual(next(row for row in rows if row['id'] == str(self.org.pk))['next_due_date'], str(yesterday))
        self.assertEqual(self.client.get('/api/organizations/?follow_up=none').data['count'], 1)
        self.assertEqual(self.client.get('/api/actions/?overdue=true').data['count'], 1)
        self.assertEqual(self.client.get('/api/organizations/?owner=bad').status_code, 400)
        self.assertEqual(self.client.get('/api/contacts/?organization=bad').status_code, 400)

    def test_overdue_filter_lists_what_the_dashboard_tile_counts(self):
        yesterday = business_today() - timedelta(days=1)
        def org(name, status, due):
            return Organization.objects.create(name=name, owner=self.writer, created_by=self.writer, updated_by=self.writer,
                                               follow_up_date=due, legacy_fields={'Status': status} if status is not None else {})
        expected = {str(org('Past Due', 'Active', yesterday).pk), str(org('No Status', None, yesterday).pk), str(org('Spaced', ' Target ', yesterday).pk)}
        org('Lost', 'Lost', yesterday); org('Padded Hold', ' On Hold ', yesterday); org('Due Today', 'Active', business_today())
        tile = next(r for r in self.client.get('/api/dashboard/').data['owner_summary'] if r['name'] == 'Team')['overdue']
        rows = self.client.get('/api/organizations/?follow_up=overdue').data['results']
        self.assertEqual({row['id'] for row in rows}, expected)
        self.assertEqual(tile, len(expected))
        self.assertTrue(all(row['workbook']['overdue'] for row in rows))

    def test_viewer_reads_but_cannot_mutate_or_access_intake_imports(self):
        contact = self.contact().data
        action = self.action().data
        self.client.force_login(self.viewer)
        for url in ['/api/contacts/', '/api/actions/', '/api/reports/', '/api/stages/']:
            self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.contact(email='other@example.invalid').status_code, 403)
        self.assertEqual(self.action().status_code, 403)
        self.assertEqual(self.client.patch(f"/api/contacts/{contact['id']}/", {'name': 'No', 'version': 1}).status_code, 403)
        self.assertEqual(self.client.patch(f"/api/actions/{action['id']}/", {'status': 'completed', 'version': 1}).status_code, 403)
        self.assertEqual(self.client.get('/api/intake/').status_code, 403)
        self.assertEqual(self.client.post('/api/imports/inspect/', {}).status_code, 403)

    def test_saved_views_are_private_and_available_to_viewers(self):
        self.client.force_login(self.viewer)
        response = self.client.post('/api/saved-views/', {'name': 'Overdue', 'filters': {'follow_up': 'overdue'}}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(self.client.post('/api/saved-views/', {'name': 'Bad', 'filters': {'role': 'administrator'}}, format='json').status_code, 400)
        self.client.force_login(self.writer)
        self.assertEqual(self.client.get('/api/saved-views/').data, [])
        self.assertEqual(self.client.delete(f"/api/saved-views/{response.data['id']}/").status_code, 404)

    def test_anonymous_and_disabled_sessions_rejected_for_new_features(self):
        for logout in [False, True]:
            if logout:
                self.client.logout()
            else:
                self.writer.approved = False
                self.writer.save()
            for url in ['/api/actions/', '/api/contacts/', '/api/reports/', '/api/saved-views/', '/api/intake/']:
                self.assertEqual(self.client.get(url).status_code, 403)

    def inspect(self, text='Company,Site,Owner,Record ID\nNew Import,https://example.com,features@example.invalid,hubspot-1\n'):
        return self.client.post('/api/imports/inspect/', {'source': 'HubSpot pilot', 'file': SimpleUploadedFile('export.csv', text.encode(), content_type='text/csv')}, format='multipart')

    def test_import_map_preview_commit_provenance_and_replay(self):
        upload = self.inspect()
        self.assertEqual(upload.status_code, 201, upload.data)
        batch = upload.data['id']
        self.assertEqual(Organization.objects.count(), 2)
        mapping = {'name': 'Company', 'website': 'Site', 'owner_email': 'Owner', 'source_id': 'Record ID'}
        preview = self.client.post(f'/api/imports/{batch}/preview/', {'mapping': mapping, 'default_owner': self.writer.pk}, format='json')
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(preview.data['plan'][0]['action'], 'create')
        result = self.client.post(f'/api/imports/{batch}/commit/', {}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data['result_count'], 1)
        reference = ExternalReference.objects.get()
        self.assertEqual(reference.external_id, 'hubspot-1')
        sources = self.client.get(f'/api/organizations/{reference.organization_id}/sources/')
        self.assertEqual(sources.data[0]['external_id'], 'hubspot-1')
        self.assertEqual(Organization.objects.count(), 3)
        self.assertEqual(self.client.post(f'/api/imports/{batch}/commit/', {}, format='json').status_code, 200)
        self.assertEqual(Organization.objects.count(), 3)
        self.assertEqual(self.inspect().data['status'], 'committed')

    def test_import_errors_duplicates_and_no_partial_commit(self):
        upload = self.inspect('Company,Site\nFeature Company,https://example.com\nBad,javascript:no\nGood,https://example.com\n').data
        result = self.client.post(f"/api/imports/{upload['id']}/preview/", {'mapping': {'name': 'Company', 'website': 'Site'}, 'default_owner': self.writer.pk}, format='json')
        # Feature Company exists without a website, so the file fills it in rather than adding a duplicate.
        self.assertEqual([r['action'] for r in result.data['plan']], ['update', 'error', 'create'])
        self.assertEqual(self.client.post(f"/api/imports/{upload['id']}/commit/", {}, format='json').status_code, 400)
        self.assertEqual(Organization.objects.count(), 2)

    def test_import_rechecks_changes_since_preview(self):
        batch = self.inspect().data['id']
        self.client.post(f'/api/imports/{batch}/preview/', {'mapping': {'name': 'Company'}, 'default_owner': self.writer.pk}, format='json')
        Organization.objects.create(name='New Import', owner=self.writer, created_by=self.writer, updated_by=self.writer)
        self.assertEqual(self.client.post(f'/api/imports/{batch}/commit/', {}, format='json').status_code, 409)

    def test_null_characters_are_rejected_before_database_write(self):
        self.assertEqual(self.inspect('Company\nBad\x00name\n').status_code, 400)
        self.assertEqual(self.eml('Meeting\x00notes').status_code, 400)

    def test_import_mapping_and_file_limits(self):
        batch = self.inspect().data['id']
        for mapping in [{}, {'name': 'Absent'}, {'name': 'Company', 'website': 'Company'}]:
            self.assertEqual(self.client.post(f'/api/imports/{batch}/preview/', {'mapping': mapping, 'default_owner': self.writer.pk}, format='json').status_code, 400)
        self.assertEqual(self.inspect('Company,Company\nA,B\n').status_code, 400)
        self.assertEqual(self.inspect('Company\n'+'A\n'*501).status_code, 201)
        self.assertEqual(self.inspect('Company\n'+'A\n'*10001).status_code, 400)

    def test_xlsx_import_and_formula_rejection(self):
        from openpyxl import Workbook
        book = Workbook()
        book.active.append(['Company'])
        book.active.append(['Excel Company'])
        buffer = io.BytesIO()
        book.save(buffer)
        response = self.client.post('/api/imports/inspect/', {'source': 'Excel', 'file': SimpleUploadedFile('data.xlsx', buffer.getvalue())}, format='multipart')
        self.assertEqual(response.status_code, 201, response.data)
        book.active['A2'] = '=1+1'
        buffer = io.BytesIO()
        book.save(buffer)
        response = self.client.post('/api/imports/inspect/', {'source': 'Excel', 'file': SimpleUploadedFile('data.xlsx', buffer.getvalue())}, format='multipart')
        self.assertEqual(response.status_code, 400)

    def eml(self, body='Meeting notes.\nNext action: Send proposal\nFollow-up: 2026-12-01', html=False):
        text = 'From: Contact <contact@example.invalid>\r\nTo: intake@example.invalid\r\nDate: Thu, 12 Nov 2026 12:00:00 -0600\r\nSubject: Pilot meeting\r\nMessage-ID: <pilot@example.invalid>\r\nContent-Type: text/' + ('html' if html else 'plain') + '; charset=utf-8\r\n\r\n' + body
        return self.client.post('/api/intake/', {'file': SimpleUploadedFile('meeting.eml', text.encode(), content_type='message/rfc822')}, format='multipart')

    def test_email_upload_preview_and_accept_creates_activity_and_action_once(self):
        contact = self.contact().data
        response = self.eml()
        self.assertEqual(response.status_code, 201, response.data)
        pk = response.data['id']
        self.assertFalse(Activity.objects.exists())
        details = self.client.get(f'/api/intake/{pk}/').data
        self.assertEqual(details['suggested_organizations'][0]['id'], str(self.org.pk))
        self.assertEqual(details['suggested_action']['title'], 'Send proposal')
        self.assertEqual(details['owner_name'], self.writer.username)
        data = {'version': 1, 'decision': 'accept', 'organization': str(self.org.pk), 'contact': contact['id'], 'activity_type': 'meeting', 'milestone': 'Meeting',
                'next_action': {'title': 'Send proposal', 'assigned_to': self.writer.pk, 'due_date': '2026-12-01'}}
        # A colleague reviews it; the employee who brought the email in stays its Owner, and the milestone moves the outreach columns.
        reviewer = User.objects.create_user('reviewer', email='reviewer@example.invalid', approved=True, role='administrator')
        self.client.force_login(reviewer)
        accepted = self.client.post(f'/api/intake/{pk}/', data, format='json')
        self.assertEqual(accepted.status_code, 200, accepted.data)
        self.assertEqual(str(accepted.data['organization']), str(self.org.pk))
        self.assertEqual((Activity.objects.count(), NextAction.objects.count()), (1, 1))
        activity = Activity.objects.get()
        self.assertEqual((activity.milestone, activity.performed_by, activity.author), ('Meeting', self.writer, reviewer))
        self.assertEqual(self.client.get(f'/api/organizations/{self.org.pk}/').data['workbook']['outreach_level'], 3)
        self.client.force_login(self.writer)
        self.assertEqual(self.client.post(f'/api/intake/{pk}/', data, format='json').status_code, 409)
        self.assertEqual(self.eml().data['id'], pk)
        duplicate = self.eml(body='Changed wrapping with same message ID')
        self.assertEqual(duplicate.data['id'], pk)
        self.assertEqual(EmailIntake.objects.count(), 1)
        self.assertEqual(EmailIntake.objects.get().reviewed_by_id, reviewer.pk)

    def test_email_staging_is_personal_and_administrators_can_see_the_team(self):
        pk = self.eml().data['id']
        colleague = User.objects.create_user('colleague', email='colleague@example.invalid', approved=True, role='contributor')
        admin = User.objects.create_user('staging-admin', email='staging-admin@example.invalid', approved=True, role='administrator')
        ids = lambda query='': [item['id'] for item in self.client.get('/api/intake/' + query).data['results']]
        self.assertEqual(ids(), [pk])
        # Another contributor cannot list, open, review or re-upload their way to it, even asking for the team scope.
        self.client.force_login(colleague)
        self.assertEqual((ids(), ids('?scope=team')), ([], []))
        self.assertEqual(self.client.get(f'/api/intake/{pk}/').status_code, 404)
        self.assertEqual(self.client.post(f'/api/intake/{pk}/', {'version': 1, 'decision': 'dismiss'}, format='json').status_code, 404)
        # Bringing in the same email gives the colleague their own copy, marked so they know to dismiss it.
        again = self.eml()
        self.assertEqual(again.status_code, 201)
        self.assertNotEqual(again.data['id'], pk)
        self.assertEqual((again.data['copy_of_name'], again.data['copy_of_status']), (self.writer.username, 'pending'))
        self.assertEqual(self.eml().data['id'], again.data['id'])  # A second try changes nothing.
        self.assertEqual(ids(), [again.data['id']])
        copy = again.data['id']
        # Administrators see their own by default and everyone's with the Team scope, and can review them.
        self.client.force_login(admin)
        self.assertEqual((ids(), set(ids('?scope=team'))), ([], {pk, copy}))
        self.assertEqual(self.client.get(f'/api/intake/{pk}/').data['owner_name'], self.writer.username)
        self.assertEqual(self.client.get('/api/intake/?scope=everyone').status_code, 400)
        self.client.force_login(self.writer)

    def test_email_invalid_action_rolls_back_entire_acceptance(self):
        pk = self.eml().data['id']
        response = self.client.post(f'/api/intake/{pk}/', {'version': 1, 'decision': 'accept', 'organization': str(self.org.pk), 'next_action': {'title': 'No due date', 'assigned_to': self.writer.pk}}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Activity.objects.exists())
        self.assertEqual(EmailIntake.objects.get().status, 'pending')

    def test_dismissed_email_can_be_restored_and_only_administrators_delete_it(self):
        pk = self.eml().data['id']
        post = lambda body: self.client.post(f'/api/intake/{pk}/', body, format='json')
        self.assertEqual(post({'version': 1, 'decision': 'restore'}).status_code, 409)  # Only dismissed messages.
        self.assertEqual(post({'version': 1, 'decision': 'dismiss'}).status_code, 200)
        self.assertEqual(self.client.delete(f'/api/intake/{pk}/').status_code, 403)  # Contributors cannot delete.
        restored = post({'version': 2, 'decision': 'restore'})  # Whoever dismissed it can restore it.
        self.assertEqual((restored.status_code, restored.data['status'], restored.data['reviewed_by']), (200, 'pending', None))
        admin = User.objects.create_user('intake-admin', email='intake-admin@example.invalid', approved=True, role='administrator')
        self.client.force_login(admin)
        self.assertEqual(self.client.delete(f'/api/intake/{pk}/').status_code, 409)  # Dismiss first.
        self.assertEqual(post({'version': 3, 'decision': 'dismiss'}).status_code, 200)
        self.client.force_login(self.writer)
        self.assertEqual(post({'version': 4, 'decision': 'restore'}).status_code, 403)  # Dismissed by someone else.
        self.client.force_login(admin)
        self.assertEqual(self.client.delete(f'/api/intake/{pk}/').status_code, 204)
        self.assertFalse(EmailIntake.objects.filter(pk=pk).exists())

    def test_email_pictures_and_documents_are_kept_and_move_onto_the_activity(self):
        from email.message import EmailMessage
        from .models import ReportAttachment
        message = EmailMessage()
        message['From'], message['To'], message['Subject'] = 'Ada <ada@example.invalid>', 'crm@example.invalid', 'Site photos'
        message['Date'], message['Message-ID'] = 'Thu, 12 Nov 2026 12:00:00 -0600', '<photos@example.invalid>'
        message.set_content('Photos attached.')
        message.add_alternative('<p>Photos attached.</p><img src="cid:logo">', subtype='html')
        png = b'\x89PNG\r\n\x1a\n'
        message.get_payload()[1].add_related(png + b'0' * 100, 'image', 'png', cid='<logo>')  # A signature logo: skipped.
        message.add_attachment(png + b'0' * 20000, 'image', 'png', filename='site.png')
        message.add_attachment(b'%PDF-1.4 plan', 'application', 'pdf', filename='plan.pdf')
        message.add_attachment(b'MZ program', 'application', 'octet-stream', filename='setup.exe')  # Not an allowed type.
        message.add_attachment(b'not a png', 'image', 'png', filename='fake.png')  # Content does not match.
        staged = self.client.post('/api/intake/', {'file': SimpleUploadedFile('photos.eml', message.as_bytes(), content_type='message/rfc822')}, format='multipart')
        self.assertEqual(staged.status_code, 201, staged.data)
        self.assertEqual([f['filename'] for f in staged.data['files']], ['site.png', 'plan.pdf'])
        file_id = staged.data['files'][0]['id']
        self.assertEqual(self.client.get(f'/api/attachments/{file_id}/').status_code, 200)
        # A file kept from an email cannot be attached to another activity by hand.
        other = User.objects.create_user('files-other', email='files-other@example.invalid', approved=True, role='contributor')
        self.client.force_login(other)
        self.assertEqual(self.client.get(f'/api/attachments/{file_id}/').status_code, 404)
        self.client.force_login(self.writer)
        accepted = self.client.post(f"/api/intake/{staged.data['id']}/", {'version': 1, 'decision': 'accept', 'organization': str(self.org.pk), 'activity_type': 'email', 'notes': 'Photos'}, format='json')
        self.assertEqual(accepted.status_code, 200, accepted.data)
        self.assertEqual(ReportAttachment.objects.filter(activity_id=accepted.data['activity']).count(), 2)

    def test_email_html_text_only_dismiss_and_malformed_input(self):
        result = self.eml('<p>Meeting</p><script>BAD SCRIPT</script><img src="https://invalid.example/tracker"/>', html=True)
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.data['body'], 'Meeting')
        pk = result.data['id']
        self.assertEqual(self.client.post(f'/api/intake/{pk}/', {'version': 1, 'decision': 'dismiss'}, format='json').status_code, 200)
        self.assertFalse(Activity.objects.exists())
        self.assertEqual(self.client.post(f'/api/intake/{pk}/', [], format='json').status_code, 400)
        invalid = self.client.post('/api/intake/', {'file': SimpleUploadedFile('bad.eml', b'Not an email')}, format='multipart')
        self.assertEqual(invalid.status_code, 400)


class OutlookMessageTests(TestCase):
    """Email Staging accepts Outlook .msg files as well as .eml."""
    def setUp(self):
        self.user = User.objects.create_user('msg-writer', email='msg@example.invalid', approved=True, role='contributor')
        self.client = APIClient(); self.client.force_login(self.user)
        self.org = Organization.objects.create(name='Ada Company', owner=self.user, created_by=self.user, updated_by=self.user)
        Contact.objects.create(organization=self.org, name='Ada', email='ada@example.invalid', created_by=self.user, updated_by=self.user)

    def test_outlook_message_is_staged_like_an_eml(self):
        from pathlib import Path
        raw = (Path(__file__).parent / 'fixtures' / 'outlook-sample.msg').read_bytes()
        response = self.client.post('/api/intake/', {'file': SimpleUploadedFile('Site visit.msg', raw)}, format='multipart')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual((response.data['sender'], response.data['subject']), ('ada@example.invalid', 'UX Staging Test - Site visit follow-up'))
        self.assertIn('Thanks for the site visit.\nNext action: Send the term sheet', response.data['body'])
        detail = self.client.get(f"/api/intake/{response.data['id']}/").data
        self.assertEqual(detail['suggested_organizations'], [{'id': str(self.org.pk), 'name': 'Ada Company'}])
        self.assertEqual(detail['suggested_action'], {'title': 'Send the term sheet', 'due_date': '2026-12-05'})
        # The same file again returns the staged item rather than a duplicate.
        again = self.client.post('/api/intake/', {'file': SimpleUploadedFile('copy.msg', raw)}, format='multipart')
        self.assertEqual((again.status_code, again.data['id']), (200, response.data['id']))

    def test_unreadable_and_undated_messages_are_rejected_clearly(self):
        bad = self.client.post('/api/intake/', {'file': SimpleUploadedFile('bad.msg', b'not an outlook file')}, format='multipart')
        self.assertEqual(bad.status_code, 400)
        self.assertIn('Outlook', str(bad.data))
        other = self.client.post('/api/intake/', {'file': SimpleUploadedFile('note.txt', b'hello')}, format='multipart')
        self.assertIn('.msg', str(other.data))

    def test_reader_uses_html_body_and_ignores_exchange_paths(self):
        import struct
        from datetime import datetime, timezone as tz
        from rest_framework.exceptions import ValidationError
        from crm.msg_reader import read_msg
        from crm.intake import finish_message
        filetime = int((datetime(2026, 11, 2, 9, 0, tzinfo=tz.utc) - datetime(1601, 1, 1, tzinfo=tz.utc)).total_seconds() * 10**7)
        streams = {
            '__substg1.0_0037001F': 'Board intro'.encode('utf-16-le'),
            '__substg1.0_0C1F001F': '/O=EXCHANGELABS/OU=EXCHANGE ADMINISTRATIVE GROUP/CN=RECIPIENTS/CN=ADA'.encode('utf-16-le'),
            '__substg1.0_10130102': b'<p>Hello<script>x</script></p><p>Agenda</p>',
            '__properties_version1.0': b'\0' * 32 + struct.pack('<IIQ', 0x0E060040, 0, filetime),
        }
        fake = type('Ole', (), {'exists': lambda self, n: n in streams, 'get_size': lambda self, n: len(streams[n]),
                                'openstream': lambda self, n: __import__('io').BytesIO(streams[n])})()
        values = finish_message(read_msg(fake))
        self.assertEqual((values['sender'], values['subject'], values['body'], values['occurred_at'].isoformat()), ('', 'Board intro', 'Hello\nAgenda', '2026-11-02T09:00:00+00:00'))
        del streams['__properties_version1.0']
        with self.assertRaisesRegex(ValidationError, 'sent or received date'):
            finish_message(read_msg(fake))


class IntakeMailboxTests(TestCase):
    """Emails forwarded to the CRM mailbox are staged for the approved employee who forwarded them."""
    def setUp(self):
        from identity.models import User
        self.employee = User.objects.create_user('forwarder', email='robin@company.example', approved=True, role='contributor')
        User.objects.create_user('looker', email='viewer@company.example', approved=True, role='viewer')

    def forward(self, sender, body, subject='Fwd: Site visit', attach=None, message_id='<fwd-1@company.example>', auth=None):
        from email.message import EmailMessage
        msg = EmailMessage()
        msg['From'], msg['To'], msg['Subject'], msg['Date'], msg['Message-ID'] = sender, 'crm@company.example', subject, 'Tue, 24 Nov 2026 10:00:00 -0600', message_id
        if auth:
            msg['Authentication-Results'] = auth
        msg.set_content(body)
        if attach is not None:
            msg.add_attachment(attach)
        return msg.as_bytes()

    def mailbox(self, messages):
        test = self

        class FakeIMAP:
            def __init__(self, host, port, timeout):
                self.seen = []
                test.client = self

            def login(self, user, password):
                pass

            def select(self, name):
                self.folder = name
                return ('NO', [b'unknown folder']) if name == '"Missing"' else ('OK', [b'1'])

            def uid(self, command, *args):
                if command == 'SEARCH':
                    return 'OK', [b' '.join(str(i).encode() for i in range(1, len(messages) + 1))]
                if command == 'FETCH':
                    return 'OK', [(b'1 (BODY[] {1})', messages[int(args[0]) - 1]), b')']
                self.seen.append(args[0])
                return 'OK', []

            def logout(self):
                pass
        return FakeIMAP

    @override_settings(GOOGLE_ALLOWED_DOMAINS=['company.example'])
    def test_forwards_from_approved_employees_are_staged_with_the_original_details(self):
        from email.message import EmailMessage
        from .mailbox import poll
        original = EmailMessage()
        original['From'], original['Subject'], original['Date'], original['Message-ID'] = 'Ada <ada@customer.example>', 'Power for the campus', 'Mon, 23 Nov 2026 09:15:00 -0600', '<orig-1@customer.example>'
        original.set_content('Can we talk about the proposal next week?')
        gmail_inline = ('Notes from the call.\n\n---------- Forwarded message ---------\nFrom: Grace Hopper <grace@utility.example>\n'
                        'Date: Fri, Nov 20, 2026 at 3:30 PM\nSubject: Interconnection timeline\nTo: Robin <robin@company.example>\n\nWe expect a study in Q1.')
        # Outlook's plain-text part bolds the labels, and newsletters pad their preview with invisible characters.
        outlook_inline = ('FYI͏­\n\n*From:* Alan Turing <alan@bank.example>\n*Sent:* Thursday, November 19, 2026 8:05 AM\n*To:* Robin\n'
                          '*Subject:* Term sheet\n\nDraft attached.')
        messages = [
            self.forward('Robin <robin@company.example>', gmail_inline),
            self.forward('Robin <robin@company.example>', 'See below', attach=original, message_id='<fwd-2@company.example>'),
            self.forward('Robin <ROBIN@company.example>', outlook_inline, message_id='<fwd-3@company.example>'),
            self.forward('Robin <robin@company.example>', gmail_inline),  # Same message forwarded twice.
            self.forward('Stranger <someone@elsewhere.example>', 'Buy now', message_id='<spam@elsewhere.example>'),
            self.forward('Viewer <viewer@company.example>', 'Read only', message_id='<view@company.example>'),
            self.forward('Robin <robin@company.example>', 'Spoofed', message_id='<spoof@company.example>', auth='mx.google.com; dmarc=fail'),
        ]
        counts = poll(connect=self.mailbox(messages))
        self.assertEqual(counts, {'staged': 3, 'duplicate': 1, 'rejected': 3})
        self.assertEqual(len(self.client.seen), 7)  # Every processed message is marked read.
        staged = {i.subject: i for i in EmailIntake.objects.all()}
        self.assertEqual(set(staged), {'Interconnection timeline', 'Power for the campus', 'Term sheet'})
        self.assertEqual({i.uploaded_by_id for i in staged.values()}, {self.employee.pk})
        self.assertEqual((staged['Interconnection timeline'].sender, staged['Interconnection timeline'].occurred_at.isoformat()), ('grace@utility.example', '2026-11-20T21:30:00+00:00'))
        self.assertIn('Notes from the call.', staged['Interconnection timeline'].body)
        self.assertEqual((staged['Power for the campus'].sender, staged['Power for the campus'].body), ('ada@customer.example', 'Can we talk about the proposal next week?'))
        self.assertEqual(staged['Term sheet'].sender, 'alan@bank.example')
        self.assertTrue(staged['Term sheet'].body.startswith('FYI\n\n*From:*'))
        self.assertTrue(all(i.status == 'pending' for i in staged.values()))

    @override_settings(DEFAULT_FROM_EMAIL='CRM <noreplycrm@company.example>', INTAKE_IMAP_USER='crm@company.example', INTAKE_IMAP_FOLDER='INBOX')
    def test_replies_to_the_no_reply_address_are_not_staged(self):
        from .mailbox import poll
        reply = self.forward('Robin <robin@company.example>', 'Thanks', message_id='<reply@company.example>')
        reply = reply.replace(b'To: crm@company.example', b'To: CRM <noreplycrm@company.example>')
        # Forwarded to the mailbox's plus address (another environment's folder) with the alias copied: still a forward.
        plus = self.forward('Robin <robin@company.example>', 'See below', message_id='<plus@company.example>')
        plus = plus.replace(b'To: crm@company.example', b'To: crm+staging@company.example, noreplycrm@company.example')
        self.assertEqual(poll(connect=self.mailbox([reply, plus])), {'staged': 1, 'duplicate': 0, 'rejected': 1})
        self.assertEqual(self.client.folder, 'INBOX')

    def test_long_forwards_are_staged_shortened(self):
        from .mailbox import poll
        newsletter = self.forward('Robin <robin@company.example>', 'Worth a read.\n\n' + 'Paragraph of news.\n' * 2000, message_id='<long@company.example>')
        self.assertEqual(poll(connect=self.mailbox([newsletter])), {'staged': 1, 'duplicate': 0, 'rejected': 0})
        body = EmailIntake.objects.get().body
        self.assertLessEqual(len(body), 10000)
        self.assertTrue(body.startswith('Worth a read.') and body.endswith('longer than 10,000 characters.]'))

    def test_each_environment_reads_its_own_folder(self):
        from .mailbox import poll
        with override_settings(INTAKE_IMAP_FOLDER='CRM Staging'):
            poll(connect=self.mailbox([]))
            self.assertEqual(self.client.folder, '"CRM Staging"')
        with override_settings(INTAKE_IMAP_FOLDER='Missing'), self.assertRaisesMessage(RuntimeError, 'Mailbox folder "Missing" was not found'):
            poll(connect=self.mailbox([]))

    @override_settings(INTAKE_IMAP_ENABLED=False)
    def test_command_explains_when_the_mailbox_is_not_enabled(self):
        from django.core.management import call_command, CommandError
        with self.assertRaisesMessage(CommandError, 'not enabled'):
            call_command('poll_intake_mailbox')


class EmailCopyTests(IntakeMailboxTests):
    @override_settings(GOOGLE_ALLOWED_DOMAINS=['company.example'])
    def test_a_colleague_forwarding_the_same_email_gets_a_marked_copy(self):
        from identity.models import User
        from .mailbox import poll
        User.objects.create_user('second', email='sam@company.example', approved=True, role='contributor')
        inline = ('---------- Forwarded message ---------\nFrom: Grace Hopper <grace@utility.example>\n'
                  'Date: Fri, Nov 20, 2026 at 3:30 PM\nSubject: Interconnection timeline\n\nWe expect a study in Q1.')
        counts = poll(connect=self.mailbox([
            self.forward('Robin <robin@company.example>', inline, message_id='<a@company.example>'),
            # Each forward has its own Message-ID; the quoted original is what identifies the email.
            self.forward('Sam <sam@company.example>', 'Seen this?\n\n' + inline, message_id='<b@company.example>'),
            self.forward('Sam <sam@company.example>', inline, message_id='<c@company.example>'),
        ]))
        self.assertEqual(counts, {'staged': 2, 'duplicate': 1, 'rejected': 0})
        original = EmailIntake.objects.get(copy_of__isnull=True)
        copy = EmailIntake.objects.get(copy_of=original)
        self.assertEqual((original.uploaded_by.username, copy.uploaded_by.username), ('forwarder', 'second'))
