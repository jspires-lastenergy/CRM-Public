from datetime import timedelta
from django.conf import settings
from rest_framework import serializers
from django.db import transaction, IntegrityError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import Organization, Contact, NextAction, SavedView, RelationshipStage, StageHistory
from .feature_serializers import ContactSerializer, ContactUpdateSerializer, NextActionSerializer, NextActionUpdateSerializer, SavedViewSerializer, StageSerializer, StageHistorySerializer
from .feature_services import business_today, filter_organizations
from .services import audit


class ContactList(generics.ListCreateAPIView):
    serializer_class = ContactSerializer

    def get_queryset(self):
        from django.db.models import Max, Q, OuterRef, Subquery
        from .models import Activity
        # Last touched as correlated subqueries: evaluated only for the page returned, and the list keeps its name order.
        primary = Activity.objects.filter(contact=OuterRef('pk')).order_by().values('contact').annotate(value=Max('occurred_at')).values('value')
        participant = (Activity.participants.through.objects.filter(contact=OuterRef('pk'), activity__deleted_at__isnull=True).order_by()
                       .values('contact').annotate(value=Max('activity__occurred_at')).values('value'))
        queryset = Contact.objects.select_related('organization__lead').annotate(touched_primary=Subquery(primary), touched_participant=Subquery(participant))
        if self.request.query_params.get('organization'):
            queryset = queryset.filter(organization_id=str(serializers.UUIDField().run_validation(self.request.query_params['organization'])))
        query = self.request.query_params.get('q', '').strip()[:200]
        location = self.request.query_params.get('location', '').strip()[:300]
        return queryset.filter(location__icontains=location).filter(Q(name__icontains=query) | Q(email__icontains=query) | Q(phone__icontains=query) | Q(job_title__icontains=query) | Q(notes__icontains=query) | Q(organization__name__icontains=query))

    @transaction.atomic
    def perform_create(self, serializer):
        # Lock the organization so concurrent duplicate-email checks cannot race.
        organization = get_object_or_404(Organization.objects.select_for_update(), pk=serializer.validated_data['organization'].pk)
        email = serializer.validated_data.get('email', '')
        if email and Contact.objects.filter(organization=organization, email__iexact=email).exists():
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'email': 'This email already belongs to a contact at this organization.'})
        contact = serializer.save(created_by=self.request.user, updated_by=self.request.user)
        audit(self.request.user, organization, 'contact.created', ['name', 'job_title', 'email', 'phone'])


class VersionedDetail(APIView):
    model = None
    serializer_class = None
    update_serializer_class = None
    action = None

    def get(self, request, pk):
        return Response(self.serializer_class(get_object_or_404(self.model, pk=pk)).data)

    @transaction.atomic
    def patch(self, request, pk):
        item = get_object_or_404(self.model.objects.select_for_update(), pk=pk)
        serializer = self.update_serializer_class(item, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        version = serializer.validated_data.pop('version', None)
        if version is None:
            return Response({'version': ['Include the record version.']}, status=400)
        if item.version != version:
            return Response({'detail': 'This record changed. Reload it before saving.'}, status=409)
        changed = [k for k, v in serializer.validated_data.items() if getattr(item, k) != v]
        if changed:
            extra = {'updated_by': request.user, 'version': item.version + 1}
            if self.model == NextAction:
                extra['completed_at'] = (item.completed_at or timezone.now()) if serializer.validated_data.get('status', item.status) == 'completed' else None
            try:
                with transaction.atomic():
                    serializer.save(**extra)
            except IntegrityError:
                return Response({'detail': 'A record with this email already exists. Reload and review it.'}, status=409)
            audit(request.user, item.organization, self.action, changed)
        return Response(self.serializer_class(item).data)


class ContactDetail(VersionedDetail):
    model = Contact
    serializer_class = ContactSerializer
    update_serializer_class = ContactUpdateSerializer
    action = 'contact.updated'


class NextActionList(generics.ListCreateAPIView):
    serializer_class = NextActionSerializer

    def get_queryset(self):
        queryset = NextAction.objects.select_related('organization', 'assigned_to', 'contact', 'activity__opportunity')
        params = self.request.query_params
        if params.get('opportunity'):
            queryset = queryset.filter(activity__opportunity_id=serializers.UUIDField().run_validation(params['opportunity']))
        if params.get('organization'):
            queryset = queryset.filter(organization_id=serializers.UUIDField().run_validation(params['organization']))
        if params.get('assigned_to'):
            if not params['assigned_to'].isdigit():
                from rest_framework.exceptions import ValidationError
                raise ValidationError({'assigned_to': 'Invalid employee.'})
            queryset = queryset.filter(assigned_to_id=params['assigned_to'])
        status = params.get('status', 'open')
        if status not in {'all', 'open', 'completed', 'cancelled'}:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({'status': 'Invalid status.'})
        if status != 'all':
            queryset = queryset.filter(status=status)
        if params.get('overdue') == 'true':
            queryset = queryset.filter(status='open', due_date__lt=business_today())
        return queryset

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        existing = NextAction.objects.filter(request_id=data['request_id']).first()
        if existing:
            if existing.created_by_id == request.user.pk and all(getattr(existing, k) == v for k, v in data.items()):
                return Response(self.get_serializer(existing).data)
            return Response({'detail': 'This request ID has already been used.'}, status=409)
        try:
            with transaction.atomic():
                action = serializer.save(created_by=request.user, updated_by=request.user, completed_at=timezone.now() if data.get('status') == 'completed' else None)
        except IntegrityError:
            return Response({'detail': 'This request ID has already been used.'}, status=409)
        audit(request.user, action.organization, 'action.created', ['title', 'assigned_to', 'due_date', 'contact', 'status'])
        return Response(self.get_serializer(action).data, status=201)


class NextActionDetail(VersionedDetail):
    model = NextAction
    serializer_class = NextActionSerializer
    update_serializer_class = NextActionUpdateSerializer
    action = 'action.updated'


class StageList(generics.ListAPIView):
    queryset = RelationshipStage.objects.filter(is_active=True)
    serializer_class = StageSerializer
    pagination_class = None


class StageHistoryList(generics.ListAPIView):
    serializer_class = StageHistorySerializer

    def get_queryset(self):
        get_object_or_404(Organization, pk=self.kwargs['pk'])
        return StageHistory.objects.filter(organization_id=self.kwargs['pk']).select_related('actor', 'stage', 'previous_stage')


class SavedViewList(generics.ListCreateAPIView):
    serializer_class = SavedViewSerializer
    write_capability = 'organization.read'
    pagination_class = None

    def get_queryset(self):
        return SavedView.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        from rest_framework.exceptions import ValidationError
        if SavedView.objects.filter(user=self.request.user, name=serializer.validated_data['name']).exists():
            raise ValidationError({'name': 'You already have a view with this name.'})
        try:
            with transaction.atomic():
                serializer.save(user=self.request.user)
        except IntegrityError:
            raise ValidationError({'name': 'You already have a view with this name.'})


class SavedViewDetail(generics.DestroyAPIView):
    write_capability = 'organization.read'

    def get_queryset(self):
        return SavedView.objects.filter(user=self.request.user)


class Reports(APIView):
    def get(self, request):
        organizations = filter_organizations(Organization.objects.all(), request.query_params)
        actions = NextAction.objects.filter(organization__in=organizations)
        today = business_today()
        return Response({
            'as_of': str(today), 'time_zone': settings.BUSINESS_TIME_ZONE,
            'organizations': organizations.count(),
            'active_contacts': Contact.objects.filter(organization__in=organizations, is_active=True).count(),
            'open_actions': actions.filter(status='open').count(),
            'overdue_actions': actions.filter(status='open', due_date__lt=today).count(),
            'due_next_seven_days': actions.filter(status='open', due_date__range=(today, today + timedelta(days=7))).count(),
            'by_stage': list(organizations.values('stage_id', 'stage__name').annotate(count=Count('id')).order_by('stage__position')),
            'by_owner': list(organizations.values('owner_id', 'owner__first_name', 'owner__last_name', 'owner__username').annotate(count=Count('id')).order_by('owner__first_name')),
        })



class ContactOptions(APIView):
    def get(self, request, pk):
        get_object_or_404(Organization, pk=pk)
        return Response([{'id': str(c.pk), 'name': c.name, 'email': c.email, 'is_active': c.is_active} for c in Contact.objects.filter(organization_id=pk)])



class SourceReferences(APIView):
    def get(self, request, pk):
        organization = get_object_or_404(Organization, pk=pk)
        return Response([{'source': ref.source, 'external_id': ref.external_id, 'row_number': ref.row_number, 'imported_at': ref.batch.committed_at} for ref in organization.external_references.select_related('batch').order_by('id')])
