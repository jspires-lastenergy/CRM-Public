from datetime import timedelta
from django.db import transaction
from django.db.models import Max, Min, Q, Exists, OuterRef
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from identity.models import User
from .models import Activity, Opportunity, OpportunityEvent, RelationshipStage, Organization
from .serializers import StrictSerializer, OrganizationSerializer
from .services import audit
from .feature_services import business_today


def personal_activity_query(user):
    named = Q(performed_by__isnull=True, legacy_actor__iexact=user.get_full_name()) if user.get_full_name() else Q(pk__in=[])
    return Q(performed_by=user) | Q(performed_by__isnull=True, legacy_actor='', author=user) | Q(internal_attendees=user) | named


def personal_organization_query(user):
    # Mine: organizations I lead or support, plus unassigned ones I own.
    supported = Organization.support.through.objects.filter(organization_id=OuterRef('pk'), user=user)
    named = Q(lead__isnull=True, legacy_lead__iexact=user.get_full_name()) if user.get_full_name() else Q(pk__in=[])
    return Q(lead=user) | Q(Exists(supported)) | Q(lead__isnull=True, owner=user) | named


def opportunity_queryset():
    return Opportunity.objects.select_related('organization', 'stage', 'lead').prefetch_related('support').annotate(
        last_interaction=Max('activities__occurred_at', filter=Q(activities__occurred_at__lte=timezone.now(), activities__activity_type__in=Activity.INTERACTIONS, activities__deleted_at__isnull=True)),
        next_due=Min('activities__follow_up_items__due_date', filter=Q(activities__follow_up_items__status='open', activities__follow_up_items__deleted_at__isnull=True, activities__deleted_at__isnull=True)))


def filtered_opportunities(params, user):
    result = opportunity_queryset()
    scope = serializers.ChoiceField(choices=['mine', 'team']).run_validation(params.get('scope', 'team'))
    if scope == 'mine':
        result = result.filter(Q(lead=user) | Q(support=user)).distinct()
    if params.get('portfolio'):
        portfolio = serializers.ChoiceField(choices=Opportunity.Portfolio.values).run_validation(params['portfolio'])
        result = result.filter(portfolio=portfolio)
    if params.get('organization'):
        result = result.filter(organization_id=serializers.UUIDField().run_validation(params['organization']))
    if params.get('lead'):
        result = result.filter(lead_id=serializers.IntegerField(min_value=1).run_validation(params['lead']))
    if params.get('stage'):
        stage = serializers.PrimaryKeyRelatedField(queryset=RelationshipStage.objects.filter(is_active=True)).run_validation(params['stage'])
        result = result.filter(stage=stage)
    query = params.get('q', '').strip()[:200]
    if query:
        result = result.filter(Q(title__icontains=query) | Q(organization__name__icontains=query) | Q(project_site__icontains=query) | Q(external_id__icontains=query) | Q(market__icontains=query) | Q(notes__icontains=query))
    return result


class OpportunitySerializer(StrictSerializer):
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    stage_name = serializers.CharField(source='stage.name', read_only=True)
    lead = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True), allow_null=True, required=False)
    support = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True), many=True, required=False)
    lead_name = serializers.SerializerMethodField()
    support_names = serializers.SerializerMethodField()
    last_interaction = serializers.DateTimeField(read_only=True, allow_null=True)
    next_due = serializers.DateField(read_only=True, allow_null=True)
    is_stale = serializers.SerializerMethodField()
    version = serializers.IntegerField(read_only=True)

    class Meta:
        model = Opportunity
        fields = ['id', 'organization', 'organization_name', 'title', 'portfolio', 'stage', 'stage_name', 'lead', 'lead_name',
                  'support', 'support_names', 'legacy_lead', 'legacy_support', 'record_type', 'segment', 'market', 'tier',
                  'instrument', 'project_site', 'next_step', 'follow_up_date', 'notes', 'latitude', 'longitude', 'location_label',
                  'source', 'external_id', 'legacy_fields', 'created_by', 'created_at', 'updated_at', 'version', 'request_id', 'last_interaction', 'next_due', 'is_stale']
        read_only_fields = ['id', 'source', 'external_id', 'legacy_lead', 'legacy_support', 'created_by', 'created_at', 'updated_at']

    validate_stage = OrganizationSerializer.validate_stage
    validate_legacy_fields = OrganizationSerializer.validate_legacy_fields

    def validate(self, data):
        if self.instance and data.get('organization', self.instance.organization) != self.instance.organization:
            raise serializers.ValidationError({'organization': 'Keep this record linked to its original organization.'})
        if self.instance and data.get('request_id', self.instance.request_id) != self.instance.request_id:
            raise serializers.ValidationError({'request_id': 'The submission identity cannot change.'})
        lat, lon = data.get('latitude', getattr(self.instance, 'latitude', None)), data.get('longitude', getattr(self.instance, 'longitude', None))
        if (lat is None) != (lon is None) or (lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180)):
            raise serializers.ValidationError({'latitude': 'Provide both coordinates: latitude -90 to 90, longitude -180 to 180.'})
        return data

    def get_lead_name(self, obj):
        return (obj.lead.get_full_name() or obj.lead.username) if obj.lead_id else (obj.legacy_lead or 'Unassigned')

    def get_support_names(self, obj):
        return [u.get_full_name() or u.username for u in obj.support.all()]

    def get_is_stale(self, obj):
        return needs_attention(obj)


def needs_attention(obj):
    if obj.stage_id in {'closed', 'not-interested', 'on-hold'}:
        return False
    dates = [d for d in [getattr(obj, 'next_due', None), getattr(obj, 'follow_up_date', None)] if d]
    return ((getattr(obj, 'last_interaction', None) or obj.created_at) <= timezone.now() - timedelta(days=14)
            or bool(dates and min(dates) < business_today()))


class OpportunityUpdateSerializer(OpportunitySerializer):
    version = serializers.IntegerField(min_value=1, required=True)


class OpportunityList(generics.ListCreateAPIView):
    serializer_class = OpportunitySerializer

    def get_queryset(self):
        return filtered_opportunities(self.request.query_params, self.request.user)

    @transaction.atomic
    def perform_create(self, serializer):
        get_object_or_404(Organization.objects.select_for_update(), pk=serializer.validated_data['organization'].pk)
        item = serializer.save(created_by=self.request.user, updated_by=self.request.user)
        OpportunityEvent.objects.create(opportunity=item, actor=self.request.user, changes={'created': {'to': item.portfolio}})
        audit(self.request.user, item.organization, 'opportunity.created', ['title', 'portfolio', 'stage'])


class OpportunityDetail(APIView):
    def get(self, request, pk):
        return Response(OpportunitySerializer(get_object_or_404(opportunity_queryset(), pk=pk)).data)

    @transaction.atomic
    def patch(self, request, pk):
        item = get_object_or_404(Opportunity.objects.select_for_update(), pk=pk)
        serializer = OpportunityUpdateSerializer(item, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        version = serializer.validated_data.pop('version', None)
        if version is None:
            return Response({'version': 'Include the current version.'}, status=400)
        if item.version != version:
            return Response({'detail': 'This record changed. Reload before saving.'}, status=409)
        changes = {}
        for key, value in serializer.validated_data.items():
            if key == 'support':
                old, new = sorted(item.support.values_list('pk', flat=True)), sorted(u.pk for u in value)
            else:
                old, new = getattr(item, key), value
                old, new = getattr(old, 'pk', old), getattr(new, 'pk', new)
            if old != new:
                changes[key] = {'from': str(old) if not isinstance(old, list) else old, 'to': str(new) if not isinstance(new, list) else new}
        if changes:
            serializer.save(updated_by=request.user, version=item.version + 1)
            OpportunityEvent.objects.create(opportunity=item, actor=request.user, changes=changes)
            audit(request.user, item.organization, 'opportunity.updated', list(changes))
        return Response(OpportunitySerializer(opportunity_queryset().get(pk=item.pk)).data)


class OpportunityHistory(APIView):
    def get(self, request, pk):
        item = get_object_or_404(Opportunity, pk=pk)
        return Response([{'id': e.pk, 'actor': e.actor.get_full_name() or e.actor.username, 'changes': e.changes, 'created_at': e.created_at}
                         for e in item.events.select_related('actor')[:50]])

