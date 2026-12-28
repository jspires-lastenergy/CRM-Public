from django.db import transaction, IntegrityError
from django.db.models import Q, Prefetch, OuterRef
from django.shortcuts import get_object_or_404
from rest_framework import generics, serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import Organization, Activity, StageHistory, ReportAttachment, NextAction, EmailIntake, Opportunity, Contact, OpportunityEvent, RelationshipStage
from .serializers import OrganizationSerializer, OrganizationUpdateSerializer, ActivitySerializer
from .services import audit
from .feature_services import filter_organizations, create_lock
from django.db.models import Min, Max


def per_organization(queryset, aggregate):
    """One value per organization from a correlated subquery over its live child records.

    Subqueries (not aggregates over joins) keep list pages fast: Postgres only evaluates them for the rows it returns,
    joining activities and next actions together no longer multiplies rows, and counting the list skips them entirely.
    """
    from django.db.models import Subquery
    return Subquery(queryset.filter(organization=OuterRef('pk')).order_by().values('organization').annotate(value=aggregate).values('value'))


def activity_annotations():
    """Last interaction and next due date for every organization at once (dashboard roll-ups): one grouped pass is cheapest there."""
    from django.utils import timezone
    return {'last_interaction': Max('activities__occurred_at', filter=Q(activities__occurred_at__lte=timezone.now(), activities__activity_type__in=Activity.INTERACTIONS, activities__deleted_at__isnull=True)),
            'next_due': Min('next_actions__due_date', filter=Q(next_actions__status='open', next_actions__deleted_at__isnull=True))}


def activity_subqueries():
    """activity_annotations for paged lists: the same values, computed only for the rows a page returns."""
    from django.utils import timezone
    return {'last_interaction': per_organization(Activity.objects.filter(occurred_at__lte=timezone.now(), activity_type__in=Activity.INTERACTIONS), Max('occurred_at')),
            'next_due': per_organization(NextAction.objects.filter(status='open'), Min('due_date'))}


def organization_queryset():
    from django.db.models.functions import Length
    from .tracker import outreach_level_expression, tracker_subqueries
    return Organization.objects.select_related('owner', 'stage', 'lead').prefetch_related('support').annotate(
        **activity_subqueries(), **tracker_subqueries(), tracker_length=Length('tracker_id')).annotate(outreach_level=outreach_level_expression())


def activity_queryset(records=None):
    """Activities with everything ActivitySerializer shows, loaded in a fixed number of queries however many rows there are."""
    from .models import ReportDelivery
    records = Activity.objects.all() if records is None else records
    return records.select_related('organization', 'author', 'contact', 'opportunity', 'performed_by', 'related_activity').prefetch_related(
        'participants', 'internal_attendees', 'source_emails',
        Prefetch('deliveries', queryset=ReportDelivery.objects.select_related('recipient')),
        Prefetch('follow_on_activities', queryset=Activity.objects.only('id', 'activity_type', 'occurred_at', 'created_at', 'related_activity_id')),
        Prefetch('follow_up_items', queryset=NextAction.objects.select_related('organization', 'assigned_to', 'contact')),
        Prefetch('attachments', queryset=ReportAttachment.objects.defer('content')))


SORTS = {'tracker_id': ('tracker_length', 'tracker_id'), 'market': ('market', 'name'), 'tier': ('tier', 'name'), 'first_touch': ('first_touch', 'name'),
         'outreach_level': ('outreach_level', 'name'), 'reply_due': ('follow_up_date', 'name'), 'name': ('name',), 'stage': ('stage__position', 'name'), 'lead': ('lead__first_name', 'lead__last_name', 'name'),
         'record_type': ('record_type', 'name'), 'segment': ('segment', 'name'), 'last_interaction': ('last_interaction', 'name'),
         'follow_up': ('follow_up_date', 'name'), 'updated': ('updated_at', 'name')}


class GlobalSearch(APIView):
    # Header search: a few matches per record type, so people can jump straight to a record.
    def get(self, request):
        query = request.query_params.get('q', '').strip()[:200]
        if len(query) < 2:
            return Response({'organizations': [], 'contacts': []})
        organizations = Organization.objects.select_related('stage').filter(Q(name__icontains=query) | Q(website__icontains=query) | Q(project_site__icontains=query) | Q(market__icontains=query)).order_by('name', 'id')[:8]
        contacts = Contact.objects.select_related('organization').filter(Q(name__icontains=query) | Q(email__icontains=query)).order_by('-is_active', 'name', 'id')[:6]
        return Response({
            'organizations': [{'id': str(o.pk), 'name': o.name, 'detail': ' · '.join(v for v in [o.record_type, o.stage.name] if v)} for o in organizations],
            'contacts': [{'id': str(c.pk), 'organization': str(c.organization_id), 'name': c.name, 'detail': ' · '.join(v for v in [c.job_title, c.organization.name] if v)} for c in contacts],
        })


class OrganizationList(generics.ListCreateAPIView):
    serializer_class = OrganizationSerializer

    def get_queryset(self):
        queryset = organization_queryset()
        from .opportunities import personal_organization_query
        scope = serializers.ChoiceField(choices=['mine', 'team']).run_validation(self.request.query_params.get('scope', 'team'))
        if scope == 'mine':
            # No DISTINCT: support is matched with EXISTS, so no row repeats, and DISTINCT would compute every row's subqueries before paging.
            queryset = queryset.filter(personal_organization_query(self.request.user))
        if self.request.query_params.get('stale') == 'true':
            from .dashboard import attention_queryset
            queryset = queryset.filter(pk__in=attention_queryset().values('pk'))
        if self.request.query_params.get('subsegment'):
            queryset = queryset.filter(subsegment=self.request.query_params['subsegment'])
        sort = self.request.query_params.get('sort', 'name')
        descending = sort.startswith('-')
        fields = SORTS.get(sort.lstrip('-'), SORTS['name'])
        from django.db.models import F
        # Every field takes the chosen direction except a trailing name tie-break.
        primary = fields[:-1] if len(fields) > 1 and fields[-1] == 'name' else fields
        order = [F(f).desc(nulls_last=True) if descending else F(f).asc(nulls_last=True) for f in primary] + [*fields[len(primary):], 'id']
        return filter_organizations(queryset, self.request.query_params).order_by(*order)

    @transaction.atomic
    def perform_create(self, serializer):
        create_lock()
        owner = serializer.validated_data.pop('owner', None) or self.request.user
        organization = serializer.save(owner=owner, created_by=self.request.user, updated_by=self.request.user)
        StageHistory.objects.create(organization=organization, stage=organization.stage, actor=self.request.user)
        audit(self.request.user, organization, 'organization.created', ['name', 'website', 'lead', 'stage'])


class OrganizationDetail(APIView):
    def get(self, request, pk):
        return Response(OrganizationSerializer(get_object_or_404(organization_queryset(), pk=pk)).data)

    @transaction.atomic
    def patch(self, request, pk):
        organization = get_object_or_404(Organization.objects.select_for_update(), pk=pk)
        serializer = OrganizationUpdateSerializer(organization, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        version = serializer.validated_data.pop('version', None)
        if version is None:
            return Response({'version': ['Include the record version.']}, status=400)
        if version != organization.version:
            return Response({'detail': 'This organization changed. Reload it before saving.'}, status=409)
        def differs(field, value):
            if field == 'support':
                return set(organization.support.values_list('pk', flat=True)) != {u.pk for u in value}
            return getattr(organization, field) != value
        changed = [field for field, value in serializer.validated_data.items() if differs(field, value)]
        if changed:
            previous_stage_id = organization.stage_id
            serializer.save(updated_by=request.user, version=organization.version + 1)
            if previous_stage_id != organization.stage_id:
                StageHistory.objects.create(organization=organization, previous_stage_id=previous_stage_id, stage=organization.stage, actor=request.user)
            audit(request.user, organization, 'organization.updated', changed)
        return Response(OrganizationSerializer(organization_queryset().get(pk=organization.pk)).data)


class ActivityEditSerializer(serializers.ModelSerializer):
    """The Activity Log columns people correct after logging: date, channel, milestone, summary and next step agreed."""
    class Meta:
        model = Activity
        fields = ['activity_type', 'occurred_at', 'milestone', 'notes', 'next_steps']
        extra_kwargs = {'notes': {'allow_blank': False}}

    def validate_occurred_at(self, value):
        from django.utils import timezone
        if value > timezone.now():
            raise serializers.ValidationError('A completed activity cannot be dated in the future.')
        return value


class ActivityDetail(APIView):
    # Edits an Activity Log entry, or moves it onto an opportunity (older clients).
    write_capability = 'activity.write'

    @transaction.atomic
    def patch(self, request, pk):
        activity = get_object_or_404(Activity.objects.select_for_update(), pk=pk)
        if set(request.data) != {'opportunity'}:
            if not request.data or set(request.data) - set(ActivityEditSerializer.Meta.fields):
                return Response({'detail': 'Only date, channel, milestone, summary and next step can be changed.'}, status=400)
            serializer = ActivityEditSerializer(activity, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            changed = [f for f, v in serializer.validated_data.items() if getattr(activity, f) != v]
            if changed:
                if 'occurred_at' in changed:
                    activity.date_only = False
                serializer.save()
                if 'occurred_at' in changed:
                    activity.save(update_fields=['date_only'])
                audit(request.user, activity.organization, 'activity.updated', changed)
            activity = activity_queryset().get(pk=activity.pk)
            return Response(ActivitySerializer(activity).data)
        opportunity = None
        if request.data['opportunity']:
            opportunity = get_object_or_404(Opportunity, pk=serializers.UUIDField().run_validation(request.data['opportunity']), organization_id=activity.organization_id)
        if activity.opportunity_id != getattr(opportunity, 'pk', None):
            activity.opportunity = opportunity
            activity.save(update_fields=['opportunity', 'updated_at'])
            audit(request.user, activity.organization, 'activity.moved', ['opportunity'])
        return Response(ActivitySerializer(activity).data)


class ActivityFeed(generics.ListAPIView):
    serializer_class = ActivitySerializer

    def get_queryset(self):
        records = activity_queryset()
        from .opportunities import personal_activity_query
        scope = serializers.ChoiceField(choices=['mine', 'team']).run_validation(self.request.query_params.get('scope', 'team'))
        if scope == 'mine':
            records = records.filter(personal_activity_query(self.request.user)).distinct()
        if self.request.query_params.get('opportunity'):
            records = records.filter(opportunity_id=serializers.UUIDField().run_validation(self.request.query_params['opportunity']))
        if self.request.query_params.get('portfolio'):
            from .models import Opportunity
            portfolio = serializers.ChoiceField(choices=Opportunity.Portfolio.values).run_validation(self.request.query_params['portfolio'])
            records = records.filter(opportunity__portfolio=portfolio)
        # Activity Log search: counterparty, Account ID, owner, milestone, summary or next step.
        query = self.request.query_params.get('q', '').strip()[:200]
        if query:
            records = records.filter(Q(organization__name__icontains=query) | Q(organization__tracker_id__iexact=query) | Q(notes__icontains=query)
                                     | Q(next_steps__icontains=query) | Q(milestone__icontains=query) | Q(legacy_actor__icontains=query)
                                     | Q(performed_by__first_name__icontains=query) | Q(performed_by__last_name__icontains=query))
        if self.request.query_params.get('days'):
            from django.utils import timezone
            from .feature_services import period_start
            days = serializers.ChoiceField(choices=['7', '30', '90', 'all']).run_validation(self.request.query_params['days'])
            records = records.filter(occurred_at__lte=timezone.now())
            if days != 'all':
                records = records.filter(occurred_at__gte=period_start(int(days)))
        if self.request.query_params.get('activity_type'):
            # "touches": every interaction (all channels but internal notes), as the Dashboard's Touches tile counts.
            kind = serializers.ChoiceField(choices=['touches', *Activity.Type.values]).run_validation(self.request.query_params['activity_type'])
            records = records.filter(activity_type__in=Activity.INTERACTIONS) if kind == 'touches' else records.filter(activity_type=kind)
        if self.request.query_params.get('organization'):
            records = records.filter(organization_id=serializers.UUIDField().run_validation(self.request.query_params['organization']))
        return records


class ActivityList(generics.ListCreateAPIView):
    serializer_class = ActivitySerializer
    write_capability = 'activity.write'

    def get_queryset(self):
        organization = get_object_or_404(Organization, pk=self.kwargs['pk'])
        records = activity_queryset().filter(organization=organization)
        if self.request.query_params.get('q'):
            records = records.filter(notes__icontains=self.request.query_params['q'].strip()[:200])
        if self.request.query_params.get('activity'):
            records = records.filter(pk=serializers.UUIDField().run_validation(self.request.query_params['activity']))
        if self.request.query_params.get('general') == 'true':
            records = records.filter(opportunity__isnull=True)
        return records

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        organization = get_object_or_404(Organization.objects.select_for_update(), pk=kwargs['pk'])
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        participants = values.pop('participants', [])
        attendees = values.pop('internal_attendees', [])
        recipients = values.pop('notify_users', [])
        extra_recipients = values.pop('notify_emails', [])
        values.pop('email_summary', None)
        new_contacts = values.pop('new_contacts', [])
        new_opportunity = values.pop('new_opportunity', None)
        new_stage = values.pop('opportunity_stage', None)
        organization_stage = values.pop('organization_stage', None)
        combined = bool(new_contacts or new_opportunity or new_stage or organization_stage)
        from .reporting import delivery_recipients, queue_deliveries
        recipient_map = delivery_recipients(recipients, extra_recipients)
        attachment_ids = values.pop('attachment_ids', [])
        email_ids = values.pop('email_ids', [])
        if len(set(email_ids)) != len(email_ids):
            return Response({'email_ids': 'Choose each email once.'}, status=400)
        follow_ups = values.pop('follow_ups', [])
        plan = [{'title': item['title'], 'assigned_to': item['assigned_to'].pk, 'due_date': str(item['due_date'])} for item in follow_ups]
        if len(set(attachment_ids)) != len(attachment_ids):
            return Response({'attachment_ids': 'Choose each attachment once.'}, status=400)
        existing = Activity.objects.filter(request_id=values['request_id']).first()
        if existing and combined:
            # A retried combined log: the first attempt already created everything.
            if (existing.organization_id == organization.pk and existing.author_id == request.user.pk
                    and existing.activity_type == values['activity_type'] and existing.notes == values['notes']):
                return Response(ActivitySerializer(existing).data, status=200)
            return Response({'detail': 'This request ID has already been used.'}, status=409)
        if existing:
            if (existing.organization_id == organization.pk and existing.author_id == request.user.pk
                    and all(getattr(existing, k) == v for k, v in values.items())
                    and set(existing.participants.values_list('pk', flat=True)) == {c.pk for c in participants}
                    and set(existing.internal_attendees.values_list('pk', flat=True)) == {u.pk for u in attendees}
                    and {email.lower() for email in existing.deliveries.values_list('email', flat=True)} == set(recipient_map)
                    and set(existing.attachments.values_list('pk', flat=True)) == set(attachment_ids)
                    and set(existing.source_emails.values_list('pk', flat=True)) == set(email_ids)
                    and existing.follow_up_plan == plan):
                return Response(ActivitySerializer(existing).data, status=200)
            return Response({'detail': 'This request ID has already been used.'}, status=409)
        attachments = list(ReportAttachment.objects.select_for_update().filter(pk__in=attachment_ids, uploaded_by=request.user, activity__isnull=True, email__isnull=True).defer('content'))
        if len(attachments) != len(attachment_ids):
            return Response({'attachment_ids': 'An attachment is unavailable or already used.'}, status=400)
        emails = list(EmailIntake.objects.select_for_update().filter(pk__in=email_ids, uploaded_by=request.user, status='pending', activity__isnull=True).order_by('pk'))
        if len(emails) != len(email_ids):
            return Response({'email_ids': 'An email is unavailable, belongs to another employee, or is already logged.'}, status=400)
        try:
            with transaction.atomic():
                participants = list(participants) + [Contact.objects.create(organization=organization, created_by=request.user, updated_by=request.user, **item) for item in new_contacts]
                if new_opportunity:
                    opportunity = Opportunity.objects.create(organization=organization, lead=request.user, created_by=request.user, updated_by=request.user,
                                                             stage=new_stage or RelationshipStage.objects.get(pk='unclassified'), **new_opportunity)
                    OpportunityEvent.objects.create(opportunity=opportunity, actor=request.user, changes={'created': {'to': opportunity.portfolio}})
                    values['opportunity'] = opportunity
                elif new_stage:
                    opportunity = Opportunity.objects.select_for_update().get(pk=values['opportunity'].pk)
                    if opportunity.stage_id != new_stage.pk:
                        OpportunityEvent.objects.create(opportunity=opportunity, actor=request.user, changes={'stage': {'from': opportunity.stage_id, 'to': new_stage.pk}})
                        opportunity.stage, opportunity.updated_by, opportunity.version = new_stage, request.user, opportunity.version + 1
                        opportunity.save(update_fields=['stage', 'updated_by', 'version', 'updated_at'])
                if organization_stage and organization.stage_id != organization_stage.pk:
                    StageHistory.objects.create(organization=organization, previous_stage_id=organization.stage_id, stage=organization_stage, actor=request.user)
                    organization.stage, organization.updated_by, organization.version = organization_stage, request.user, organization.version + 1
                    organization.save(update_fields=['stage', 'updated_by', 'version', 'updated_at'])
                activity = Activity.objects.create(organization=organization, author=request.user, performed_by=request.user, follow_up_plan=plan, **values)
                activity.participants.set(participants)
                activity.internal_attendees.set(attendees)
                from django.utils import timezone
                for email in emails:
                    email.activity = activity
                    email.status = 'accepted'
                    email.reviewed_by = request.user
                    email.reviewed_at = timezone.now()
                    email.version += 1
                    email.save(update_fields=['activity', 'status', 'reviewed_by', 'reviewed_at', 'version'])
                ReportAttachment.objects.filter(pk__in=attachment_ids).update(activity=activity)
                queue_deliveries(activity, recipient_map)
                from uuid import uuid5
                for index, item in enumerate(follow_ups):
                    NextAction.objects.create(organization=organization, activity=activity, created_by=request.user, updated_by=request.user, contact=values.get('contact') or (participants[0] if len(participants) == 1 else None), request_id=uuid5(activity.request_id, f'follow-up:{index}'), **item)
        except IntegrityError:
            return Response({'detail': 'This request ID has already been used.'}, status=409)
        audit(request.user, organization, 'activity.created', ['activity_type', 'occurred_at', 'notes', 'related_activity', 'source_emails', 'follow_ups']
              + [name for name, used in [('new_contacts', new_contacts), ('new_opportunity', new_opportunity), ('opportunity_stage', new_stage), ('stage', organization_stage)] if used])
        from .reporting import dispatch_report
        transaction.on_commit(lambda: dispatch_report(activity.pk))
        return Response(ActivitySerializer(activity).data, status=201)
