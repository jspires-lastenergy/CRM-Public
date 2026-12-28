import hashlib
import json
import secrets
import uuid
from collections.abc import Mapping
from django.conf import settings
from django.db.models import Exists, OuterRef, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from rest_framework import generics, serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from .access import access_transaction, current_administrator
from .admin_api import AdministratorOnly
from .invite_email import send_invitation_email
from .models import Invitation, InvitationEvent, User, UserAccessEvent

SESSION_INVITATION = 'crm_invitation_digest'


def digest(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def available(invitation):
    return bool(invitation and not invitation.revoked_at and not invitation.accepted_at
                and (invitation.expires_at is None or invitation.expires_at > timezone.now())
                and invitation.created_by.is_active and invitation.created_by.approved
                and invitation.created_by.role == User.Role.ADMIN)


class InvitationSerializer(serializers.ModelSerializer):
    status = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()

    class Meta:
        model = Invitation
        fields = ['id', 'email', 'role', 'status', 'created_at', 'expires_at', 'created_by_name', 'accepted_at', 'revoked_at']

    def get_status(self, obj):
        if obj.accepted_at:
            return 'accepted'
        if obj.revoked_at:
            return 'revoked'
        if obj.expires_at and obj.expires_at <= timezone.now():
            return 'expired'
        return 'pending' if available(obj) else 'blocked'

    def get_created_by_name(self, obj):
        return obj.created_by.get_full_name() or obj.created_by.username


class InvitationInput(serializers.Serializer):
    email = serializers.EmailField(max_length=254)
    role = serializers.ChoiceField(choices=User.Role.choices, default=User.Role.CONTRIBUTOR)

    def to_internal_value(self, data):
        if isinstance(data, Mapping) and set(data) - {'email', 'role'}:
            raise serializers.ValidationError({'non_field_errors': 'Only email and role may be supplied.'})
        return super().to_internal_value(data)

    def validate_email(self, value):
        value = value.strip().lower()
        if settings.GOOGLE_ALLOWED_DOMAINS and value.rsplit('@', 1)[1] not in settings.GOOGLE_ALLOWED_DOMAINS:
            raise serializers.ValidationError('Use an approved company email domain.')
        return value


class InvitationList(generics.ListCreateAPIView):
    permission_classes = [AdministratorOnly]
    serializer_class = InvitationSerializer

    def get_queryset(self):
        # One row per email: re-inviting someone (for example after a link expired) replaces their earlier row in the list.
        # The earlier invitations stay in the database as the access record.
        newer = Invitation.objects.filter(email__iexact=OuterRef('email'), created_at__gt=OuterRef('created_at'))
        queryset = (Invitation.objects.select_related('created_by').filter(~Exists(newer))
                    .filter(email__icontains=self.request.query_params.get('q', '').strip()[:254]))
        if self.request.query_params.get('waiting'):
            # Only people approved but not signed in yet: everyone else is already in the user list.
            queryset = queryset.filter(accepted_at__isnull=True, revoked_at__isnull=True).filter(
                Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))
        return queryset

    def create(self, request, *args, **kwargs):
        response = self.add(request)
        if response.status_code == 201:
            # After the access change is committed: a mail problem never undoes or blocks adding the person.
            actor = request.user.get_full_name() or request.user.username
            response.data['email_sent'] = send_invitation_email(response.data['email'], response.data['role'], actor)
            response.data.pop('email'); response.data.pop('role')
        return response

    def add(self, request):
        serializer = InvitationInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        email, role = serializer.validated_data['email'], serializer.validated_data['role']
        with access_transaction():
            actor = current_administrator(request.user)
            email = serializer.validated_data['email']
            existing = User.objects.select_for_update().filter(email__iexact=email).first()
            if existing and existing.removed_at:
                # Re-adding a removed person restores the same account, so their history stays connected.
                existing.removed_at = None
                existing.is_active = existing.approved = True
                existing.role = serializer.validated_data['role']
                existing.access_version += 1
                existing.save(update_fields=['removed_at', 'is_active', 'approved', 'role', 'access_version'])
                UserAccessEvent.objects.create(actor=actor, target=existing, changed_fields='restored,role')
                return Response({'restored': True, 'detail': 'Access restored.', 'email': email, 'role': role}, status=201)
            if existing:
                return Response({'detail': 'This email already has an account. Manage that user instead.'}, status=400)
            if pending_invitation(email):
                return Response({'detail': 'This email is already approved.'}, status=409)
            token = secrets.token_urlsafe(32)
            invitation = Invitation.objects.create(**serializer.validated_data, created_by=actor, token_digest=digest(token), expires_at=None)
            InvitationEvent.objects.create(invitation=invitation, actor=actor, action='created')
            # The link is returned once. Raw tokens are never persisted or put in query strings.
            return Response({'invitation': InvitationSerializer(invitation).data, 'invitation_path': '/#join=' + token,
                             'email': email, 'role': role}, status=201, headers={'Cache-Control': 'no-store'})


class InvitationRevoke(APIView):
    permission_classes = [AdministratorOnly]

    def post(self, request, pk):
        with access_transaction():
            actor = current_administrator(request.user)
            invitation = get_object_or_404(Invitation, pk=pk)
            if invitation.accepted_at:
                return Response({'detail': 'This invitation was accepted. Manage the user account instead.'}, status=409)
            if not invitation.revoked_at:
                invitation.revoked_at = timezone.now()
                invitation.save(update_fields=['revoked_at'])
                InvitationEvent.objects.create(invitation=invitation, actor=actor, action='revoked')
            return Response(InvitationSerializer(invitation).data)


@require_POST
@csrf_protect
def prepare_invitation(request):
    if request.user.is_authenticated:
        return JsonResponse({'detail': 'Sign out before accepting an invitation.'}, status=409)
    request.session.pop(SESSION_INVITATION, None)
    try:
        data = json.loads(request.body)
        token = data.get('token') if isinstance(data, dict) else None
        if not isinstance(token, str) or len(token) != 43 or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in token):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'detail': 'This invitation is invalid or unavailable.'}, status=400)
    invitation = Invitation.objects.select_related('created_by').filter(token_digest=digest(token)).first()
    if not available(invitation):
        return JsonResponse({'detail': 'This invitation is invalid or unavailable.'}, status=400)
    if not settings.GOOGLE_CONFIGURED:
        return JsonResponse({'detail': 'Google sign-in requires IT configuration.'}, status=503)
    request.session.cycle_key()
    request.session[SESSION_INVITATION] = invitation.token_digest
    return JsonResponse({'detail': 'Continue with the Google account that was invited.'}, headers={'Cache-Control': 'no-store'})


def pending_invitation(email):
    return Invitation.objects.select_related('created_by').filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()), email__iexact=email, accepted_at__isnull=True, revoked_at__isnull=True).first()


def accept_invitation(request, sociallogin, by_email=False):
    """Called only after allauth verifies Google OAuth and our adapter checks domain/email policy.
    by_email: the person signed in directly with an approved email instead of opening an invitation link."""
    from allauth.socialaccount.models import SocialAccount
    from allauth.core.exceptions import ImmediateHttpResponse
    from django.http import HttpResponseForbidden
    def deny():
        raise ImmediateHttpResponse(HttpResponseForbidden('Invitation could not be accepted. Contact your CRM administrator.'))
    invitation_digest = None if by_email else request.session.pop(SESSION_INVITATION, None)
    if not by_email and not invitation_digest:
        deny()
    account = sociallogin.account
    email = account.extra_data.get('email')
    if not isinstance(email, str):
        deny()
    with access_transaction():
        invitation = pending_invitation(email.strip().lower()) if by_email else Invitation.objects.select_related('created_by').filter(token_digest=invitation_digest).first()
        if (not available(invitation) or email.strip().lower() != invitation.email
                or SocialAccount.objects.filter(provider='google', uid=account.uid).exists()
                or User.objects.filter(email__iexact=invitation.email).exists()):
            deny()
        user = User(username='invited-' + uuid.uuid4().hex, email=invitation.email, role=invitation.role, approved=True,
                    first_name=str(account.extra_data.get('given_name') or '')[:150], last_name=str(account.extra_data.get('family_name') or '')[:150])
        user.set_unusable_password()
        user.save()
        binding = SocialAccount.objects.create(user=user, provider='google', uid=account.uid)
        invitation.accepted_at = timezone.now()
        invitation.accepted_by = user
        invitation.save(update_fields=['accepted_at', 'accepted_by'])
        InvitationEvent.objects.create(invitation=invitation, actor=user, action='accepted')
        UserAccessEvent.objects.create(actor=invitation.created_by, target=user, changed_fields='invitation.accepted,role,approved')
        sociallogin.user = user
        sociallogin.account = binding
