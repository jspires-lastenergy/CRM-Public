from collections.abc import Mapping
from django.db.models import Q
from django.utils import timezone
from rest_framework import generics
from .access import access_transaction, current_administrator
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import User, UserAccessEvent
from .permissions import capabilities


class AdministratorOnly(BasePermission):
    def has_permission(self, request, view):
        return 'user.manage' in capabilities(request.user)


class UserAccessSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()
    version = serializers.IntegerField(source="access_version", read_only=True)

    def get_name(self, obj):
        return obj.get_full_name() or obj.username

    class Meta:
        model = User
        fields = ['id', 'name', 'username', 'email', 'role', 'approved', 'is_active', 'version']
        read_only_fields = ['id', 'username', 'email']

    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            return super().to_internal_value(data)
        invalid = set(data) - {'role', 'approved', 'is_active', 'version'}
        if invalid:
            raise serializers.ValidationError({k: 'This field cannot be set.' for k in invalid})
        return super().to_internal_value(data)


class UserAccessDetail(APIView):
    permission_classes = [AdministratorOnly]

    def get(self, request, pk):
        return Response(UserAccessSerializer(get_object_or_404(User, pk=pk)).data)

    def patch(self, request, pk):
        if not isinstance(request.data, Mapping):
            return Response({"detail": "Supply a user access object."}, status=400)
        with access_transaction():
            actor = current_administrator(request.user)
            # A removed user comes back only by adding their email again, which restores them properly.
            user = get_object_or_404(User.objects.select_for_update().filter(removed_at__isnull=True), pk=pk)
            version = serializers.IntegerField(min_value=1).run_validation(request.data.get('version'))
            if version != user.access_version:
                return Response({'detail': 'This user changed. Reload before saving.'}, status=409)
            serializer = UserAccessSerializer(user, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            changes = serializer.validated_data
            remains_admin = (changes.get('role', user.role) == User.Role.ADMIN and changes.get('approved', user.approved) and changes.get('is_active', user.is_active))
            if user.role == User.Role.ADMIN and user.approved and user.is_active and not remains_admin:
                if not User.objects.filter(role=User.Role.ADMIN, approved=True, is_active=True).exclude(pk=user.pk).exists():
                    return Response({'detail': 'Keep at least one active, approved administrator.'}, status=400)
            changed = [key for key, value in changes.items() if getattr(user, key) != value]
            if changed:
                serializer.save(access_version=user.access_version + 1)
                UserAccessEvent.objects.create(actor=actor, target=user, changed_fields=','.join(sorted(changed)))
            return Response(serializer.data)


    def delete(self, request, pk):
        with access_transaction():
            actor = current_administrator(request.user)
            user = get_object_or_404(User.objects.select_for_update(), pk=pk, removed_at__isnull=True)
            if user.pk == actor.pk:
                return Response({'detail': 'You cannot remove yourself.'}, status=400)
            if user.role == User.Role.ADMIN and user.approved and user.is_active and not User.objects.filter(role=User.Role.ADMIN, approved=True, is_active=True, removed_at__isnull=True).exclude(pk=user.pk).exists():
                return Response({'detail': 'Keep at least one active, approved administrator.'}, status=400)
            user.removed_at = timezone.now()
            user.is_active = user.approved = False
            user.access_version += 1
            user.save(update_fields=['removed_at', 'is_active', 'approved', 'access_version'])
            from .models import Invitation
            Invitation.objects.filter(email__iexact=user.email, accepted_at__isnull=True, revoked_at__isnull=True).update(revoked_at=timezone.now())
            UserAccessEvent.objects.create(actor=actor, target=user, changed_fields='removed')
            return Response(status=204)


class UserAccessList(generics.ListAPIView):
    permission_classes = [AdministratorOnly]
    serializer_class = UserAccessSerializer

    def get_queryset(self):
        query = self.request.query_params.get('q', '').strip()[:200]
        return User.objects.filter(removed_at__isnull=True).filter(Q(email__icontains=query) | Q(first_name__icontains=query) | Q(last_name__icontains=query) | Q(username__icontains=query)).order_by('first_name', 'username')


class UserAccessHistory(generics.ListAPIView):
    permission_classes = [AdministratorOnly]

    def get(self, request, pk):
        get_object_or_404(User, pk=pk)
        events = UserAccessEvent.objects.filter(target_id=pk).select_related('actor').order_by('-created_at', '-id')
        page = self.paginate_queryset(events)
        return self.get_paginated_response([{'actor': e.actor.get_full_name() or e.actor.username, 'changes': e.changed_fields, 'created_at': e.created_at} for e in page])
