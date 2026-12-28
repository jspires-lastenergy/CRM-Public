from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView
from identity.permissions import capabilities
from .models import Activity, Contact, DeletionBatch, NextAction, Opportunity, Organization
from .services import audit

# Recoverable deletion. Deleting a record hides it and everything that belongs to it, as one batch;
# administrators can restore a batch from Recently Deleted.
MODELS = {'organization': Organization, 'opportunity': Opportunity, 'contact': Contact, 'activity': Activity}


def is_admin(user):
    return 'user.manage' in capabilities(user)


def creator_id(record):
    return record.author_id if isinstance(record, Activity) else record.created_by_id


def label(kind, record):
    if kind == 'activity':
        return f'{record.get_activity_type_display()} · {timezone.localtime(record.occurred_at):%b %-d, %Y}'
    return record.title if kind == 'opportunity' else record.name


def dependents(kind, record):
    """Primary keys removed together with the record, by model. Evaluated before anything changes."""
    pks = lambda qs: list(qs.values_list('pk', flat=True))
    if kind == 'organization':
        return {Organization: [record.pk], Contact: pks(record.contacts.all()), Opportunity: pks(record.opportunities.all()),
                Activity: pks(record.activities.all()), NextAction: pks(record.next_actions.all())}
    if kind == 'opportunity':
        activities = pks(record.activities.all())
        return {Opportunity: [record.pk], Activity: activities, NextAction: pks(NextAction.objects.filter(activity_id__in=activities))}
    if kind == 'activity':
        return {Activity: [record.pk], NextAction: pks(record.follow_up_items.all())}
    return {Contact: [record.pk]}


def summary(kind, record, removed):
    names = {Contact: 'contacts', Opportunity: 'opportunities', Activity: 'activities', NextAction: 'next_steps'}
    return {names[model]: len(ids) for model, ids in removed.items() if model is not MODELS[kind] and ids}


def target(request, lock=False):
    kind = serializers.ChoiceField(choices=list(MODELS)).run_validation(request.data.get('kind') if request.method == 'POST' else request.query_params.get('kind'))
    pk = serializers.UUIDField().run_validation(request.data.get('id') if request.method == 'POST' else request.query_params.get('id'))
    queryset = MODELS[kind].objects.select_for_update() if lock else MODELS[kind].objects
    return kind, get_object_or_404(queryset, pk=pk)


class DeletionPreview(APIView):
    def get(self, request):
        kind, record = target(request)
        return Response({'label': label(kind, record), 'counts': summary(kind, record, dependents(kind, record)),
                         'allowed': is_admin(request.user) or creator_id(record) == request.user.pk})


class DeletionList(APIView):
    write_capability = 'organization.write'

    def get(self, request):
        if not is_admin(request.user):
            raise PermissionDenied('Only administrators can view deleted records.')
        batches = DeletionBatch.objects.filter(restored_at__isnull=True).select_related('deleted_by')[:200]
        return Response([{'id': str(b.pk), 'kind': b.kind, 'label': b.label, 'organization_name': b.organization_name, 'counts': b.counts,
                          'deleted_by': b.deleted_by.get_full_name() or b.deleted_by.username, 'deleted_at': b.deleted_at} for b in batches])

    @transaction.atomic
    def post(self, request):
        kind, record = target(request, lock=True)
        if not (is_admin(request.user) or creator_id(record) == request.user.pk):
            raise PermissionDenied('Only the person who created this record or an administrator can delete it.')
        organization = record if kind == 'organization' else record.organization
        removed = dependents(kind, record)
        counts = summary(kind, record, removed)
        batch = DeletionBatch.objects.create(kind=kind, record_id=record.pk, label=label(kind, record)[:300], organization_name=organization.name,
                                             counts=counts, deleted_by=request.user)
        now = timezone.now()
        for model, ids in removed.items():
            model.objects.filter(pk__in=ids).update(deleted_at=now, deleted_by=request.user, deletion_batch=batch)
        audit(request.user, organization, f'{kind}.deleted', list(counts) or [kind])
        return Response({'id': str(batch.pk), 'label': batch.label, 'counts': counts}, status=201)


class DeletionRestore(APIView):
    write_capability = 'organization.write'

    @transaction.atomic
    def post(self, request, pk):
        if not is_admin(request.user):
            raise PermissionDenied('Only administrators can restore deleted records.')
        batch = get_object_or_404(DeletionBatch.objects.select_for_update(), pk=pk, restored_at__isnull=True)
        record = MODELS[batch.kind].all_objects.get(pk=batch.record_id)
        organization = record if batch.kind == 'organization' else record.organization
        if organization.deleted_at and organization.deletion_batch_id != batch.pk:
            return Response({'detail': f'Restore the organization "{organization.name}" first.'}, status=409)
        if batch.kind == 'activity' and record.opportunity_id and record.opportunity.deleted_at:
            return Response({'detail': f'Restore the opportunity "{record.opportunity.title}" first.'}, status=409)
        returning = Contact.all_objects.filter(deletion_batch=batch).exclude(email='')
        clash = Q()
        for contact in returning:
            clash |= Q(organization_id=contact.organization_id, email__iexact=contact.email)
        if returning and Contact.objects.filter(clash).exists():
            return Response({'detail': 'A contact with the same email was added since this was deleted. Remove or change it first.'}, status=409)
        try:
            with transaction.atomic():
                for model in [Organization, Contact, Opportunity, Activity, NextAction]:
                    model.all_objects.filter(deletion_batch=batch).update(deleted_at=None, deleted_by=None, deletion_batch=None)
        except IntegrityError:
            return Response({'detail': 'This could not be restored because it conflicts with a current record.'}, status=409)
        batch.restored_at, batch.restored_by = timezone.now(), request.user
        batch.save(update_fields=['restored_at', 'restored_by'])
        audit(request.user, organization, f'{batch.kind}.restored', list(batch.counts) or [batch.kind])
        return Response({'id': str(batch.pk), 'label': batch.label})
