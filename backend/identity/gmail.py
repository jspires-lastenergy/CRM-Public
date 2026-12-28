"""Explicit, send-only Gmail authorization. Credentials never leave server storage."""
import base64
import hashlib
import logging
import secrets
import time
import uuid
from datetime import timedelta
from urllib.parse import urlencode

import requests
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import transaction
from django.http import HttpResponseRedirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET
from rest_framework.response import Response
from rest_framework.views import APIView
from allauth.socialaccount.models import SocialAccount

from .models import GmailConnection, User
from .permissions import capabilities

SEND_SCOPE = 'https://www.googleapis.com/auth/gmail.send'
SESSION_KEY = 'gmail_send_oauth'
TOKEN_URL = 'https://oauth2.googleapis.com/token'
logger = logging.getLogger(__name__)


class GmailUnavailable(Exception):
    """Safe-to-display failure before a message is submitted to Gmail."""


def configured():
    return bool(settings.GMAIL_SENDING_ENABLED and settings.GOOGLE_CONFIGURED and settings.GMAIL_TOKEN_ENCRYPTION_KEY)


def cipher():
    return Fernet(settings.GMAIL_TOKEN_ENCRYPTION_KEY.encode())


def client_credentials():
    app = settings.SOCIALACCOUNT_PROVIDERS['google']['APP']
    return {'client_id': app['client_id'], 'client_secret': app['secret']}


def callback_uri():
    return settings.CRM_PUBLIC_URL.rstrip('/') + '/accounts/google/gmail/callback/'


def send_connection(user):
    connection = GmailConnection.objects.filter(user=user, connected=True).first()
    if (not configured() or 'activity.write' not in capabilities(user) or not connection
            or not SocialAccount.objects.filter(user=user, provider='google', uid=connection.google_subject).exists()):
        raise GmailUnavailable('Connect your approved Google account to Gmail sending first.')
    return connection


class GmailStatus(APIView):
    write_capability = 'activity.write'

    def get(self, request):
        connection = GmailConnection.objects.filter(user=request.user, connected=True).first()
        response = Response({'configured': configured(), 'transport': settings.REPORT_EMAIL_TRANSPORT,
                             'sending_enabled': settings.REPORT_EMAIL_ENABLED,
                             'connected': bool(connection and configured()),
                             'email': connection.email if connection else ''})
        response['Cache-Control'] = 'no-store'
        return response

    def delete(self, request):
        # Local disconnect immediately prevents further use. Existing access at
        # Google can also be removed in the user's Google account permissions.
        with transaction.atomic():
            connection, _ = GmailConnection.objects.select_for_update().get_or_create(user=request.user)
            connection.connected = False
            connection.generation = uuid.uuid4()
            connection.refresh_token_encrypted = ''
            connection.access_token_encrypted = ''
            connection.expires_at = None
            connection.save()
        request.session.pop(SESSION_KEY, None)
        return Response({'detail': 'Gmail disconnected. Stored tokens removed.'})


class GmailConnect(APIView):
    write_capability = 'activity.write'

    def post(self, request):
        if not configured():
            return Response({'detail': 'Gmail sending has not been configured.'}, status=503)
        if not SocialAccount.objects.filter(user=request.user, provider='google').exists():
            return Response({'detail': 'Sign in using your approved Google identity first.'}, status=400)
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        with transaction.atomic():
            connection, _ = GmailConnection.objects.select_for_update().get_or_create(user=request.user)
            connection.generation = uuid.uuid4()
            connection.save(update_fields=['generation', 'updated_at'])
        request.session[SESSION_KEY] = {'state': state, 'verifier': verifier, 'user': request.user.pk,
                                    'created': time.time(), 'generation': str(connection.generation)}
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
        query = {'client_id': client_credentials()['client_id'], 'redirect_uri': callback_uri(),
                 'response_type': 'code', 'scope': 'openid email ' + SEND_SCOPE,
                 'state': state, 'code_challenge': challenge, 'code_challenge_method': 'S256',
                 'access_type': 'offline', 'prompt': 'consent select_account', 'login_hint': request.user.email}
        response = Response({'url': 'https://accounts.google.com/o/oauth2/v2/auth?' + urlencode(query)})
        response['Cache-Control'] = 'no-store'
        return response


@require_GET
@never_cache
def gmail_callback(request):
    def done(result, reason='authorization_failed'):
        if result == 'failed':
            logger.warning('Gmail connection failed: category=%s', reason)
        return HttpResponseRedirect(settings.CRM_PUBLIC_URL.rstrip('/') + '/#activities?gmail=' + result)

    state = request.session.pop(SESSION_KEY, None)
    if (not configured() or 'activity.write' not in capabilities(request.user) or not state
            or state.get('user') != request.user.pk or time.time() - state.get('created', 0) > 600
            or not secrets.compare_digest(state.get('state', ''), request.GET.get('state', ''))):
        return done('failed', 'state_or_session_invalid')
    if request.GET.get('error') or not request.GET.get('code'):
        return done('cancelled')
    try:
        token_response = requests.post(TOKEN_URL, data={**client_credentials(), 'code': request.GET['code'],
            'grant_type': 'authorization_code', 'redirect_uri': callback_uri(), 'code_verifier': state['verifier']}, timeout=15)
        if token_response.status_code != 200:
            return done('failed', 'token_exchange_rejected')
        tokens = token_response.json()
        if (SEND_SCOPE not in tokens.get('scope', '').split() or not tokens.get('refresh_token')
                or not tokens.get('access_token')):
            return done('failed', 'send_scope_or_refresh_missing')
        identity_response = requests.get('https://openidconnect.googleapis.com/v1/userinfo',
            headers={'Authorization': 'Bearer ' + tokens['access_token']}, timeout=15)
        if identity_response.status_code != 200:
            return done('failed', 'identity_request_rejected')
        identity = identity_response.json()
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            connection = GmailConnection.objects.select_for_update().get(user=user)
            if ('activity.write' not in capabilities(user) or str(connection.generation) != state['generation']
                    or identity.get('email_verified') is not True
                    or str(identity.get('hd', '')).lower() not in settings.GOOGLE_ALLOWED_DOMAINS
                    or str(identity.get('email', '')).lower() != user.email.lower()
                    or not SocialAccount.objects.filter(user=user, provider='google', uid=identity.get('sub', '')).exists()):
                return done('failed', 'account_or_attempt_mismatch')
            connection.email = identity['email'].lower()
            connection.google_subject = identity['sub']
            connection.refresh_token_encrypted = cipher().encrypt(tokens['refresh_token'].encode()).decode()
            connection.access_token_encrypted = cipher().encrypt(tokens['access_token'].encode()).decode()
            connection.expires_at = timezone.now() + timedelta(seconds=min(int(tokens.get('expires_in', 0)), 3600))
            connection.connected = True
            connection.save()
    except (requests.RequestException, ValueError, KeyError, TypeError, GmailConnection.DoesNotExist, User.DoesNotExist):
        return done('failed', 'provider_request_failed')
    return done('connected')


def access_token(user):
    send_connection(user)
    with transaction.atomic():
        connection = GmailConnection.objects.select_for_update().get(user=user)
        if not connection.connected:
            raise GmailUnavailable('Gmail was disconnected. Reconnect before sending.')
        try:
            if connection.expires_at and connection.expires_at > timezone.now() + timedelta(seconds=60):
                return cipher().decrypt(connection.access_token_encrypted.encode()).decode(), connection.email
            refresh = cipher().decrypt(connection.refresh_token_encrypted.encode()).decode()
            response = requests.post(TOKEN_URL, data={**client_credentials(), 'grant_type': 'refresh_token',
                                                      'refresh_token': refresh}, timeout=15)
            if response.status_code != 200:
                raise GmailUnavailable('Gmail authorization could not be refreshed. Reconnect and retry.')
            tokens = response.json()
            token = tokens['access_token']
            if SEND_SCOPE not in tokens.get('scope', SEND_SCOPE).split():
                raise GmailUnavailable('Gmail send permission is missing. Reconnect and retry.')
            connection.access_token_encrypted = cipher().encrypt(token.encode()).decode()
            if tokens.get('refresh_token'):
                connection.refresh_token_encrypted = cipher().encrypt(tokens['refresh_token'].encode()).decode()
            connection.expires_at = timezone.now() + timedelta(seconds=min(int(tokens.get('expires_in', 0)), 3600))
            connection.save()
            return token, connection.email
        except (InvalidToken, requests.RequestException, ValueError, KeyError, TypeError):
            raise GmailUnavailable('Gmail authorization is unavailable. Reconnect and retry.') from None


def send_message(user, message, expected_sender):
    token, sender = access_token(user)
    if sender.lower() != expected_sender.lower():
        raise GmailUnavailable('Sender address changed. Review the report before sending.')
    raw = base64.urlsafe_b64encode(message.message().as_bytes()).decode()
    # No automatic HTTP retries: a timeout/5xx may follow an accepted send.
    try:
        response = requests.post('https://gmail.googleapis.com/gmail/v1/users/me/messages/send',
            headers={'Authorization': 'Bearer ' + token}, json={'raw': raw}, timeout=20)
    except requests.RequestException:
        return 'unknown', '', 'Gmail send outcome is uncertain. Operator review required.'
    if response.status_code in {400, 401, 403, 404, 413, 429}:
        return 'failed', '', 'Gmail rejected the send. Check connection and permissions before retrying.'
    if response.status_code != 200:
        return 'unknown', '', 'Gmail send outcome is uncertain. Operator review required.'
    try:
        message_id = response.json()['id']
        if not isinstance(message_id, str) or not message_id:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return 'unknown', '', 'Gmail acceptance could not be confirmed. Operator review required.'
    return 'sent', message_id[:255], ''
