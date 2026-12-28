import uuid
from django.conf import settings
from django.db import models


class ActiveManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(deleted_at__isnull=True)


class SoftDelete(models.Model):
    # Deleting hides a record everywhere; an administrator can restore its whole deletion batch.
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    deletion_batch = models.ForeignKey('DeletionBatch', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    objects = ActiveManager()
    all_objects = models.Manager()

    class Meta:
        abstract = True


class DeletionBatch(models.Model):
    class Kind(models.TextChoices):
        ORGANIZATION = 'organization', 'Organization'
        OPPORTUNITY = 'opportunity', 'Opportunity'
        CONTACT = 'contact', 'Contact'
        ACTIVITY = 'activity', 'Activity'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    record_id = models.UUIDField()
    label = models.CharField(max_length=300)
    organization_name = models.CharField(max_length=200)
    counts = models.JSONField(default=dict)
    deleted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    deleted_at = models.DateTimeField(auto_now_add=True)
    restored_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    restored_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-deleted_at', 'id']


class Organization(SoftDelete):
    class Subsegment(models.TextChoices):
        DATA_CENTER = 'Data Center', 'Data Center'
        HYPERSCALER = 'Hyperscaler', 'Hyperscaler'
        MANUFACTURING = 'Advanced Manufacturing', 'Advanced Manufacturing'
        MINING = 'Mining', 'Mining'
        THERMAL = 'Thermal Retrofit', 'Thermal Retrofit'
        UTILITIES = 'Utilities & IPP', 'Utilities & IPP'
        OIL_GAS = 'Oil & Gas', 'Oil & Gas'
        DEVELOPERS = 'Project Developers', 'Project Developers'
        GOVERNMENT = 'Government & National Labs', 'Government & National Labs'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    # The Commercial Workbook's Deal Tracker ID (ORG-001 …); contacts and activities refer to it as Account ID.
    tracker_id = models.CharField(max_length=40, blank=True)
    website = models.URLField(max_length=500, blank=True)
    locations = models.JSONField(default=list, blank=True)
    subsegment = models.CharField(max_length=60, choices=Subsegment.choices, blank=True)
    notes = models.TextField(max_length=10000, blank=True)
    legacy_fields = models.JSONField(default=dict, blank=True)
    stage = models.ForeignKey('RelationshipStage', on_delete=models.PROTECT, default='unclassified', related_name='organizations')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='owned_organizations')
    # Deal Tracker fields. The organization is the tracked record; correspondence is logged against it.
    lead = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='led_organizations')
    support = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='supported_organizations')
    legacy_lead = models.CharField(max_length=200, blank=True)
    legacy_support = models.CharField(max_length=500, blank=True)
    record_type = models.CharField(max_length=100, blank=True)
    segment = models.CharField(max_length=200, blank=True)
    market = models.CharField(max_length=200, blank=True)
    tier = models.CharField(max_length=60, blank=True)
    instrument = models.CharField(max_length=100, blank=True)
    project_site = models.TextField(max_length=4000, blank=True)
    next_step = models.TextField(max_length=5000, blank=True)
    follow_up_date = models.DateField(null=True, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    location_label = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['name', 'id']
        indexes = [models.Index(fields=['lead', 'stage']), models.Index(fields=['record_type'])]
        constraints = [
            models.CheckConstraint(condition=~models.Q(name=''), name='organization_name_not_empty'),
            models.UniqueConstraint(fields=['tracker_id'], condition=~models.Q(tracker_id=''), name='organization_tracker_id'),
            models.CheckConstraint(condition=(models.Q(latitude__isnull=True, longitude__isnull=True) | models.Q(latitude__isnull=False, longitude__isnull=False, latitude__gte=-90, latitude__lte=90, longitude__gte=-180, longitude__lte=180)), name='organization_valid_coordinates'),
        ]

    def save(self, *args, **kwargs):
        if not self.tracker_id:
            from .tracker import next_tracker_id
            self.tracker_id = next_tracker_id()
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = [*kwargs['update_fields'], 'tracker_id']
        super().save(*args, **kwargs)


class Activity(SoftDelete):
    class Type(models.TextChoices):
        EMAIL = 'email', 'Email'
        CALL = 'call', 'Call'
        MEETING = 'meeting', 'Meeting'
        TEXT = 'text', 'Text Message'
        LINKEDIN = 'linkedin', 'LinkedIn Message'
        SITE_VISIT = 'site_visit', 'Site Visit'
        CONFERENCE = 'conference', 'Conference'
        INTRO = 'intro', 'Intro'
        PRIOR_RECORD = 'prior_record', 'Prior Record'
        NOTE = 'note', 'Note'

    # Correspondence with the counterparty (every Commercial Workbook channel); internal notes do not count as an interaction.
    INTERACTIONS = ['call', 'email', 'meeting', 'text', 'linkedin', 'site_visit', 'conference', 'intro', 'prior_record']

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name='activities')
    opportunity = models.ForeignKey('Opportunity', null=True, blank=True, on_delete=models.PROTECT, related_name='activities')
    performed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='performed_activities')
    legacy_actor = models.CharField(max_length=200, blank=True)
    date_only = models.BooleanField(default=False)
    milestone = models.CharField(max_length=100, blank=True)
    related_activity = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='follow_on_activities')
    contact = models.ForeignKey('Contact', null=True, blank=True, on_delete=models.PROTECT, related_name='activities')
    participants = models.ManyToManyField('Contact', blank=True, related_name='participated_activities')
    internal_attendees = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='attended_activities')
    next_steps = models.TextField(max_length=10000, blank=True)
    follow_up_plan = models.JSONField(default=list, blank=True)
    direction = models.CharField(max_length=12, choices=[('outbound', 'Outbound'), ('inbound', 'Inbound'), ('mutual', 'Mutual')], default='outbound')
    legacy_fields = models.JSONField(default=dict, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    activity_type = models.CharField(max_length=12, choices=Type.choices)
    occurred_at = models.DateTimeField()
    notes = models.TextField(max_length=10000)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    request_id = models.UUIDField(unique=True)

    class Meta:
        ordering = ['-occurred_at', '-created_at']
        constraints = [models.CheckConstraint(condition=models.Q(activity_type__in=['email', 'call', 'meeting', 'text', 'linkedin', 'site_visit', 'conference', 'intro', 'prior_record', 'note']), name='valid_activity_type_v3')]


class AuditEvent(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT)
    action = models.CharField(max_length=50)
    changed_fields = models.CharField(max_length=250)
    created_at = models.DateTimeField(auto_now_add=True)

class WorkbookNameLink(models.Model):
    """A person's name as written in the Commercial Workbook (Lead, Support, Activity Log Owner), linked to their CRM account.

    Linking credits existing records that carry the name and makes future imports map it to the account; the workbook
    name stays on each record, so unlinking can reverse exactly what the link did.
    """
    name = models.CharField(max_length=200)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='workbook_names')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    # Set when an administrator unlinks the name: kept so automatic linking never links it again.
    unlinked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(models.functions.Lower('name'), name='workbook_name_link_name')]


class RelationshipStage(models.Model):
    key = models.SlugField(max_length=30, primary_key=True)
    name = models.CharField(max_length=60)
    position = models.PositiveSmallIntegerField(default=0)
    is_closed = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['position', 'key']


class StageHistory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name='stage_history')
    previous_stage = models.ForeignKey(RelationshipStage, null=True, on_delete=models.PROTECT, related_name='+')
    stage = models.ForeignKey(RelationshipStage, on_delete=models.PROTECT, related_name='+')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']


class Contact(SoftDelete):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name='contacts')
    name = models.CharField(max_length=200)
    job_title = models.CharField(max_length=200, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=60, blank=True)
    email_basis = models.CharField(max_length=100, blank=True)
    email_verification = models.CharField(max_length=16, default='unknown', choices=[('unknown', 'Unknown'), ('assumed', 'Assumed'), ('scraped', 'Scraped'), ('verified', 'Verified')])
    email_confidence = models.CharField(max_length=16, default='unknown', choices=[('unknown', 'Unknown'), ('low', 'Low'), ('medium', 'Medium'), ('high', 'High')])
    phone_basis = models.CharField(max_length=100, blank=True)
    phone_verification = models.CharField(max_length=16, default='unknown', choices=[('unknown', 'Unknown'), ('assumed', 'Assumed'), ('scraped', 'Scraped'), ('verified', 'Verified')])
    phone_confidence = models.CharField(max_length=16, default='unknown', choices=[('unknown', 'Unknown'), ('low', 'Low'), ('medium', 'Medium'), ('high', 'High')])
    location = models.CharField(max_length=300, blank=True)
    notes = models.TextField(max_length=10000, blank=True)
    legacy_fields = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['name', 'id']
        constraints = [
            models.CheckConstraint(condition=~models.Q(name=''), name='contact_name_not_empty'),
            models.UniqueConstraint(models.functions.Lower('email'), 'organization', condition=~models.Q(email='') & models.Q(deleted_at__isnull=True), name='contact_email_per_active_organization'),
        ]


class NextAction(SoftDelete):
    class Status(models.TextChoices):
        OPEN = 'open', 'Open'
        COMPLETED = 'completed', 'Completed'
        CANCELLED = 'cancelled', 'Cancelled'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name='next_actions')
    activity = models.ForeignKey(Activity, null=True, blank=True, on_delete=models.PROTECT, related_name='follow_up_items')
    contact = models.ForeignKey(Contact, null=True, blank=True, on_delete=models.PROTECT, related_name='next_actions')
    title = models.CharField(max_length=240)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='next_actions')
    due_date = models.DateField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.OPEN)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)
    request_id = models.UUIDField(unique=True)

    class Meta:
        ordering = ['due_date', 'id']
        indexes = [models.Index(fields=['status', 'due_date']), models.Index(fields=['assigned_to', 'status', 'due_date'])]
        constraints = [
            models.CheckConstraint(condition=models.Q(status__in=['open', 'completed', 'cancelled']), name='valid_action_status'),
            models.CheckConstraint(condition=~models.Q(title=''), name='action_title_not_empty'),
            models.CheckConstraint(condition=(models.Q(status='completed', completed_at__isnull=False) | (~models.Q(status='completed') & models.Q(completed_at__isnull=True))), name='action_completion_consistent'),
        ]


class SavedView(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    name = models.CharField(max_length=60)
    filters = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name', 'id']
        constraints = [models.UniqueConstraint(fields=['user', 'name'], name='saved_view_user_name')]


class ImportBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    source = models.CharField(max_length=100)
    entity = models.CharField(max_length=20, default='organizations')
    filename = models.CharField(max_length=200)
    fingerprint = models.CharField(max_length=64)
    headers = models.JSONField(default=list)
    rows = models.JSONField(default=list)
    mapping = models.JSONField(default=dict)
    plan = models.JSONField(default=list)
    status = models.CharField(max_length=12, default='uploaded')
    created_at = models.DateTimeField(auto_now_add=True)
    committed_at = models.DateTimeField(null=True)
    result_count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['source', 'fingerprint', 'entity'], name='import_source_fingerprint_entity')]


class ImportedRecord(models.Model):
    entity = models.CharField(max_length=20)
    record_id = models.UUIDField()
    source = models.CharField(max_length=100)
    external_id = models.CharField(max_length=200)
    batch = models.ForeignKey(ImportBatch, on_delete=models.PROTECT)
    row_number = models.PositiveIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['entity', 'source', 'external_id'], name='imported_record_source_id')]


class ExternalReference(models.Model):
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name='external_references')
    source = models.CharField(max_length=100)
    external_id = models.CharField(max_length=200)
    batch = models.ForeignKey(ImportBatch, on_delete=models.PROTECT)
    row_number = models.PositiveIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['source', 'external_id'], name='external_source_id')]


class EmailIntake(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        ACCEPTED = 'accepted', 'Accepted'
        DISMISSED = 'dismissed', 'Dismissed'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # This milestone accepts authenticated file uploads, never unauthenticated email webhooks.
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    fingerprint = models.CharField(max_length=64, unique=True)
    message_id = models.CharField(max_length=500, blank=True)
    sender = models.CharField(max_length=320, blank=True)
    # To and Cc of the original email, [{"name", "email"}]: who cold outreach went to, offered as new contacts.
    recipients = models.JSONField(default=list, blank=True)
    subject = models.CharField(max_length=500)
    body = models.TextField(max_length=10000)
    occurred_at = models.DateTimeField()
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    # Set when a colleague had already forwarded or uploaded the same email: this one is a copy to ignore.
    copy_of = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='copies')
    activity = models.ForeignKey(Activity, null=True, on_delete=models.PROTECT, related_name='source_emails')
    next_action = models.OneToOneField(NextAction, null=True, on_delete=models.PROTECT)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name='+')
    reviewed_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    version = models.PositiveIntegerField(default=1)


class ReportAttachment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    activity = models.ForeignKey(Activity, null=True, on_delete=models.PROTECT, related_name='attachments')
    # Kept from a staged email; moves onto the activity when the email is accepted.
    email = models.ForeignKey('EmailIntake', null=True, blank=True, on_delete=models.CASCADE, related_name='files')
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    filename = models.CharField(max_length=200)
    content_type = models.CharField(max_length=100)
    size = models.PositiveIntegerField()
    content = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)


class ReportDelivery(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    activity = models.ForeignKey(Activity, on_delete=models.PROTECT, related_name='deliveries')
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    email = models.EmailField()
    transport = models.CharField(max_length=10, default='smtp', choices=[('smtp', 'SMTP'), ('gmail', 'Gmail')])
    sender_email = models.EmailField(blank=True)
    provider_message_id = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=16, default='pending')
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=240, blank=True)
    sent_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['activity', 'recipient'], name='report_recipient_once')]


class Opportunity(SoftDelete):
    class Portfolio(models.TextChoices):
        KEY_ACCOUNTS = 'key_accounts', 'Key Accounts'
        CHANNEL_PARTNERSHIPS = 'channel_partnerships', 'Channel Partnerships'
        UNCLASSIFIED = 'unclassified', 'Unclassified'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    organization = models.ForeignKey(Organization, on_delete=models.PROTECT, related_name='opportunities')
    title = models.CharField(max_length=240)
    portfolio = models.CharField(max_length=24, choices=Portfolio.choices, default=Portfolio.UNCLASSIFIED)
    stage = models.ForeignKey(RelationshipStage, on_delete=models.PROTECT, default='unclassified', related_name='opportunities')
    lead = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='led_opportunities')
    support = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='supported_opportunities')
    legacy_lead = models.CharField(max_length=200, blank=True)
    legacy_support = models.CharField(max_length=500, blank=True)
    record_type = models.CharField(max_length=100, blank=True)
    segment = models.CharField(max_length=200, blank=True)
    market = models.CharField(max_length=200, blank=True)
    tier = models.CharField(max_length=60, blank=True)
    instrument = models.CharField(max_length=100, blank=True)
    project_site = models.TextField(max_length=4000, blank=True)
    next_step = models.TextField(max_length=5000, blank=True)
    follow_up_date = models.DateField(null=True, blank=True)
    notes = models.TextField(max_length=10000, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=10, decimal_places=6, null=True, blank=True)
    location_label = models.CharField(max_length=300, blank=True)
    source = models.CharField(max_length=100, blank=True)
    external_id = models.CharField(max_length=200, blank=True)
    legacy_fields = models.JSONField(default=dict, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)
    request_id = models.UUIDField(default=uuid.uuid4, unique=True)

    class Meta:
        ordering = ['organization__name', 'title', 'id']
        indexes = [models.Index(fields=['portfolio', 'stage']), models.Index(fields=['lead', 'portfolio'])]
        constraints = [
            models.UniqueConstraint(fields=['source', 'external_id'], condition=~models.Q(external_id=''), name='opportunity_source_identity'),
            models.CheckConstraint(condition=~models.Q(title=''), name='opportunity_title_required'),
            models.CheckConstraint(condition=models.Q(portfolio__in=['key_accounts', 'channel_partnerships', 'unclassified']), name='opportunity_valid_portfolio'),
            models.CheckConstraint(condition=(models.Q(latitude__isnull=True, longitude__isnull=True) | models.Q(latitude__isnull=False, longitude__isnull=False, latitude__gte=-90, latitude__lte=90, longitude__gte=-180, longitude__lte=180)), name='opportunity_valid_coordinates'),
        ]


class OpportunityEvent(models.Model):
    opportunity = models.ForeignKey(Opportunity, on_delete=models.PROTECT, related_name='events')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    changes = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']
