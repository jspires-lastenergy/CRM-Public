import uuid
from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = 'administrator', 'Administrator'
        CONTRIBUTOR = 'contributor', 'Contributor'
        VIEWER = 'viewer', 'Viewer'

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.VIEWER)
    approved = models.BooleanField(default=False)
    access_version = models.PositiveIntegerField(default=1)
    # Removed users lose access and leave lists and pickers; their name stays on history. Re-adding the email restores them.
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(role__in=['administrator', 'contributor', 'viewer']), name='valid_user_role')]



class UserAccessEvent(models.Model):
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name='+')
    target = models.ForeignKey(User, on_delete=models.PROTECT, related_name='+')
    changed_fields = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)


class GmailConnection(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='gmail_connection')
    email = models.EmailField(blank=True)
    google_subject = models.CharField(max_length=255, blank=True)
    refresh_token_encrypted = models.TextField(blank=True)
    access_token_encrypted = models.TextField(blank=True)
    expires_at = models.DateTimeField(null=True)
    connected = models.BooleanField(default=False)
    generation = models.UUIDField(default=uuid.uuid4)
    updated_at = models.DateTimeField(auto_now=True)


class Invitation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(max_length=254)
    role = models.CharField(max_length=20, choices=User.Role.choices)
    token_digest = models.CharField(max_length=64, unique=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name='issued_invitations')
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)  # null: approved until revoked
    revoked_at = models.DateTimeField(null=True)
    accepted_at = models.DateTimeField(null=True)
    accepted_by = models.ForeignKey(User, null=True, on_delete=models.PROTECT, related_name='accepted_invitations')

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [models.CheckConstraint(condition=models.Q(role__in=User.Role.values), name='valid_invitation_role')]


class InvitationEvent(models.Model):
    invitation = models.ForeignKey(Invitation, on_delete=models.PROTECT, related_name='events')
    actor = models.ForeignKey(User, on_delete=models.PROTECT)
    action = models.CharField(max_length=20)
    created_at = models.DateTimeField(auto_now_add=True)
