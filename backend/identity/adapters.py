import logging
import re

from allauth.account.adapter import DefaultAccountAdapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.models import SocialAccount
from django.conf import settings
from django.http import HttpResponseForbidden
from allauth.socialaccount.providers.oauth2.client import OAuth2Error
from allauth.socialaccount.providers.base.constants import AuthError
from requests.exceptions import RequestException


logger = logging.getLogger(__name__)


def authentication_failure_category(error, exception, extra_context):
    # Never log exception text, provider response bodies, URLs, state, or tokens.
    if error == AuthError.CANCELLED:
        return 'cancelled'
    if isinstance(exception, OAuth2Error):
        match = re.search(r'''["']error["']\s*:\s*["']([a-z_]+)["']''', str(exception))
        code = match.group(1) if match else ''
        if code in {'invalid_client', 'invalid_grant', 'unauthorized_client',
                    'invalid_request', 'access_denied', 'redirect_uri_mismatch',
                    'temporarily_unavailable', 'server_error', 'invalid_scope'}:
            return 'oauth_' + code
        return 'oauth_exchange_failed'
    if isinstance(exception, RequestException):
        return 'provider_request_failed'
    if exception is None and extra_context and 'state_id' in extra_context:
        return 'missing_oauth_state'
    return 'provider_authentication_failed'


class ClosedAccountAdapter(DefaultAccountAdapter):
    def is_open_for_signup(self, request):
        return False


class ApprovedGoogleAdapter(DefaultSocialAccountAdapter):
    def on_authentication_error(self, request, provider, error=None, exception=None, extra_context=None):
        logger.warning('Social sign-in failed: category=%s',
                       authentication_failure_category(error, exception, extra_context))
        return super().on_authentication_error(request, provider, error, exception, extra_context)

    def is_open_for_signup(self, request, sociallogin):
        return False

    def pre_social_login(self, request, sociallogin):
        account = sociallogin.account
        data = account.extra_data
        # allauth verifies OAuth/OIDC; apply app policy only to its verified provider data.
        if (not settings.GOOGLE_CONFIGURED or account.provider != 'google' or sociallogin.state.get('process', 'login') != 'login'
                or str(data.get('hd', '')).lower() not in settings.GOOGLE_ALLOWED_DOMAINS
                or data.get('email_verified') is not True or not account.uid):
            raise ImmediateHttpResponse(HttpResponseForbidden('Access denied. Contact your CRM administrator.'))
        from .invitations import SESSION_INVITATION, accept_invitation, pending_invitation
        if request and request.session.get(SESSION_INVITATION):
            accept_invitation(request, sociallogin)
            return
        approved = SocialAccount.objects.filter(provider='google', uid=account.uid, user__approved=True, user__is_active=True, user__removed_at__isnull=True).select_related('user').first()
        if not approved:
            # An administrator approved this email: the first Google sign-in creates the account.
            email = data.get('email')
            if isinstance(email, str) and pending_invitation(email.strip().lower()):
                accept_invitation(request, sociallogin, by_email=True)
                return
            raise ImmediateHttpResponse(HttpResponseForbidden('Access denied. Ask a CRM administrator to approve your email.'))
        sociallogin.user = approved.user
