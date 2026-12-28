from collections.abc import Mapping
from django.db.models import Q
from rest_framework import serializers
from identity.models import User
from .models import Organization, Activity, Contact, Opportunity, RelationshipStage


def prefetched(obj, name):
    """Whether a list view already loaded this relation for every row (see views.activity_queryset)."""
    return name in getattr(obj, '_prefetched_objects_cache', {})


class StrictSerializer(serializers.ModelSerializer):
    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            return super().to_internal_value(data)
        unexpected = set(data) - {name for name, field in self.fields.items() if not field.read_only}
        if unexpected:
            raise serializers.ValidationError({name: 'This field cannot be set.' for name in unexpected})
        return super().to_internal_value(data)


class OrganizationSerializer(StrictSerializer):
    # The organization is the tracked record: Deal Tracker fields live here and correspondence is logged against it.
    owner = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True), required=False)
    owner_name = serializers.SerializerMethodField()
    lead = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True), allow_null=True, required=False)
    support = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True), many=True, required=False)
    lead_name = serializers.SerializerMethodField()
    support_names = serializers.SerializerMethodField()
    stage_name = serializers.CharField(source='stage.name', read_only=True)
    next_due_date = serializers.SerializerMethodField()
    last_interaction = serializers.SerializerMethodField()
    is_stale = serializers.SerializerMethodField()
    first_touch = serializers.SerializerMethodField()
    outreach_level = serializers.SerializerMethodField()
    workbook = serializers.SerializerMethodField()
    version = serializers.IntegerField(read_only=True)

    class Meta:
        model = Organization
        fields = ['id', 'tracker_id', 'first_touch', 'outreach_level', 'name', 'website', 'locations', 'subsegment', 'notes', 'legacy_fields', 'owner', 'owner_name', 'lead', 'lead_name', 'support', 'support_names',
                  'legacy_lead', 'legacy_support', 'stage', 'stage_name', 'record_type', 'segment', 'market', 'tier', 'instrument', 'project_site', 'next_step', 'follow_up_date',
                  'latitude', 'longitude', 'location_label', 'next_due_date', 'last_interaction', 'is_stale', 'workbook', 'created_by', 'created_at', 'updated_at', 'version']
        read_only_fields = ['id', 'tracker_id', 'legacy_lead', 'legacy_support', 'created_by', 'created_at', 'updated_at']

    def tracker(self, obj, field):
        if not hasattr(obj, 'milestone_level'):
            from .tracker import tracker_annotations
            values = Organization.objects.filter(pk=obj.pk).aggregate(**tracker_annotations())
            obj.first_touch, obj.milestone_level = values['first_touch'], values['milestone_level']
        return getattr(obj, field)

    def get_first_touch(self, obj):
        return self.tracker(obj, 'first_touch')

    def get_workbook(self, obj):
        """The Deal Tracker's calculated columns (Outreach Level, milestone flags, Days Since, Stale, Overdue)."""
        if not hasattr(obj, '_workbook'):
            from zoneinfo import ZoneInfo
            from django.conf import settings
            from .feature_services import business_today
            from .tracker import workbook_values
            last = self.get_last_interaction(obj)
            obj._workbook = workbook_values((obj.legacy_fields or {}).get('Status', ''), obj.stage_id, self.tracker(obj, 'milestone_level'),
                                            last.astimezone(ZoneInfo(settings.BUSINESS_TIME_ZONE)).date() if last else None, obj.follow_up_date, business_today())
        return obj._workbook

    def get_outreach_level(self, obj):
        return self.get_workbook(obj)['outreach_level']

    def validate(self, data):
        lat, lon = data.get('latitude', getattr(self.instance, 'latitude', None)), data.get('longitude', getattr(self.instance, 'longitude', None))
        if (lat is None) != (lon is None) or (lat is not None and not (-90 <= lat <= 90 and -180 <= lon <= 180)):
            raise serializers.ValidationError({'latitude': 'Provide both coordinates: latitude -90 to 90, longitude -180 to 180.'})
        return data

    def get_lead_name(self, obj):
        return (obj.lead.get_full_name() or obj.lead.username) if obj.lead_id else (obj.legacy_lead or 'Unassigned')

    def get_support_names(self, obj):
        return [u.get_full_name() or u.username for u in obj.support.all()]

    def get_last_interaction(self, obj):
        if hasattr(obj, 'last_interaction'):
            return obj.last_interaction
        from django.db.models import Max
        from django.utils import timezone
        return obj.activities.filter(activity_type__in=Activity.INTERACTIONS, occurred_at__lte=timezone.now()).aggregate(value=Max('occurred_at'))['value']

    def get_is_stale(self, obj):
        from .opportunities import needs_attention
        if not hasattr(obj, 'last_interaction'):
            obj.last_interaction = self.get_last_interaction(obj)
        if not hasattr(obj, 'next_due'):
            from django.db.models import Min
            obj.next_due = obj.next_actions.filter(status='open').aggregate(value=Min('due_date'))['value']
        return needs_attention(obj)

    def validate_locations(self, value):
        if not isinstance(value, list) or len(value) > 20 or any(not isinstance(v, str) or not v.strip() or '\x00' in v or len(v) > 300 for v in value):
            raise serializers.ValidationError('Use up to 20 locations, each 1–300 characters.')
        return list(dict.fromkeys(v.strip() for v in value))

    def validate_legacy_fields(self, value):
        if not isinstance(value, dict) or len(value) > 250 or any(not isinstance(k, str) or '\x00' in k or len(k) > 200 or not isinstance(v, str) or '\x00' in v or len(v) > 10000 for k, v in value.items()):
            raise serializers.ValidationError('Use a dictionary of text fields (up to 250).')
        return value

    def validate_stage(self, value):
        if not value.is_active:
            raise serializers.ValidationError('Choose a current stage.')
        return value

    def get_next_due_date(self, obj):
        from django.db.models import Min
        value = getattr(obj, 'next_due', None) if hasattr(obj, 'next_due') else obj.next_actions.filter(status='open').aggregate(value=Min('due_date'))['value']
        return str(value) if value else None

    def get_owner_name(self, obj):
        return obj.owner.get_full_name() or obj.owner.username

    def to_internal_value(self, data):
        # People type a bare domain ("intelliflex.io"); store it as a full https address.
        website = data.get('website') if hasattr(data, 'get') else None
        if isinstance(website, str) and website.strip() and '://' not in website:
            data = data.copy()
            data['website'] = 'https://' + website.strip().lstrip('/')
        return super().to_internal_value(data)

    def validate_website(self, value):
        if value and not value.lower().startswith(('https://', 'http://')):
            raise serializers.ValidationError('Use an http or https URL.')
        return value


class OrganizationUpdateSerializer(OrganizationSerializer):
    version = serializers.IntegerField(min_value=1, required=True)


class ActivityFollowUpSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=240)
    assigned_to = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True))
    due_date = serializers.DateField()

    def to_internal_value(self, data):
        if isinstance(data, Mapping) and set(data) - set(self.fields):
            raise serializers.ValidationError('Only title, assigned_to and due_date may be supplied.')
        return super().to_internal_value(data)


class StrictPlainSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if isinstance(data, Mapping) and set(data) - set(self.fields):
            raise serializers.ValidationError('Only ' + ', '.join(self.fields) + ' may be supplied.')
        return super().to_internal_value(data)


class NewContactSerializer(StrictPlainSerializer):
    name = serializers.CharField(max_length=200)
    job_title = serializers.CharField(max_length=200, required=False, allow_blank=True, default='')
    email = serializers.EmailField(max_length=254, required=False, allow_blank=True, default='')


class NewDiscussionSerializer(StrictPlainSerializer):
    title = serializers.CharField(max_length=240)
    portfolio = serializers.ChoiceField(choices=Opportunity.Portfolio.values, default=Opportunity.Portfolio.UNCLASSIFIED)


class ActivitySerializer(StrictSerializer):
    # One logging action: the activity may also add contacts and move the organization's stage.
    # new_opportunity / opportunity_stage are kept for older clients; the interface no longer sends them.
    organization_stage = serializers.PrimaryKeyRelatedField(queryset=RelationshipStage.objects.filter(is_active=True), required=False, write_only=True)
    new_contacts = NewContactSerializer(many=True, required=False, max_length=10, write_only=True)
    new_opportunity = NewDiscussionSerializer(required=False, write_only=True)
    opportunity_stage = serializers.PrimaryKeyRelatedField(queryset=RelationshipStage.objects.filter(is_active=True), required=False, write_only=True)
    opportunity = serializers.PrimaryKeyRelatedField(queryset=Opportunity.objects.all(), required=False, allow_null=True)
    opportunity_title = serializers.CharField(source='opportunity.title', read_only=True, default=None)
    portfolio = serializers.CharField(source='opportunity.portfolio', read_only=True, default=None)
    performer_name = serializers.SerializerMethodField()
    related_activity = serializers.PrimaryKeyRelatedField(queryset=Activity.objects.all(), required=False, allow_null=True)
    related_activity_summary = serializers.SerializerMethodField()
    subsequent_activities = serializers.SerializerMethodField()
    email_ids = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=10, write_only=True)
    attached_emails = serializers.SerializerMethodField()
    author_name = serializers.SerializerMethodField()
    contact_name = serializers.CharField(source='contact.name', read_only=True, default=None)
    participants = serializers.PrimaryKeyRelatedField(queryset=Contact.objects.filter(is_active=True), many=True, required=False)
    participant_names = serializers.SerializerMethodField()
    internal_attendees = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True), many=True, required=False)
    internal_attendee_names = serializers.SerializerMethodField()
    notify_users = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True).exclude(email=''), many=True, required=False, write_only=True)
    notify_emails = serializers.ListField(child=serializers.EmailField(max_length=254), max_length=50, required=False, write_only=True)
    email_summary = serializers.BooleanField(required=False, write_only=True)
    attachment_ids = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=5, write_only=True)
    attachments = serializers.SerializerMethodField()
    deliveries = serializers.SerializerMethodField()
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    organization_tracker_id = serializers.CharField(source='organization.tracker_id', read_only=True)
    organization = serializers.UUIDField(source='organization_id', read_only=True)
    follow_ups = ActivityFollowUpSerializer(many=True, required=False, allow_empty=False, max_length=20, write_only=True)
    follow_up_items = serializers.SerializerMethodField()

    class Meta:
        model = Activity
        fields = ['new_contacts', 'new_opportunity', 'opportunity_stage', 'organization_stage', 'id', 'organization', 'organization_name', 'organization_tracker_id', 'related_activity', 'related_activity_summary', 'subsequent_activities', 'opportunity', 'opportunity_title', 'portfolio', 'performer_name', 'date_only', 'legacy_actor', 'milestone', 'email_ids', 'attached_emails', 'author_name', 'contact', 'contact_name', 'participants', 'participant_names', 'internal_attendees', 'internal_attendee_names', 'next_steps', 'follow_ups', 'follow_up_items', 'direction', 'legacy_fields', 'notify_users', 'notify_emails', 'email_summary', 'attachment_ids', 'attachments', 'deliveries', 'activity_type', 'occurred_at', 'notes', 'author', 'created_at', 'updated_at', 'request_id']
        read_only_fields = ['id', 'author', 'created_at', 'updated_at', 'date_only', 'legacy_actor']
        extra_kwargs = {'request_id': {'validators': []}}

    def validate(self, data):
        # Omitting recipients defaults to internal attendees only when the
        # caller explicitly enables a summary. An explicit empty list is kept.
        if data.get('email_summary') is False:
            data['notify_users'], data['notify_emails'] = [], []
        elif data.get('email_summary') is True and 'notify_users' not in data:
            data['notify_users'] = [u for u in data.get('internal_attendees', []) if u.email]
        from .reporting import delivery_recipients
        delivery_recipients(data.get('notify_users', []), data.get('notify_emails', []))
        contact = data.get('contact')
        view = self.context.get('view')
        related = data.get('related_activity')
        opportunity = data.get('opportunity')
        if opportunity and (not view or str(opportunity.organization_id) != str(view.kwargs['pk'])):
            raise serializers.ValidationError({'opportunity': 'Choose a tracked record at this organization.'})
        if related and (not view or str(related.organization_id) != str(view.kwargs['pk'])):
            raise serializers.ValidationError({'related_activity': 'Choose a related activity at this organization.'})
        if contact and (not contact.is_active or not view or str(contact.organization_id) != str(view.kwargs['pk'])):
            raise serializers.ValidationError({'contact': 'Choose an active contact at this organization.'})
        if any(not view or str(c.organization_id) != str(view.kwargs['pk']) for c in data.get('participants', [])):
            raise serializers.ValidationError({'participants': 'Every participant must belong to this organization.'})
        if data.get('new_opportunity') and opportunity:
            raise serializers.ValidationError({'new_opportunity': 'Choose an existing opportunity or start a new one, not both.'})
        if data.get('opportunity_stage') and not (opportunity or data.get('new_opportunity')):
            raise serializers.ValidationError({'opportunity_stage': 'Choose an opportunity to update its stage.'})
        emails = [c['email'].lower() for c in data.get('new_contacts', []) if c['email']]
        if len(emails) != len(set(emails)):
            raise serializers.ValidationError({'new_contacts': 'Each new contact needs a different email.'})
        same_email = Q()
        for email in emails:
            same_email |= Q(email__iexact=email)
        replay = Activity.objects.filter(request_id=data.get('request_id')).exists()
        if emails and view and not replay and Contact.objects.filter(same_email, organization_id=view.kwargs['pk']).exists():
            raise serializers.ValidationError({'new_contacts': 'A contact with this email already exists here. Select them instead.'})
        from django.utils import timezone
        if data.get('occurred_at') and data['occurred_at'] > timezone.now():
            raise serializers.ValidationError({'occurred_at': 'A completed report cannot be dated in the future.'})
        return data

    validate_legacy_fields = OrganizationSerializer.validate_legacy_fields

    def get_related_activity_summary(self, obj):
        a = obj.related_activity
        if a and a.deleted_at:
            return None
        return {'id': str(a.pk), 'activity_type': a.activity_type, 'occurred_at': a.occurred_at, 'notes': a.notes[:120]} if a else None

    def get_subsequent_activities(self, obj):
        if prefetched(obj, 'follow_on_activities'):
            return [{'id': a.pk, 'activity_type': a.activity_type, 'occurred_at': a.occurred_at} for a in obj.follow_on_activities.all()[:20]]
        return list(obj.follow_on_activities.values('id', 'activity_type', 'occurred_at')[:20])

    def get_attached_emails(self, obj):
        # uploaded_by: Email Staging is personal, so only the uploader (or an administrator) can open the staged copy.
        return [{'id': str(item.pk), 'subject': item.subject, 'sender': item.sender, 'occurred_at': item.occurred_at, 'uploaded_by': item.uploaded_by_id}
                for item in obj.source_emails.all()]

    def get_participant_names(self, obj):
        if prefetched(obj, 'participants'):
            return [c.name for c in obj.participants.all()]
        return list(obj.participants.values_list('name', flat=True))

    def get_follow_up_items(self, obj):
        from .feature_serializers import NextActionSerializer
        items = obj.follow_up_items.all() if prefetched(obj, 'follow_up_items') else obj.follow_up_items.select_related('organization', 'assigned_to', 'contact')
        return NextActionSerializer(items, many=True).data

    def get_internal_attendee_names(self, obj):
        return [u.get_full_name() or u.username for u in obj.internal_attendees.all()]

    def get_attachments(self, obj):
        return [{'id': str(a.pk), 'filename': a.filename, 'size': a.size} for a in (obj.attachments.all() if prefetched(obj, 'attachments') else obj.attachments.defer('content'))]

    def get_deliveries(self, obj):
        request = self.context.get('request')
        return [{'id': str(d.pk), 'recipient_name': (d.recipient.get_full_name() or d.recipient.username) if d.recipient else d.email,
                 'status': d.status, 'attempts': d.attempts, 'transport': d.transport,
                 'can_retry': bool(request and request.user.pk == obj.author_id and d.status == 'failed')}
                for d in (obj.deliveries.all() if prefetched(obj, 'deliveries') else obj.deliveries.select_related('recipient'))]

    def get_author_name(self, obj):
        return obj.author.get_full_name() or obj.author.username

    def get_performer_name(self, obj):
        if obj.performed_by_id:
            return obj.performed_by.get_full_name() or obj.performed_by.username
        return obj.legacy_actor or self.get_author_name(obj)


