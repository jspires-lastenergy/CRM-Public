import os
import subprocess
import sys
from unittest.mock import patch
from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.models import SocialAccount, SocialLogin
from .adapters import ApprovedGoogleAdapter, ClosedAccountAdapter
from .models import User


class IdentityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient(enforce_csrf_checks=True)
        self.user = User.objects.create_user('approved', email='approved@example.invalid', password='test-only-password', role='contributor', approved=True)

    @override_settings(APP_ENV='development', DEV_LOGIN_ENABLED=True, ROOT_URLCONF='identity.test_urls')
    def test_development_login_session_logout_with_csrf(self):
        token = self.client.get('/api/session/').json()['csrfToken']
        data = {'username': self.user.username, 'password': 'test-only-password'}
        self.assertEqual(self.client.post('/api/dev-login/', data, format='json').status_code, 403)
        self.assertEqual(self.client.post('/api/dev-login/', data, format='json', HTTP_X_CSRFTOKEN=token).status_code, 200)
        session = self.client.get('/api/session/').json()
        self.assertEqual(session['user']['id'], self.user.pk)
        self.assertTrue(self.client.cookies['sessionid']['httponly'])
        self.assertEqual(self.client.post('/api/logout/', HTTP_X_CSRFTOKEN=session['csrfToken']).status_code, 200)
        self.assertIsNone(self.client.get('/api/session/').json()['user'])


    @override_settings(APP_ENV='development', DEV_LOGIN_ENABLED=True, ROOT_URLCONF='identity.test_urls')
    def test_malformed_login_fields_are_rejected(self):
        token = self.client.get('/api/session/').json()['csrfToken']
        for data in [{'username': [], 'password': 123}, {'username': 'a', 'password': 'x' * 1025}, []]:
            self.assertEqual(self.client.post('/api/dev-login/', data, format='json', HTTP_X_CSRFTOKEN=token).status_code, 400)

    @override_settings(APP_ENV='staging', DEV_LOGIN_ENABLED=True)
    def test_dev_endpoint_checks_environment_even_if_enabled(self):
        from .views import dev_login
        from django.test import RequestFactory
        request = RequestFactory().post('/api/dev-login/')
        request._dont_enforce_csrf_checks = True
        self.assertEqual(dev_login(request).status_code, 404)

    def test_non_development_configuration_fails_closed(self):
        for environment in ['staging', 'production', 'test']:
            env = os.environ.copy() | {'APP_ENV': environment, 'DEV_LOGIN_ENABLED': 'true'}
            result = subprocess.run([sys.executable, '-c', 'import config.settings'], env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Development login is only permitted', result.stderr)

    def test_missing_production_google_settings_fail_clearly(self):
        env = os.environ.copy() | {'APP_ENV': 'production', 'DEV_LOGIN_ENABLED': 'false', 'GOOGLE_CLIENT_ID': '', 'DJANGO_ALLOWED_HOSTS': 'crm.example.invalid', 'CSRF_TRUSTED_ORIGINS': 'https://crm.example.invalid'}
        result = subprocess.run([sys.executable, '-c', 'import config.settings'], env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('GOOGLE_CLIENT_ID', result.stderr)

    @override_settings(GOOGLE_CONFIGURED=False)
    def test_missing_google_configuration_returns_503(self):
        self.assertEqual(self.client.get('/accounts/google/login/').status_code, 503)

    def test_no_public_registration_or_password_login(self):
        for url in ['/accounts/signup/', '/accounts/login/', '/accounts/password/reset/', '/accounts/connections/']:
            self.assertEqual(self.client.get(url).status_code, 404)
        self.assertFalse(ClosedAccountAdapter().is_open_for_signup(None))

    def test_authentication_failure_logs_only_fixed_categories(self):
        from allauth.socialaccount.helpers import render_authentication_error
        from allauth.socialaccount.providers.oauth2.client import OAuth2Error
        from allauth.socialaccount.providers.base.constants import AuthError
        from django.test import RequestFactory
        from requests.exceptions import ConnectionError
        from types import SimpleNamespace

        secret = 'SENSITIVE-STATE-CODE-TOKEN'
        request = RequestFactory().get('/accounts/google/login/callback/', {'code': secret, 'state': secret})
        provider = SimpleNamespace(id='google')
        cases = [
            (OAuth2Error('Error retrieving access token: b\'{"error": "invalid_client", "access_token": "' + secret + '"}\''), {}, 'oauth_invalid_client'),
            (OAuth2Error('{"error": "' + secret + '"}'), {}, 'oauth_exchange_failed'),
            (ConnectionError('https://provider.invalid/?token=' + secret), {}, 'provider_request_failed'),
            (None, {'state_id': secret}, 'missing_oauth_state'),
            (ValueError(secret), {}, 'provider_authentication_failed'),
        ]
        for exception, context, category in cases:
            with self.subTest(category=category), self.assertLogs('identity.adapters', level='WARNING') as captured:
                response = render_authentication_error(request, provider, error=AuthError.UNKNOWN,
                                                       exception=exception, extra_context=context)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(captured.output, ['WARNING:identity.adapters:Social sign-in failed: category=' + category])
            self.assertNotIn(secret, response.content.decode())

    @override_settings(GOOGLE_CONFIGURED=True, GOOGLE_ALLOWED_DOMAINS=['example.invalid'])
    def test_google_policy_requires_subject_domain_verified_email_and_approval(self):
        SocialAccount.objects.create(user=self.user, provider='google', uid='123456')
        adapter = ApprovedGoogleAdapter()
        def social(**changes):
            data = {'hd': 'example.invalid', 'email_verified': True} | changes
            return SocialLogin(account=SocialAccount(provider='google', uid='123456', extra_data=data), user=self.user)
        adapter.pre_social_login(None, social())
        for changes in [{'hd': 'other.invalid'}, {'hd': ''}, {'email_verified': False}, {'email_verified': 'true'}]:
            with self.assertRaises(ImmediateHttpResponse):
                adapter.pre_social_login(None, social(**changes))
        login = social()
        login.account.uid = 'unknown'
        with self.assertRaises(ImmediateHttpResponse):
            adapter.pre_social_login(None, login)
        self.user.is_active = False
        self.user.save()
        with self.assertRaises(ImmediateHttpResponse):
            adapter.pre_social_login(None, social())

    def test_readiness_database_outage_is_minimal(self):
        with patch('config.urls.connection.cursor', side_effect=Exception('secret connection string')):
            response = self.client.get('/health/ready/')
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {'status': 'unavailable'})
        self.assertEqual(self.client.get('/health/live/').json(), {'status': 'ok'})

from .admin_tests import UserAdministrationTests



@override_settings(
    ROOT_URLCONF='identity.google_test_urls',
    GOOGLE_CONFIGURED=True,
    SOCIALACCOUNT_PROVIDERS={'google': {'APP': {'client_id': 'test-client', 'secret': 'test-secret', 'key': ''}, 'SCOPE': ['profile', 'email'], 'OAUTH_PKCE_ENABLED': True}},
)
class GoogleRouteTests(TestCase):
    # Library routing/state only. This does not verify a real Google login.
    def test_oauth_post_initiates_state_and_pkce_with_correct_callback(self):
        from urllib.parse import urlparse, parse_qs
        response = self.client.post('/accounts/google/login/')
        self.assertEqual(response.status_code, 302)
        parsed = urlparse(response['Location'])
        self.assertEqual(parsed.hostname, 'accounts.google.com')
        query = parse_qs(parsed.query)
        self.assertEqual(query['redirect_uri'], ['http://testserver/accounts/google/login/callback/'])
        self.assertTrue(query['state'])
        self.assertTrue(query['code_challenge'])
        self.assertEqual(query['code_challenge_method'], ['S256'])

    def test_invalid_callback_state_is_rejected(self):
        response = self.client.get('/accounts/google/login/callback/?code=invalid&state=invalid')
        self.assertEqual(response.status_code, 401)
        self.assertContains(response, 'Sign-in failed', status_code=401)

    def test_cancelled_login_has_a_working_return_page(self):
        from urllib.parse import urlparse, parse_qs
        response = self.client.post('/accounts/google/login/')
        state = parse_qs(urlparse(response['Location']).query)['state'][0]
        response = self.client.get('/accounts/google/login/callback/', {'state': state, 'error': 'access_denied'}, follow=True)
        self.assertContains(response, 'Sign-in cancelled')
