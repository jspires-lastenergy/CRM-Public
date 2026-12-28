import base64
import time
import uuid
from datetime import timedelta
from email import message_from_bytes
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

from allauth.socialaccount.models import SocialAccount
from cryptography.fernet import Fernet
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from requests.exceptions import Timeout
from rest_framework.test import APIClient

from crm.models import Activity, Contact, Organization, ReportDelivery
from crm.reporting import dispatch_delivery
from identity.gmail import SEND_SCOPE, cipher, SESSION_KEY
from identity.models import GmailConnection, User


def response(status=200, **data):
    return SimpleNamespace(status_code=status, json=lambda: data)


@override_settings(GOOGLE_CONFIGURED=True, GOOGLE_ALLOWED_DOMAINS=['example.invalid'],
    GMAIL_SENDING_ENABLED=True, GMAIL_TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    REPORT_EMAIL_ENABLED=True, REPORT_EMAIL_TRANSPORT='gmail', CRM_PUBLIC_URL='https://crm.example.invalid',
    SOCIALACCOUNT_PROVIDERS={'google': {'APP': {'client_id': 'test-client', 'secret': 'test-secret', 'key': ''}}})
class GmailTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('gmail-author', email='author@example.invalid', approved=True, role='contributor')
        self.other = User.objects.create_user('gmail-other', email='other@example.invalid', approved=True, role='contributor')
        self.viewer = User.objects.create_user('gmail-viewer', email='viewer@example.invalid', approved=True, role='viewer')
        SocialAccount.objects.create(user=self.user, provider='google', uid='12345678')
        self.client = APIClient()
        self.client.force_login(self.user)
        self.org = Organization.objects.create(name='Gmail Test Org', owner=self.user, created_by=self.user, updated_by=self.user)
        self.contact = Contact.objects.create(organization=self.org, name='External Person', email='external@example.org', created_by=self.user, updated_by=self.user)

    def connect(self):
        return GmailConnection.objects.update_or_create(user=self.user, defaults={
            'email': self.user.email, 'google_subject': '12345678', 'connected': True,
            'refresh_token_encrypted': cipher().encrypt(b'private-refresh-token').decode(),
            'access_token_encrypted': cipher().encrypt(b'private-access-token').decode(),
            'expires_at': timezone.now() + timedelta(minutes=30)})[0]

    def start(self):
        result = self.client.post('/api/gmail/connect/', {}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        return parse_qs(urlparse(result.data['url']).query)

    def callback(self, query, **identity):
        with patch('identity.gmail.requests.post', return_value=response(access_token='callback-access',
                refresh_token='callback-refresh', scope='openid email ' + SEND_SCOPE, expires_in=3600)), \
             patch('identity.gmail.requests.get', return_value=response(sub='12345678', email=self.user.email,
                email_verified=True, hd='example.invalid', **identity)):
            return self.client.get('/accounts/google/gmail/callback/', {'code': 'private-code', 'state': query['state'][0]})

    def report(self, **changes):
        data = {'activity_type': 'call', 'occurred_at': timezone.now().isoformat(), 'notes': 'Call summary notes',
                'next_steps': 'Send proposal', 'internal_attendees': [self.user.pk, self.other.pk],
                'participants': [str(self.contact.pk)], 'request_id': str(uuid.uuid4()), 'email_summary': True} | changes
        return data, self.client.post(f'/api/organizations/{self.org.pk}/activities/', data, format='json')

    def test_connection_requires_approval_write_access_and_csrf(self):
        self.client.logout()
        self.assertEqual(self.client.get('/api/gmail/').status_code, 403)
        for user in [self.viewer, self.other]:
            self.client.force_login(user)
            self.assertIn(self.client.post('/api/gmail/connect/', {}, format='json').status_code, [400, 403])
        csrf = APIClient(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        self.assertEqual(csrf.post('/api/gmail/connect/', {}, format='json').status_code, 403)
        self.user.approved = False
        self.user.save()
        self.client.force_login(self.user)
        self.assertEqual(self.client.get('/api/gmail/').status_code, 403)

    def test_authorization_is_send_only_with_pkce_and_offline_consent(self):
        query = self.start()
        self.assertEqual(set(query['scope'][0].split()), {'openid', 'email', SEND_SCOPE})
        self.assertEqual(query['access_type'], ['offline'])
        self.assertEqual(query['code_challenge_method'], ['S256'])
        self.assertEqual(query['redirect_uri'], ['https://crm.example.invalid/accounts/google/gmail/callback/'])
        self.assertNotIn('test-secret', str(query))

    def test_callback_encrypts_tokens_and_rejects_replay(self):
        query = self.start()
        result = self.callback(query)
        self.assertEqual(result.status_code, 302)
        self.assertTrue(result['Location'].endswith('gmail=connected'))
        connection = GmailConnection.objects.get(user=self.user)
        self.assertTrue(connection.connected)
        self.assertNotIn('callback-refresh', connection.refresh_token_encrypted)
        self.assertEqual(cipher().decrypt(connection.refresh_token_encrypted.encode()), b'callback-refresh')
        status = self.client.get('/api/gmail/')
        self.assertEqual(status['Cache-Control'], 'no-store')
        self.assertNotIn('callback-access', str(status.data))
        with patch('identity.gmail.requests.post') as network:
            replay = self.client.get('/accounts/google/gmail/callback/', {'code': 'same-code', 'state': query['state'][0]})
        network.assert_not_called()
        self.assertTrue(replay['Location'].endswith('gmail=failed'))

    def test_callback_rejects_other_identity_missing_scope_and_cancel(self):
        for identity in [{'sub': 'other-account'}, {'email_verified': False}, {'hd': 'other.invalid'}, {'email': self.other.email}]:
            query = self.start()
            info = {'sub': '12345678', 'email': self.user.email, 'email_verified': True, 'hd': 'example.invalid'} | identity
            with patch('identity.gmail.requests.post', return_value=response(access_token='a', refresh_token='r', scope=SEND_SCOPE)), \
                 patch('identity.gmail.requests.get', return_value=response(**info)):
                result = self.client.get('/accounts/google/gmail/callback/', {'code': 'c', 'state': query['state'][0]})
            self.assertTrue(result['Location'].endswith('gmail=failed'))
            self.assertFalse(GmailConnection.objects.get(user=self.user).connected)
        query = self.start()
        with patch('identity.gmail.requests.post', return_value=response(access_token='a', refresh_token='r', scope='email')):
            self.assertTrue(self.client.get('/accounts/google/gmail/callback/', {'code': 'c', 'state': query['state'][0]})['Location'].endswith('gmail=failed'))
        query = self.start()
        self.assertTrue(self.client.get('/accounts/google/gmail/callback/', {'error': 'access_denied', 'state': query['state'][0]})['Location'].endswith('gmail=cancelled'))

    def test_expired_or_wrong_state_and_disconnect_prevent_token_exchange(self):
        for kind in ['expired', 'wrong', 'disconnect']:
            query = self.start()
            if kind == 'expired':
                session = self.client.session
                session[SESSION_KEY] = session[SESSION_KEY] | {'created': time.time() - 601}
                session.save()
            elif kind == 'disconnect':
                self.client.delete('/api/gmail/')
            with patch('identity.gmail.requests.post') as network:
                result = self.client.get('/accounts/google/gmail/callback/', {'code': 'c', 'state': 'wrong' if kind == 'wrong' else query['state'][0]})
            network.assert_not_called()
            self.assertTrue(result['Location'].endswith('gmail=failed'))

    def test_disconnect_erases_credentials_and_is_user_scoped(self):
        connection = self.connect()
        self.client.force_login(self.other)
        self.client.delete('/api/gmail/')
        connection.refresh_from_db()
        self.assertTrue(connection.connected)
        self.client.force_login(self.user)
        self.client.delete('/api/gmail/')
        connection.refresh_from_db()
        self.assertFalse(connection.connected)
        self.assertEqual(connection.refresh_token_encrypted, '')
        self.assertEqual(connection.access_token_encrypted, '')

    def test_stale_connection_attempt_cannot_override_new_generation(self):
        query = self.start()
        GmailConnection.objects.filter(user=self.user).update(generation=uuid.uuid4())
        result = self.callback(query)
        self.assertTrue(result['Location'].endswith('gmail=failed'))
        self.assertFalse(GmailConnection.objects.get(user=self.user).connected)

    def test_summary_defaults_internal_only_opt_out_and_explicit_recipient_removal(self):
        self.connect()
        with self.captureOnCommitCallbacks(execute=True), patch('identity.gmail.requests.post') as network:
            _, result = self.report()
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(set(ReportDelivery.objects.values_list('email', flat=True)), {self.user.email, self.other.email})
        network.assert_not_called()  # Gmail runs in durable worker, not the HTTP request.
        _, no_email = self.report(email_summary=False)
        self.assertEqual(no_email.status_code, 201)
        self.assertFalse(ReportDelivery.objects.filter(activity_id=no_email.data['id']).exists())
        _, removed = self.report(notify_users=[])
        self.assertEqual(removed.status_code, 201)
        self.assertFalse(ReportDelivery.objects.filter(activity_id=removed.data['id']).exists())

    def test_contact_options_include_email_for_explicit_recipient_selection(self):
        result = self.client.get(f'/api/organizations/{self.org.pk}/contact-options/')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data[0]['email'], self.contact.email)

    def test_explicit_addresses_deduplicate_validate_and_replay_without_duplicates(self):
        self.connect()
        payload, result = self.report(notify_emails=['EXTERNAL@example.org', 'external@example.org', self.user.email.upper()])
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(ReportDelivery.objects.count(), 3)
        self.assertEqual(self.client.post(f'/api/organizations/{self.org.pk}/activities/', payload, format='json').status_code, 200)
        self.assertEqual(ReportDelivery.objects.count(), 3)
        payload['notify_emails'] = ['different@example.org']
        self.assertEqual(self.client.post(f'/api/organizations/{self.org.pk}/activities/', payload, format='json').status_code, 409)
        self.assertEqual(self.report(notify_emails=['not an email'])[1].status_code, 400)
        self.other.is_active = False
        self.other.save()
        self.assertEqual(self.report(internal_attendees=[], notify_users=[], notify_emails=[self.other.email])[1].status_code, 400)

    def test_save_without_email_works_when_disconnected_but_send_requires_connection(self):
        self.assertEqual(self.report()[1].status_code, 400)
        self.assertEqual(self.report(email_summary=False)[1].status_code, 201)
        self.assertEqual(Activity.objects.count(), 1)
        self.assertEqual(ReportDelivery.objects.count(), 0)

    def test_gmail_send_uses_author_and_records_acceptance_once(self):
        self.connect()
        _, result = self.report(notify_users=[self.other.pk])
        item = ReportDelivery.objects.get(activity_id=result.data['id'])
        with patch('identity.gmail.requests.post', return_value=response(id='gmail-message-id')) as send:
            dispatch_delivery(item.pk)
            dispatch_delivery(item.pk)
        item.refresh_from_db()
        self.assertEqual((item.status, item.attempts, item.provider_message_id), ('sent', 1, 'gmail-message-id'))
        self.assertEqual(send.call_count, 1)
        sent = message_from_bytes(base64.urlsafe_b64decode(send.call_args.kwargs['json']['raw']))
        self.assertEqual(sent['From'], self.user.email)
        self.assertEqual(sent['To'], self.other.email)
        self.assertIn('Call summary notes', sent.get_payload(decode=True).decode())

    def test_refresh_before_send_and_no_token_or_provider_body_disclosure(self):
        connection = self.connect()
        connection.expires_at = timezone.now() - timedelta(minutes=1)
        connection.save()
        _, result = self.report(notify_users=[self.other.pk])
        item = ReportDelivery.objects.get(activity_id=result.data['id'])
        with patch('identity.gmail.requests.post', side_effect=[response(access_token='renewed-private', expires_in=3600, scope=SEND_SCOPE), response(id='sent')]) as network:
            dispatch_delivery(item.pk)
        self.assertEqual(network.call_args_list[0].kwargs['data']['grant_type'], 'refresh_token')
        self.assertEqual(network.call_args_list[1].kwargs['headers']['Authorization'], 'Bearer renewed-private')
        self.assertNotIn('private', str(self.client.get('/api/gmail/').data))

    def test_send_timeouts_5xx_and_malformed_acceptance_are_not_retried(self):
        self.connect()
        for failure in [Timeout('sensitive token detail'), response(503, error='sensitive body'), response()]:
            _, result = self.report(notify_users=[self.other.pk])
            item = ReportDelivery.objects.get(activity_id=result.data['id'])
            with patch('identity.gmail.requests.post', side_effect=failure if isinstance(failure, Exception) else None,
                       return_value=failure) as network:
                dispatch_delivery(item.pk)
                dispatch_delivery(item.pk)
            item.refresh_from_db()
            self.assertEqual((item.status, item.attempts, network.call_count), ('unknown', 1, 1))
            self.assertNotIn('sensitive', item.last_error)
            self.assertEqual(self.client.post(f'/api/report-deliveries/{item.pk}/retry/', {}, format='json').status_code, 409)

    def test_definitive_rejection_can_be_requeued_only_by_author(self):
        self.connect()
        _, result = self.report(notify_users=[self.other.pk])
        item = ReportDelivery.objects.get(activity_id=result.data['id'])
        with patch('identity.gmail.requests.post', return_value=response(403, error='sensitive')):
            dispatch_delivery(item.pk)
        item.refresh_from_db()
        self.assertEqual(item.status, 'failed')
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(f'/api/report-deliveries/{item.pk}/retry/', {}, format='json').status_code, 404)
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(f'/api/report-deliveries/{item.pk}/retry/', {}, format='json').status_code, 200)
        with patch('identity.gmail.requests.post', return_value=response(id='retried')):
            call_command('send_report_emails', limit=1)
        item.refresh_from_db()
        self.assertEqual((item.status, item.attempts), ('sent', 2))

    def test_disabled_sender_or_recipient_and_transport_switch_do_not_send(self):
        self.connect()
        _, result = self.report(notify_users=[self.other.pk])
        item = ReportDelivery.objects.get(activity_id=result.data['id'])
        self.other.approved = False
        self.other.save()
        with patch('identity.gmail.requests.post') as network:
            dispatch_delivery(item.pk)
        network.assert_not_called()
        item.refresh_from_db()
        self.assertEqual(item.status, 'blocked')
        item.transport, item.status = 'smtp', 'pending'
        item.save()
        with patch('identity.gmail.requests.post') as network:
            call_command('send_report_emails')
        network.assert_not_called()

    def test_refresh_rejection_is_failed_before_any_send(self):
        connection = self.connect()
        connection.expires_at = timezone.now() - timedelta(minutes=1)
        connection.save()
        _, result = self.report(notify_users=[self.other.pk])
        item = ReportDelivery.objects.get(activity_id=result.data['id'])
        with patch('identity.gmail.requests.post', return_value=response(400, error='invalid_grant', secret='private')) as network:
            dispatch_delivery(item.pk)
        item.refresh_from_db()
        self.assertEqual(item.status, 'failed')
        self.assertEqual(network.call_count, 1)
        self.assertNotIn('private', item.last_error)


@override_settings(GOOGLE_CONFIGURED=True, GMAIL_SENDING_ENABLED=True,
    GMAIL_TOKEN_ENCRYPTION_KEY=Fernet.generate_key().decode(), REPORT_EMAIL_ENABLED=True,
    REPORT_EMAIL_TRANSPORT='gmail')
class ConcurrentGmailDeliveryTests(TransactionTestCase):
    def test_two_workers_claim_the_same_delivery_only_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from django.db import close_old_connections, connections
        from crm.models import RelationshipStage
        RelationshipStage.objects.get_or_create(key='unclassified', defaults={'name': 'N/A'})
        user = User.objects.create_user('concurrent-mail', email='mail@example.invalid', approved=True, role='contributor')
        SocialAccount.objects.create(user=user, provider='google', uid='999999')
        GmailConnection.objects.create(user=user, email=user.email, google_subject='999999', connected=True,
            refresh_token_encrypted=cipher().encrypt(b'refresh').decode(),
            access_token_encrypted=cipher().encrypt(b'access').decode(),
            expires_at=timezone.now() + timedelta(minutes=30))
        org = Organization.objects.create(name='Concurrent Mail', owner=user, created_by=user, updated_by=user)
        activity = Activity.objects.create(organization=org, author=user, activity_type='note',
            occurred_at=timezone.now(), notes='Synthetic report', request_id=uuid.uuid4())
        item = ReportDelivery.objects.create(activity=activity, recipient=user, email=user.email,
            transport='gmail', sender_email=user.email)
        barrier = Barrier(2)

        def work():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                dispatch_delivery(item.pk)
            finally:
                connections.close_all()

        with patch('identity.gmail.requests.post', return_value=response(id='one-message')) as network:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [pool.submit(work) for _ in range(2)]
                for future in results:
                    future.result(timeout=20)
        item.refresh_from_db()
        self.assertEqual((item.status, item.attempts, network.call_count), ('sent', 1, 1))
