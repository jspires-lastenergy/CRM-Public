from django.utils import timezone
from rest_framework import serializers
from identity.models import User
from .models import Contact, NextAction, SavedView, StageHistory, RelationshipStage, EmailIntake
from .serializers import StrictSerializer, OrganizationSerializer


class ContactSerializer(StrictSerializer):
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    organization_tracker_id = serializers.CharField(source='organization.tracker_id', read_only=True)
    # The workbook's Contacts "Owner" is the account's Lead.
    owner_name = serializers.SerializerMethodField()
    last_touched = serializers.SerializerMethodField()
    version = serializers.IntegerField(read_only=True)

    class Meta:
        model = Contact
        fields = ['id', 'organization', 'organization_name', 'organization_tracker_id', 'owner_name', 'last_touched', 'name', 'job_title', 'email', 'phone', 'email_basis', 'email_verification', 'email_confidence', 'phone_basis', 'phone_verification', 'phone_confidence', 'location', 'notes', 'legacy_fields', 'is_active', 'version', 'created_by', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_by', 'created_at', 'updated_at']

    def get_owner_name(self, obj):
        lead = obj.organization.lead
        return (lead.get_full_name() or lead.username) if lead else obj.organization.legacy_lead

    def get_last_touched(self, obj):
        if hasattr(obj, 'touched_primary'):
            values = [v for v in (obj.touched_primary, obj.touched_participant) if v]
        else:
            from django.db.models import Max, Q
            live = Q(deleted_at__isnull=True)
            values = [v for v in (obj.activities.filter(live).aggregate(v=Max('occurred_at'))['v'], obj.participated_activities.filter(live).aggregate(v=Max('occurred_at'))['v']) if v]
        return max(values) if values else None

    def validate_email(self, value):
        return value.strip().lower()

    validate_legacy_fields = OrganizationSerializer.validate_legacy_fields

    def validate(self, data):
        organization = data.get('organization', getattr(self.instance, 'organization', None))
        if self.instance and organization != self.instance.organization:
            raise serializers.ValidationError({'organization': 'A contact cannot be moved to a different organization.'})
        email = data.get('email', getattr(self.instance, 'email', ''))
        for field in ['email', 'phone']:
            value = data.get(field, getattr(self.instance, field, ''))
            if self.instance and value != getattr(self.instance, field):
                data.setdefault(field + '_verification', 'unknown')
                data.setdefault(field + '_confidence', 'unknown')
                data.setdefault(field + '_basis', '')
            if not value and data.get(field + '_verification', getattr(self.instance, field + '_verification', 'unknown')) == 'verified':
                raise serializers.ValidationError({field + '_verification': 'Enter a value before marking it verified.'})
        if email and Contact.objects.filter(organization=organization, email__iexact=email).exclude(pk=getattr(self.instance, 'pk', None)).exists():
            raise serializers.ValidationError({'email': 'This email already belongs to a contact at this organization.'})
        return data


class ContactUpdateSerializer(ContactSerializer):
    version = serializers.IntegerField(min_value=1, required=True)


class NextActionSerializer(StrictSerializer):
    activity = serializers.UUIDField(source='activity_id', read_only=True, default=None)
    opportunity = serializers.UUIDField(source='activity.opportunity_id', read_only=True, default=None)
    opportunity_title = serializers.CharField(source='activity.opportunity.title', read_only=True, default=None)
    assigned_to = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True))
    assigned_to_name = serializers.SerializerMethodField()
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    contact_name = serializers.CharField(source='contact.name', read_only=True, default=None)
    version = serializers.IntegerField(read_only=True)
    is_overdue = serializers.SerializerMethodField()

    class Meta:
        model = NextAction
        fields = ['id', 'organization', 'organization_name', 'contact', 'contact_name', 'activity', 'opportunity', 'opportunity_title', 'title', 'assigned_to', 'assigned_to_name', 'due_date', 'status', 'completed_at', 'is_overdue', 'version', 'request_id', 'created_at', 'updated_at']
        read_only_fields = ['id', 'completed_at', 'created_at', 'updated_at']
        extra_kwargs = {'request_id': {'validators': []}}

    def get_assigned_to_name(self, obj):
        return obj.assigned_to.get_full_name() or obj.assigned_to.username

    def get_is_overdue(self, obj):
        from .feature_services import business_today
        return obj.status == 'open' and obj.due_date < business_today()

    def validate(self, data):
        organization = data.get('organization', getattr(self.instance, 'organization', None))
        if self.instance and organization != self.instance.organization:
            raise serializers.ValidationError({'organization': 'An action cannot be moved to a different organization.'})
        contact = data.get('contact', getattr(self.instance, 'contact', None))
        if contact and (contact.organization_id != organization.pk or (not contact.is_active and (not self.instance or contact != self.instance.contact))):
            raise serializers.ValidationError({'contact': 'Choose an active contact at this organization.'})
        if self.instance and 'request_id' in data and data['request_id'] != self.instance.request_id:
            raise serializers.ValidationError({'request_id': 'The request ID cannot be changed.'})
        return data


class NextActionUpdateSerializer(NextActionSerializer):
    version = serializers.IntegerField(min_value=1, required=True)


class StageSerializer(serializers.ModelSerializer):
    class Meta:
        model = RelationshipStage
        fields = ['key', 'name', 'position', 'is_closed']


class StageHistorySerializer(serializers.ModelSerializer):
    stage_name = serializers.CharField(source='stage.name', read_only=True)
    previous_stage_name = serializers.CharField(source='previous_stage.name', read_only=True, default=None)
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = StageHistory
        fields = ['id', 'stage', 'stage_name', 'previous_stage_name', 'actor_name', 'created_at']

    def get_actor_name(self, obj):
        return obj.actor.get_full_name() or obj.actor.username


class SavedViewSerializer(StrictSerializer):
    class Meta:
        model = SavedView
        fields = ['id', 'name', 'filters']
        read_only_fields = ['id']
        validators = []

    def validate_filters(self, value):
        from .feature_services import validate_filters
        return validate_filters(value)


class EmailIntakeSerializer(serializers.ModelSerializer):
    organization = serializers.UUIDField(source='activity.organization_id', read_only=True, default=None)
    # Who forwarded or uploaded the email; they become the activity's Owner.
    owner_name = serializers.SerializerMethodField()

    # A copy of an email a colleague brought in first: who has the original, and whether it is already logged.
    copy_of_name = serializers.SerializerMethodField()
    copy_of_status = serializers.CharField(source='copy_of.status', read_only=True, default=None)

    def get_owner_name(self, obj):
        return obj.uploaded_by.get_full_name() or obj.uploaded_by.username

    reviewed_by_name = serializers.SerializerMethodField()
    # Pictures and documents kept from the email; they move onto the activity when it is accepted.
    files = serializers.SerializerMethodField()

    def get_files(self, obj):
        prefetched = 'files' in getattr(obj, '_prefetched_objects_cache', {})
        files = obj.files.all() if prefetched else obj.files.defer('content').order_by('created_at', 'id')
        return [{'id': str(f.pk), 'filename': f.filename, 'content_type': f.content_type, 'size': f.size} for f in files]

    def get_reviewed_by_name(self, obj):
        return (obj.reviewed_by.get_full_name() or obj.reviewed_by.username) if obj.reviewed_by_id else None

    def get_copy_of_name(self, obj):
        return (obj.copy_of.uploaded_by.get_full_name() or obj.copy_of.uploaded_by.username) if obj.copy_of_id else None

    class Meta:
        model = EmailIntake
        fields = ['id', 'sender', 'subject', 'body', 'occurred_at', 'status', 'activity', 'next_action', 'organization', 'owner_name', 'copy_of_name', 'copy_of_status', 'reviewed_by', 'reviewed_by_name', 'reviewed_at', 'created_at', 'version', 'files']
        read_only_fields = fields
