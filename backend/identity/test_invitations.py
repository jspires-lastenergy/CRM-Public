import secrets
from datetime import timedelta
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.models import SocialAccount, SocialLogin
from .adapters import ApprovedGoogleAdapter
from .invitations import SESSION_INVITATION, digest
from .models import Invitation, InvitationEvent, User, UserAccessEvent


@override_settings(GOOGLE_CONFIGURED=True, GOOGLE_ALLOWED_DOMAINS=['example.invalid'])
class InvitationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('owner', email='owner@example.invalid', role='administrator', approved=True)
        self.writer = User.objects.create_user('writer', email='writer@example.invalid', role='contributor', approved=True)
        self.viewer = User.objects.create_user('viewer', email='viewer@example.invalid', role='viewer', approved=True)
        self.client = APIClient()
        self.client.force_login(self.admin)

    def invite(self, email='new@example.invalid', role='contributor'):
        response = self.client.post('/api/admin/invitations/', {'email': email, 'role': role}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        return Invitation.objects.get(pk=response.data['invitation']['id']), response.data['invitation_path'].split('=')[1]

    def social(self, token, email='new@example.invalid', uid='1234567', **claims):
        request = RequestFactory().get('/accounts/google/login/callback/')
        SessionMiddleware(lambda r: None).process_request(request)
        request.session[SESSION_INVITATION] = digest(token)
        login = SocialLogin(user=User(), account=SocialAccount(provider='google', uid=uid, extra_data={'email': email, 'email_verified': True, 'hd': 'example.invalid', 'given_name': 'New', 'family_name': 'Person'} | claims))
        return request, login

    def test_list_shows_only_the_latest_invitation_per_email(self):
        first, _ = self.invite('again@example.invalid')
        Invitation.objects.filter(pk=first.pk).update(expires_at=timezone.now() - timedelta(days=1))
        second, _ = self.invite('again@example.invalid')
        self.invite('other@example.invalid')
        rows = self.client.get('/api/admin/invitations/').data['results']
        self.assertEqual([r['id'] for r in rows if r['email'] == 'again@example.invalid'], [str(second.pk)])
        self.assertEqual(len(rows), 2)
        self.assertTrue(Invitation.objects.filter(pk=first.pk).exists())  # The earlier one stays on record.
        # Manage Access lists only people who have not signed in yet; removed ones drop off.
        Invitation.objects.filter(email='other@example.invalid').update(revoked_at=timezone.now())
        waiting = self.client.get('/api/admin/invitations/?waiting=1').data['results']
        self.assertEqual([r['email'] for r in waiting], ['again@example.invalid'])

    def test_admin_only_endpoints_and_no_token_disclosure(self):
        invitation, token = self.invite()
        self.assertEqual(invitation.token_digest, digest(token))
        for user in [None, self.writer, self.viewer]:
            self.client.logout()
            if user:
                self.client.force_login(user)
            for url in ['/api/admin/users/', '/api/admin/invitations/', f'/api/admin/users/{self.admin.pk}/history/']:
                self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post('/api/admin/invitations/', {'email': 'other@example.invalid'}, format='json').status_code, 403)
            self.assertEqual(self.client.post(f'/api/admin/invitations/{invitation.pk}/revoke/').status_code, 403)
        self.client.force_login(self.admin)
        listing = self.client.get('/api/admin/invitations/')
        self.assertNotIn(token, str(listing.data))
        self.assertNotIn('token_digest', str(listing.data))
        self.assertNotIn('password', str(self.client.get('/api/admin/users/').data))

    def test_duplicate_existing_email_invalid_domain_and_payload_rejected(self):
        self.invite('NEW@example.invalid')
        for data, status in [({'email': 'new@example.invalid'}, 409), ({'email': 'WRITER@example.invalid'}, 400), ({'email': 'new@outside.invalid'}, 400), ({'email': 'bad'}, 400), ({'email': 'a@example.invalid', 'approved': True}, 400), ([], 400)]:
            self.assertEqual(self.client.post('/api/admin/invitations/', data, format='json').status_code, status)

    def test_csrf_is_required_for_invite_creation_and_anonymous_preparation(self):
        _, token = self.invite()
        client = APIClient(enforce_csrf_checks=True)
        self.assertEqual(client.post('/api/invitations/prepare/', {'token': token}, format='json').status_code, 403)
        csrf = client.get('/api/session/').json()['csrfToken']
        self.assertEqual(client.post('/api/invitations/prepare/', {'token': token}, format='json', HTTP_X_CSRFTOKEN=csrf).status_code, 200)
        self.assertEqual(client.session[SESSION_INVITATION], digest(token))
        self.assertNotIn(token, str(dict(client.session)))
        client.force_login(self.admin)
        self.assertEqual(client.post('/api/admin/invitations/', {'email': 'other@example.invalid'}, format='json').status_code, 403)

    def test_authenticated_preparation_and_unconfigured_google_are_denied(self):
        _, token = self.invite()
        self.assertEqual(self.client.post('/api/invitations/prepare/', {'token': token}, format='json').status_code, 409)
        self.client.logout()
        with override_settings(GOOGLE_CONFIGURED=False):
            self.assertEqual(self.client.post('/api/invitations/prepare/', {'token': token}, format='json').status_code, 503)

    def test_accept_binds_google_identity_and_preserves_closed_signup(self):
        invitation, token = self.invite(role='viewer')
        request, login = self.social(token, email='NEW@example.invalid')
        ApprovedGoogleAdapter().pre_social_login(request, login)
        invitation.refresh_from_db()
        self.assertIsNotNone(invitation.accepted_at)
        self.assertEqual(login.user.pk, invitation.accepted_by_id)
        self.assertTrue(login.is_existing)
        self.assertEqual(login.user.role, 'viewer')
        self.assertTrue(login.user.approved)
        self.assertFalse(login.user.has_usable_password())
        self.assertEqual(SocialAccount.objects.get(uid='1234567').user_id, login.user.pk)
        self.assertEqual(InvitationEvent.objects.filter(invitation=invitation).count(), 2)
        self.assertTrue(UserAccessEvent.objects.filter(target=login.user, actor=self.admin).exists())
        request, replay = self.social(token)
        with self.assertRaises(ImmediateHttpResponse):
            ApprovedGoogleAdapter().pre_social_login(request, replay)
        self.assertFalse(ApprovedGoogleAdapter().is_open_for_signup(None, login))

    def test_wrong_account_unverified_or_wrong_domain_does_not_grant_access(self):
        invitation, token = self.invite(role='administrator')
        for values in [{'email': 'other@example.invalid'}, {'email_verified': False}, {'email_verified': 'true'}, {'hd': 'outside.invalid'}, {'email': None}]:
            request, login = self.social(token, **values)
            with self.assertRaises(ImmediateHttpResponse):
                ApprovedGoogleAdapter().pre_social_login(request, login)
        invitation.refresh_from_db()
        self.assertIsNone(invitation.accepted_at)
        self.assertFalse(User.objects.filter(email='new@example.invalid').exists())

    def test_expiry_revocation_and_inviter_disabled_or_demoted_block_acceptance(self):
        invitation, token = self.invite()
        for change in ['expired', 'revoked', 'disabled', 'demoted', 'unapproved']:
            invitation.expires_at = timezone.now() + timedelta(days=1)
            invitation.revoked_at = None
            self.admin.is_active = self.admin.approved = True
            self.admin.role = 'administrator'
            if change == 'expired':
                invitation.expires_at = timezone.now() - timedelta(seconds=1)
            if change == 'revoked':
                invitation.revoked_at = timezone.now()
            if change == 'disabled':
                self.admin.is_active = False
            if change == 'demoted':
                self.admin.role = 'viewer'
            if change == 'unapproved':
                self.admin.approved = False
            self.admin.save()
            invitation.save()
            request, login = self.social(token)
            with self.assertRaises(ImmediateHttpResponse):
                ApprovedGoogleAdapter().pre_social_login(request, login)

    def test_existing_disabled_or_bound_accounts_cannot_be_reenabled_or_escalated(self):
        invitation, token = self.invite(role='administrator')
        existing = User.objects.create_user('existing', email=invitation.email, approved=False, is_active=False, role='viewer')
        request, login = self.social(token)
        with self.assertRaises(ImmediateHttpResponse):
            ApprovedGoogleAdapter().pre_social_login(request, login)
        existing.refresh_from_db()
        self.assertEqual(existing.role, 'viewer')
        self.assertFalse(existing.is_active)
        existing.email = 'different@example.invalid'
        existing.save()
        SocialAccount.objects.create(user=existing, provider='google', uid='1234567')
        request, login = self.social(token)
        with self.assertRaises(ImmediateHttpResponse):
            ApprovedGoogleAdapter().pre_social_login(request, login)

    def test_revoke_is_idempotent_and_replacement_gets_a_new_token(self):
        invitation, token = self.invite()
        url = f'/api/admin/invitations/{invitation.pk}/revoke/'
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertEqual(self.client.post(url).status_code, 200)
        self.assertEqual(invitation.events.filter(action='revoked').count(), 1)
        _, new_token = self.invite()
        self.assertNotEqual(token, new_token)
        self.client.logout()
        self.assertEqual(self.client.post('/api/invitations/prepare/', {'token': token}, format='json').status_code, 400)
        self.assertEqual(self.client.post('/api/invitations/prepare/', {'token': new_token}, format='json').status_code, 200)

    def test_last_admin_and_stale_versions_are_protected(self):
        for changes in [{'role': 'viewer'}, {'is_active': False}, {'approved': False}]:
            response = self.client.patch(f'/api/users/{self.admin.pk}/', changes | {'version': 1}, format='json')
            self.assertEqual(response.status_code, 400)
        url = f'/api/users/{self.writer.pk}/'
        self.assertEqual(self.client.patch(url, {'role': 'viewer', 'version': 1}, format='json').status_code, 200)
        self.assertEqual(self.client.patch(url, {'role': 'administrator', 'version': 1}, format='json').status_code, 409)
        self.assertEqual(self.client.patch(url, {'role': 'administrator'}, format='json').status_code, 400)
        self.assertEqual(self.client.patch(url, [], format='json').status_code, 400)
        self.writer.refresh_from_db()
        self.assertEqual(self.writer.role, 'viewer')
        self.assertEqual(self.client.get(f'/api/admin/users/{self.writer.pk}/history/').data['count'], 1)

    def test_disabling_user_invalidates_existing_session_access(self):
        active = APIClient()
        active.force_login(self.writer)
        self.assertEqual(active.get('/api/organizations/').status_code, 200)
        self.client.patch(f'/api/users/{self.writer.pk}/', {'is_active': False, 'version': 1}, format='json')
        self.assertEqual(active.get('/api/organizations/').status_code, 403)

    def test_allauth_login_flow_finishes_after_invitation_binding(self):
        from allauth.core import context
        from allauth.socialaccount.adapter import get_adapter
        from allauth.socialaccount.helpers import complete_social_login
        from django.contrib.auth.models import AnonymousUser
        from django.contrib.messages.storage.fallback import FallbackStorage
        invitation, token = self.invite()
        request, login = self.social(token)
        request.user = AnonymousUser()
        request._messages = FallbackStorage(request)
        login.provider = get_adapter().get_provider(request, 'google')
        with context.request_context(request):
            response = complete_social_login(request, login)
        self.assertEqual(response.status_code, 302)
        invitation.refresh_from_db()
        self.assertEqual(int(request.session['_auth_user_id']), invitation.accepted_by_id)

    def direct(self, email='new@example.invalid', uid='7654321', **claims):
        request = RequestFactory().get('/accounts/google/login/callback/')
        SessionMiddleware(lambda r: None).process_request(request)
        return request, SocialLogin(user=User(), account=SocialAccount(provider='google', uid=uid, extra_data={'email': email, 'email_verified': True, 'hd': 'example.invalid', 'given_name': 'New', 'family_name': 'Person'} | claims))

    def test_approved_email_signs_in_directly_without_a_link(self):
        invitation, _ = self.invite(role='viewer')
        self.assertIsNone(invitation.expires_at)
        request, login = self.direct(email='NEW@example.invalid')
        ApprovedGoogleAdapter().pre_social_login(request, login)
        invitation.refresh_from_db()
        self.assertEqual(invitation.accepted_by_id, login.user.pk)
        self.assertEqual((login.user.role, login.user.approved), ('viewer', True))
        # The same Google account then signs in through the normal approved-account path.
        request, again = self.direct()
        ApprovedGoogleAdapter().pre_social_login(request, again)
        self.assertEqual(again.user.pk, login.user.pk)
        # Unapproved, unverified, outside-domain or revoked emails are still refused.
        for email, claims in [('stranger@example.invalid', {}), ('other@example.invalid', {'email_verified': False}), ('other@example.invalid', {'hd': 'outside.invalid'})]:
            if email == 'other@example.invalid':
                self.invite(email) if not Invitation.objects.filter(email=email).exists() else None
            request, denied = self.direct(email=email, uid='999', **claims)
            with self.assertRaises(ImmediateHttpResponse):
                ApprovedGoogleAdapter().pre_social_login(request, denied)
        revoked, _ = self.invite('later@example.invalid')
        self.client.post(f'/api/admin/invitations/{revoked.pk}/revoke/')
        request, denied = self.direct(email='later@example.invalid', uid='888')
        with self.assertRaises(ImmediateHttpResponse):
            ApprovedGoogleAdapter().pre_social_login(request, denied)
        self.assertFalse(User.objects.filter(email='later@example.invalid').exists())

    def test_removed_user_loses_access_keeps_history_and_can_be_restored(self):
        SocialAccount.objects.create(user=self.writer, provider='google', uid='555')
        active = APIClient()
        active.force_login(self.writer)
        url = f'/api/users/{self.writer.pk}/'
        for user in [self.writer, self.viewer]:
            other = APIClient()
            other.force_login(user)
            self.assertEqual(other.delete(f'/api/users/{self.admin.pk}/').status_code, 403)
        self.assertEqual(self.client.delete(f'/api/users/{self.admin.pk}/').status_code, 400)
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertEqual(self.client.delete(url).status_code, 404)
        self.writer.refresh_from_db()
        self.assertIsNotNone(self.writer.removed_at)
        self.assertEqual(active.get('/api/organizations/').status_code, 403)
        self.assertNotIn('writer@example.invalid', str(self.client.get('/api/admin/users/').data))
        self.assertNotIn(self.writer.pk, [u['id'] for u in self.client.get('/api/users/').data])
        request, login = self.direct(email='writer@example.invalid', uid='555')
        with self.assertRaises(ImmediateHttpResponse):
            ApprovedGoogleAdapter().pre_social_login(request, login)
        response = self.client.post('/api/admin/invitations/', {'email': 'writer@example.invalid', 'role': 'viewer'}, format='json')
        self.assertEqual((response.status_code, response.data.get('restored')), (201, True))
        self.writer.refresh_from_db()
        self.assertEqual((self.writer.removed_at, self.writer.is_active, self.writer.role), (None, True, 'viewer'))
        request, login = self.direct(email='writer@example.invalid', uid='555')
        ApprovedGoogleAdapter().pre_social_login(request, login)
        self.assertEqual(login.user.pk, self.writer.pk)
        self.assertTrue(UserAccessEvent.objects.filter(target=self.writer, changed_fields='removed').exists())

    def test_admin_can_remove_another_admin(self):
        other = User.objects.create_user('other', email='other@example.invalid', role='administrator', approved=True)
        self.assertEqual(self.client.delete(f'/api/users/{other.pk}/').status_code, 204)
        client = APIClient()
        client.force_login(other)
        self.assertEqual(client.get('/api/organizations/').status_code, 403)

    def test_operator_last_admin_override_is_explicit(self):
        from django.core.management import call_command, CommandError
        from io import StringIO
        with self.assertRaises(CommandError):
            call_command('manage_user', self.admin.username, disable=True, stdout=StringIO())
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)
        call_command('manage_user', self.admin.username, disable=True, allow_last_admin_change=True, stdout=StringIO())
        self.admin.refresh_from_db()
        self.assertFalse(self.admin.is_active)


class ConcurrentAccessTests(TransactionTestCase):
    def run_concurrently(self, callback):
        from concurrent.futures import ThreadPoolExecutor
        from django.db import close_old_connections
        from threading import Barrier
        barrier = Barrier(2)
        def run(index):
            close_old_connections()
            try:
                return callback(index, barrier)
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(run, i) for i in range(2)]
            return [f.result(timeout=30) for f in futures]

    def test_two_admins_cannot_concurrently_remove_the_last_admin(self):
        admins = [User.objects.create_user(f'admin{i}', email=f'admin{i}@example.invalid', role='administrator', approved=True) for i in range(2)]
        def attempt(index, barrier):
            client = APIClient()
            client.force_login(User.objects.get(pk=admins[index].pk))
            barrier.wait(timeout=15)
            return client.patch(f'/api/users/{admins[index].pk}/', {'role': 'viewer', 'version': 1}, format='json').status_code
        self.assertEqual(sorted(self.run_concurrently(attempt)), [200, 400])
        self.assertEqual(User.objects.filter(role='administrator', approved=True, is_active=True).count(), 1)

    @override_settings(GOOGLE_CONFIGURED=True, GOOGLE_ALLOWED_DOMAINS=['example.invalid'])
    def test_simultaneous_acceptance_creates_only_one_user(self):
        admin = User.objects.create_user('owner', email='owner@example.invalid', role='administrator', approved=True)
        token = secrets.token_urlsafe(32)
        invitation = Invitation.objects.create(email='new@example.invalid', role='viewer', token_digest=digest(token), created_by=admin, expires_at=timezone.now()+timedelta(days=1))
        def attempt(index, barrier):
            request = RequestFactory().get('/accounts/google/login/callback/')
            SessionMiddleware(lambda r: None).process_request(request)
            request.session[SESSION_INVITATION] = digest(token)
            login = SocialLogin(user=User(), account=SocialAccount(provider='google', uid='1234567', extra_data={'email': 'new@example.invalid', 'email_verified': True, 'hd': 'example.invalid'}))
            barrier.wait(timeout=15)
            try:
                ApprovedGoogleAdapter().pre_social_login(request, login)
                return 200
            except ImmediateHttpResponse:
                return 403
        self.assertEqual(sorted(self.run_concurrently(attempt)), [200, 403])
        self.assertEqual(User.objects.filter(email='new@example.invalid').count(), 1)
        self.assertEqual(InvitationEvent.objects.filter(invitation=invitation, action='accepted').count(), 1)


MAILBOX = dict(GOOGLE_CONFIGURED=True, GOOGLE_ALLOWED_DOMAINS=['example.invalid'], REPORT_EMAIL_ENABLED=True,
               REPORT_EMAIL_TRANSPORT='smtp', EMAIL_HOST='smtp.example.invalid', EMAIL_SUBJECT_TAG='[Staging] ',
               DEFAULT_FROM_EMAIL='CRM <noreply@example.invalid>', CRM_PUBLIC_URL='https://crm.example.invalid',
               EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')


@override_settings(**MAILBOX)
class InvitationEmailTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('owner', email='owner@example.invalid', role='administrator', approved=True, first_name='Robin', last_name='Ellis')
        self.client = APIClient()
        self.client.force_login(self.admin)

    def add(self, email='new@example.invalid', role='contributor'):
        return self.client.post('/api/admin/invitations/', {'email': email, 'role': role}, format='json')

    def test_adding_a_person_emails_them_the_sign_in_link_overview_and_picture(self):
        from django.core import mail
        response = self.add()
        self.assertEqual(response.status_code, 201)
        self.assertIs(response.data['email_sent'], True)
        self.assertNotIn('email', response.data)
        [message] = mail.outbox
        self.assertEqual(message.to, ['new@example.invalid'])
        self.assertEqual(message.from_email, 'CRM <noreply@example.invalid>')
        self.assertEqual(message.subject, '[Staging] You have been added to the CRM')
        for text in ['Robin Ellis has added you', 'https://crm.example.invalid/', 'new@example.invalid', 'Deal Tracker', 'Email Staging', 'add and update records']:
            self.assertIn(text, message.body)
        html = message.alternatives[0][0]
        self.assertIn('href="https://crm.example.invalid/"', html)
        # The one-time join token is never emailed: the person signs in with the invited Google account.
        self.assertNotIn('join=', message.body + html)
        from .invite_email import OVERVIEW
        if OVERVIEW.is_file():
            self.assertIn('cid:crm-overview', html)
            self.assertEqual(message.attachments[0].get_content_type(), 'image/png')

    def test_the_role_line_matches_the_role(self):
        from django.core import mail
        self.add('v@example.invalid', 'viewer')
        self.assertIn('As a viewer you can see everything', mail.outbox[0].body)

    def test_restoring_a_removed_person_emails_them_too(self):
        from django.core import mail
        User.objects.create_user('back', email='back@example.invalid', role='viewer', approved=False, removed_at=timezone.now())
        response = self.add('back@example.invalid')
        self.assertTrue(response.data['restored'])
        self.assertEqual(mail.outbox[0].to, ['back@example.invalid'])

    @override_settings(REPORT_EMAIL_ENABLED=False)
    def test_nothing_is_sent_when_email_is_switched_off(self):
        from django.core import mail
        response = self.add()
        self.assertEqual(response.status_code, 201)
        self.assertIs(response.data['email_sent'], False)
        self.assertEqual(mail.outbox, [])

    def test_a_mail_failure_still_adds_the_person(self):
        from unittest import mock
        with mock.patch('django.core.mail.EmailMultiAlternatives.send', side_effect=OSError('smtp down')), self.assertLogs('identity.invite_email', 'ERROR'):
            response = self.add()
        self.assertEqual(response.status_code, 201)
        self.assertIs(response.data['email_sent'], False)
        self.assertTrue(Invitation.objects.filter(email='new@example.invalid').exists())

    def test_failed_additions_send_nothing(self):
        from django.core import mail
        self.add()
        mail.outbox.clear()
        self.assertEqual(self.add().status_code, 409)
        self.assertEqual(mail.outbox, [])
