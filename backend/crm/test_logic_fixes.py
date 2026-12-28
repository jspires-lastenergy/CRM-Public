"""Regression tests for the pre-launch logic review."""
import io
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from identity.models import User
from crm.models import EmailIntake, Organization


def eml(sender, subject, message_id):
    text = (f'From: {sender}\r\nTo: crm@example.invalid\r\nDate: Thu, 12 Nov 2026 12:00:00 -0600\r\nSubject: {subject}\r\n'
            f'Message-ID: <{message_id}>\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nHello.')
    return {'file': SimpleUploadedFile('mail.eml', text.encode(), content_type='message/rfc822')}


@override_settings(GOOGLE_ALLOWED_DOMAINS=['company.example'])
class PersonalEmailStagingTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user('alice', email='alice@company.example', approved=True, role='contributor')
        self.bob = User.objects.create_user('bob', email='bob@company.example', approved=True, role='contributor')
        self.org = Organization.objects.create(name='Utility Co', owner=self.alice, created_by=self.alice, updated_by=self.alice)
        self.client = APIClient()

    def upload(self, user, sender, subject, message_id):
        self.client.force_login(user)
        response = self.client.post('/api/intake/', eml(sender, subject, message_id), format='multipart')
        self.assertEqual(response.status_code, 201, response.data)
        return response.data['id']

    def test_the_export_only_includes_your_own_email_staging(self):
        from openpyxl import load_workbook
        self.upload(self.alice, 'Ada <ada@customer.example>', 'Alice private thread', 'a1@customer.example')
        self.upload(self.bob, 'Ada <ada@customer.example>', 'Bob thread', 'b1@customer.example')
        book = load_workbook(io.BytesIO(self.client.get('/api/export/backup/').content), read_only=True)
        subjects = {row[2] for row in book['Email intake'].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(subjects, {'Bob thread'})

    def accept(self, pk, **extra):
        response = self.client.post(f'/api/intake/{pk}/', {'version': 1, 'decision': 'accept', 'organization': str(self.org.pk), 'activity_type': 'email'} | extra, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return EmailIntake.objects.get(pk=pk).activity

    def test_accepted_emails_record_who_wrote_them(self):
        reply = self.upload(self.alice, 'Ada <ada@customer.example>', 'Their reply', 'r1@customer.example')
        self.assertEqual(self.accept(reply).direction, 'inbound')
        sent = self.upload(self.alice, 'Alice <alice@company.example>', 'Our proposal', 's1@company.example')
        self.assertEqual(self.accept(sent).direction, 'outbound')
        chosen = self.upload(self.alice, 'Ada <ada@customer.example>', 'Joint call', 'm1@customer.example')
        self.assertEqual(self.accept(chosen, direction='mutual').direction, 'mutual')

    def test_cold_outreach_adds_the_new_contact_when_accepted(self):
        from crm.models import Contact
        sent = self.upload(self.alice, 'Alice <alice@company.example>', 'Intro', 'c1@company.example')
        activity = self.accept(sent, new_contact={'name': 'Ada Lane', 'job_title': 'CFO', 'email': 'ada@utility.example'},
                               next_action={'title': 'Follow up', 'assigned_to': self.alice.pk, 'due_date': '2026-12-31'})
        contact = Contact.objects.get(organization=self.org, email='ada@utility.example')
        self.assertEqual((activity.contact, contact.job_title, contact.created_by), (contact, 'CFO', self.alice))
        self.assertEqual(EmailIntake.objects.get(pk=sent).next_action.contact, contact)
        # The same address again is refused, and nothing from the failed accept is kept.
        again = self.upload(self.alice, 'Alice <alice@company.example>', 'Intro 2', 'c2@company.example')
        response = self.client.post(f'/api/intake/{again}/', {'version': 1, 'decision': 'accept', 'organization': str(self.org.pk), 'new_contact': {'name': 'Ada', 'email': 'ADA@utility.example'}}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('new_contact', response.data)
        self.assertEqual((Contact.objects.filter(organization=self.org).count(), EmailIntake.objects.get(pk=again).status), (1, 'pending'))

    def test_the_people_an_email_went_to_are_offered_as_contacts(self):
        from crm.models import Contact
        Contact.objects.create(organization=self.org, name='Known Person', email='Known@Utility.example', created_by=self.alice, updated_by=self.alice)
        text = '\r\n'.join(['From: Alice <alice@company.example>', 'To: "Lane, Ada" <ada.lane@prospect.example>, known@utility.example',
                            'Cc: Bob <bob@company.example>, crm@example.invalid', 'Date: Thu, 12 Nov 2026 12:00:00 -0600', 'Subject: Intro',
                            'Message-ID: <cold1@company.example>', 'Content-Type: text/plain; charset=utf-8', '', 'Hello.'])
        self.client.force_login(self.alice)
        with self.settings(INTAKE_IMAP_USER='crm@example.invalid'):
            pk = self.client.post('/api/intake/', {'file': SimpleUploadedFile('cold.eml', text.encode(), content_type='message/rfc822')}, format='multipart').data['id']
            detail = self.client.get(f'/api/intake/{pk}/').data
        # Colleagues and the CRM mailbox are left out; someone already in the CRM points to their organization.
        self.assertEqual(detail['people'], [{'name': 'Lane, Ada', 'email': 'ada.lane@prospect.example', 'known': False},
                                            {'name': '', 'email': 'known@utility.example', 'known': True}])
        self.assertEqual(detail['suggested_organizations'], [{'id': str(self.org.pk), 'name': 'Utility Co'}])

    def test_an_inline_forward_keeps_the_original_recipients(self):
        from .mailbox import unwrap_inline
        body = '\n'.join(['FYI', '', '---------- Forwarded message ---------', 'From: Alice <alice@company.example>',
                          'Date: Thu, Nov 19, 2026 at 8:05 AM', 'Subject: Terms', 'To: Jane Doe <jane@customer.example>', '', 'Hello'])
        values = unwrap_inline({'body': body, 'sender': 'robin@company.example', 'subject': 'Fwd', 'occurred_at': timezone.now(), 'recipients': [{'name': '', 'email': 'crm@example.invalid'}]})
        self.assertEqual(values['recipients'], [{'name': 'Jane Doe', 'email': 'jane@customer.example'}])


class ForwardedSenderTests(TestCase):
    def test_outlook_from_lines_give_the_original_address(self):
        from .mailbox import unwrap_inline
        for line, address in [('From: Doe, Jane <Jane@Customer.example>', 'jane@customer.example'),
                              ('*From:* Jane Doe [mailto:jane@customer.example]', 'jane@customer.example'),
                              ('From: Jane Doe <jane@customer.example>', 'jane@customer.example')]:
            body = f'FYI\n\n-----Original Message-----\n{line}\nSent: Thursday, November 19, 2026 8:05 AM\nSubject: Terms\n\nHello'
            values = unwrap_inline({'body': body, 'sender': 'robin@company.example', 'subject': 'Fwd', 'occurred_at': timezone.now()})
            self.assertEqual(values['sender'], address, line)


class RemovedUserTests(TestCase):
    def test_a_removed_user_cannot_be_switched_back_on_without_being_restored(self):
        admin = User.objects.create_user('boss', email='boss@example.invalid', approved=True, role='administrator')
        gone = User.objects.create_user('gone', email='gone@example.invalid', approved=False, is_active=False, role='viewer', removed_at=timezone.now())
        client = APIClient(); client.force_login(admin)
        response = client.patch(f'/api/users/{gone.pk}/', {'version': gone.access_version, 'is_active': True, 'approved': True}, format='json')
        self.assertEqual(response.status_code, 404)
        gone.refresh_from_db()
        self.assertFalse(gone.is_active)
