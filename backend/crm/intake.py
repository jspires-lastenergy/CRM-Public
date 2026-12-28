from .feature_services import require_object
import hashlib
import re
import uuid
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from html.parser import HTMLParser
from django.conf import settings
from django.db import transaction, IntegrityError
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, serializers
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.views import APIView
from identity.permissions import capabilities
from .models import Organization, Contact, Activity, NextAction, EmailIntake
from .feature_serializers import EmailIntakeSerializer, NextActionSerializer
from .serializers import ActivitySerializer
from .services import audit
import logging

log = logging.getLogger(__name__)


def files_prefetch():
    from django.db.models import Prefetch
    from .models import ReportAttachment
    return Prefetch('files', queryset=ReportAttachment.objects.defer('content').order_by('created_at', 'id'))


def is_admin(user):
    return 'user.manage' in capabilities(user)


class IntakePermission(BasePermission):
    def has_permission(self, request, view):
        return 'activity.write' in capabilities(request.user)


def email_direction(sender):
    """Emails from a company address were sent by us; anything else is the counterparty writing in."""
    domain = sender.rpartition('@')[2].lower()
    return 'outbound' if domain and domain in settings.GOOGLE_ALLOWED_DOMAINS else 'inbound'


def keep_files(item, files):
    from .models import ReportAttachment
    ReportAttachment.objects.bulk_create([ReportAttachment(email=item, uploaded_by=item.uploaded_by, filename=f['filename'], content_type=f['content_type'],
                                                           size=len(f['data']), content=f['data']) for f in files])


def stage_email(user, identity, values):
    """Put one email in the user's Email Staging. Returns (item, 'staged' | 'copy' | 'duplicate').

    The first person to bring an email in gets the original. A colleague who brings in the same email later gets
    their own copy, marked as such, so they know to dismiss it; the same person bringing it in again changes nothing."""
    digest = lambda text: hashlib.sha256(text.encode('utf-8')).hexdigest()
    values = dict(values)
    files = values.pop('files', [])
    original = EmailIntake.objects.filter(fingerprint=digest(identity)).first()
    if original is None:
        try:
            with transaction.atomic():
                item = EmailIntake.objects.create(uploaded_by=user, fingerprint=digest(identity), **values)
                keep_files(item, files)
                return item, 'staged'
        except IntegrityError:
            original = EmailIntake.objects.get(fingerprint=digest(identity))
    if original.uploaded_by_id == user.pk:
        return original, 'duplicate'
    fingerprint = digest(f'{identity}\ncopy for {user.pk}')
    try:
        with transaction.atomic():
            item, created = EmailIntake.objects.get_or_create(fingerprint=fingerprint, defaults={'uploaded_by': user, 'copy_of': original, **values})
            if created:
                keep_files(item, files)
    except IntegrityError:
        item, created = EmailIntake.objects.get(fingerprint=fingerprint), False
    return item, 'copy' if created else 'duplicate'


def any_email(addresses, field):
    from django.db.models import Q
    match = Q(pk__in=[])
    for address in addresses:
        match |= Q(**{field + '__iexact': address})
    return match


def email_people(item):
    """Outside people on an email: the sender of an incoming email, then everyone it was sent or copied to.
    Colleagues (company domains or any CRM user), the uploader and the CRM's own addresses are left out."""
    from .mailbox import mailbox_address
    ours = {mailbox_address(a) for a in (settings.INTAKE_IMAP_USER, settings.DEFAULT_FROM_EMAIL, item.uploaded_by.email) if a}
    people = ([{'name': '', 'email': item.sender.lower()}] if item.sender and email_direction(item.sender) == 'inbound' else []) + list(item.recipients or [])
    found, seen = [], set()
    for person in people:
        address = person.get('email', '')
        if address and address not in seen and address.rpartition('@')[2] not in settings.GOOGLE_ALLOWED_DOMAINS and mailbox_address(address) not in ours:
            seen.add(address)
            found.append({'name': person.get('name', ''), 'email': address})
    from identity.models import User
    staff = {e.lower() for e in User.objects.filter(any_email([p['email'] for p in found], 'email')).values_list('email', flat=True)} if found else set()
    return [p for p in found if p['email'] not in staff][:20]


def visible_intake(user):
    """Email Staging is personal: contributors see only emails they forwarded or uploaded; administrators can see everyone's."""
    items = EmailIntake.objects.all()
    return items if 'user.manage' in capabilities(user) else items.filter(uploaded_by=user)


class TextOnlyHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style'}:
            self.hidden += 1
        if tag in {'br', 'p', 'div', 'tr', 'li'}:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in {'script', 'style'}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


MAX_EMAIL_BYTES = 10 * 1024 * 1024
MAX_BODY = 10000
INVISIBLE = re.compile('[\u00ad\u034f\u200b-\u200d\u2060\ufeff]')
SHORTENED = '\n\n[Shortened: the original email was longer than 10,000 characters.]'
EMAIL_TYPES = ('.eml', '.msg')


def html_text(html):
    parser = TextOnlyHTML()
    parser.feed(html)
    return ''.join(parser.parts)


ADDRESS = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
MAX_RECIPIENTS = 50


def address_list(headers):
    """Name and address of everyone in To/Cc header values, in order, each address once."""
    found, seen = [], set()
    pairs = getaddresses([str(h) for h in headers]) + [('', a) for h in headers for a in ADDRESS.findall(str(h))]
    for name, address in pairs:
        address = address.strip().lower()
        if ADDRESS.fullmatch(address) and len(address) <= 254 and address not in seen:
            seen.add(address)
            found.append({'name': ' '.join(name.replace(chr(0), '').split())[:200], 'email': address})
    return found[:MAX_RECIPIENTS]


def finish_message(values):
    """Shared checks for every email format."""
    values['recipients'] = address_list(values.pop('to_headers', None) or []) if 'to_headers' in values else values.get('recipients', [])
    body = values.pop('html', None)
    if not values['body'] and body:
        values['body'] = html_text(body)
    # Newsletters pad their preview text with invisible characters; drop them.
    values['body'] = INVISIBLE.sub('', values['body'])
    # Outlook leaves trailing spaces on each line.
    values['body'] = re.sub(r'\n{3,}', '\n\n', re.sub(r'[ \t]+\n', '\n', values['body'].replace('\r\n', '\n'))).strip()
    if values['occurred_at'] is None or values['occurred_at'].tzinfo is None:
        raise ValidationError('The message needs a sent or received date. Save it from Sent Items or the Inbox rather than Drafts.')
    if not values['subject']:
        raise ValidationError('The message has no subject.')
    if not values['body']:
        raise ValidationError('The message has no readable body.')
    if any('\x00' in values[key] for key in ['body', 'subject', 'sender', 'message_id']):
        raise ValidationError('Null characters are not supported in email text.')
    if len(values['body']) > MAX_BODY:
        # Long newsletters and threads are kept, shortened to the start of the message (the most recent text).
        values['body'] = values['body'][:MAX_BODY - len(SHORTENED)].rstrip() + SHORTENED
    if len(values['subject']) > 500 or len(values['sender']) > 320 or len(values['message_id']) > 500:
        raise ValidationError('Use a message with a subject up to 500 characters.')
    return values


def parse_message(raw):
    if not raw or len(raw) > MAX_EMAIL_BYTES:
        raise ValidationError('Upload an email no larger than 10 MB.')
    try:
        msg = BytesParser(policy=policy.default).parsebytes(raw)
        if len(list(msg.walk())) > 100:
            raise ValidationError('Too many message parts.')
        if not msg.get('Date') or not msg.get('From') or not msg.get('Subject'):
            raise ValidationError('The message must include From, Date and Subject headers.')
        occurred = parsedate_to_datetime(str(msg['Date']))
        if occurred is None or occurred.tzinfo is None:
            raise ValidationError('The message date must include a timezone.')
        part = msg.get_body(preferencelist=('plain', 'html'))
        if part is None:
            raise ValidationError('The message has no readable body.')
        body = part.get_content()
        if not isinstance(body, str):
            raise ValidationError('Unsupported message body.')
        html = body if part.get_content_type() == 'text/html' else None
        from .email_files import eml_files
        return finish_message({'sender': parseaddr(str(msg['From']))[1], 'subject': str(msg['Subject']).strip(), 'body': '' if html else body,
                               'html': html, 'occurred_at': occurred, 'message_id': str(msg.get('Message-ID', '')), 'files': eml_files(msg),
                               'to_headers': msg.get_all('To', []) + msg.get_all('Cc', [])})
    except ValidationError:
        raise
    except (ValueError, TypeError, LookupError, UnicodeError, RecursionError) as error:
        raise ValidationError('Could not parse this EML message.') from error


def parse_outlook(raw):
    if not raw or len(raw) > MAX_EMAIL_BYTES:
        raise ValidationError('Upload an email no larger than 10 MB.')
    from .msg_reader import parse_msg_bytes
    try:
        values = parse_msg_bytes(raw)
    except (ValueError, TypeError, LookupError, UnicodeError, OSError, IndexError, KeyError, RecursionError, __import__('struct').error) as error:
        raise ValidationError('Could not read this Outlook message. Save it from Outlook as an Outlook Message (.msg).') from error
    return finish_message(values)


class IntakeList(generics.ListCreateAPIView):
    permission_classes = [IntakePermission]
    serializer_class = EmailIntakeSerializer

    def get_queryset(self):
        status = self.request.query_params.get('status', 'pending')
        if status not in {'pending', 'accepted', 'dismissed', 'all'}:
            raise ValidationError('Invalid intake status.')
        # Personal by default; administrators may choose the Team scope to see everyone's.
        scope = self.request.query_params.get('scope', 'mine')
        if scope not in {'mine', 'team'}:
            raise ValidationError('Invalid scope.')
        queryset = visible_intake(self.request.user).order_by('-created_at', 'id').prefetch_related(files_prefetch())
        if scope == 'mine':
            queryset = queryset.filter(uploaded_by=self.request.user)
        if self.request.query_params.get('available') == 'true':
            queryset = queryset.filter(uploaded_by=self.request.user, status='pending', activity__isnull=True)
        query = self.request.query_params.get('q', '').strip()[:200]
        if query:
            from django.db.models import Q
            queryset = queryset.filter(Q(subject__icontains=query) | Q(sender__icontains=query))
        return queryset if status == 'all' else queryset.filter(status=status)

    def create(self, request):
        upload = request.FILES.get('file')
        name = upload.name.lower() if upload else ''
        if not name.endswith(EMAIL_TYPES):
            raise ValidationError({'file': 'Choose an email saved as .eml or .msg.'})
        raw = upload.read(MAX_EMAIL_BYTES + 1)
        values = parse_outlook(raw) if name.endswith('.msg') else parse_message(raw)
        item, outcome = stage_email(request.user, values['message_id'] or hashlib.sha256(raw).hexdigest(), values)
        return Response(self.get_serializer(item).data, status=200 if outcome == 'duplicate' else 201)


class IntakeDetail(APIView):
    permission_classes = [IntakePermission]

    def get(self, request, pk):
        item = get_object_or_404(visible_intake(request.user), pk=pk)
        people = email_people(item)
        addresses = [p['email'] for p in people]
        organizations = Organization.objects.filter(any_email(addresses, 'contacts__email'), contacts__is_active=True, contacts__deleted_at__isnull=True).distinct() if addresses else Organization.objects.none()
        result = EmailIntakeSerializer(item).data
        result['suggested_organizations'] = [{'id': str(org.pk), 'name': org.name} for org in organizations]
        # Outside people on the email; those not yet in the CRM are offered as new contacts with their address filled in.
        known = {e.lower() for e in Contact.objects.filter(any_email(addresses, 'email')).values_list('email', flat=True)} if addresses else set()
        result['people'] = [{**p, 'known': p['email'] in known} for p in people]
        due = re.search(r'^Follow-up:\s*(\d{4}-\d{2}-\d{2})\s*$', item.body, re.MULTILINE | re.IGNORECASE)
        title = re.search(r'^Next action:\s*(.{1,240})$', item.body, re.MULTILINE | re.IGNORECASE)
        try:
            date = serializers.DateField().run_validation(due.group(1)) if due else None
        except ValidationError:
            date = None
        result['suggested_action'] = {'title': title.group(1).strip(), 'due_date': str(date) if date else ''} if title else None
        return Response(result)

    @transaction.atomic
    def post(self, request, pk):
        require_object(request)
        # Keep organization→intake row lock ordering consistent with activity creation.
        if request.data.get('decision') == 'accept':
            org_id = serializers.UUIDField().run_validation(request.data.get('organization'))
            get_object_or_404(Organization.objects.select_for_update(), pk=org_id)
        item = get_object_or_404(visible_intake(request.user).select_for_update(), pk=pk)
        if request.data.get('decision') == 'restore':
            return self.restore(request, item)
        if item.status != 'pending':
            return Response({'detail': 'This message has already been reviewed.'}, status=409)
        if request.data.get('version') != item.version:
            return Response({'detail': 'This message changed. Reload it before reviewing.'}, status=409)
        decision = request.data.get('decision')
        if decision not in {'accept', 'dismiss'}:
            raise ValidationError({'decision': 'Choose accept or dismiss.'})
        if decision == 'accept':
            org_id = serializers.UUIDField().run_validation(request.data.get('organization'))
            organization = get_object_or_404(Organization, pk=org_id)
            # Use the same CRM validators as manual entry; email is data, never instructions.
            from types import SimpleNamespace
            # Cold outreach often goes to someone not yet in the CRM: add them here and make them the activity's contact.
            new_contact = None
            if request.data.get('new_contact') is not None:
                from .serializers import NewContactSerializer
                contact_serializer = NewContactSerializer(data=request.data['new_contact'])
                contact_serializer.is_valid(raise_exception=True)
                new_contact = contact_serializer.validated_data
                if new_contact['email'] and Contact.objects.filter(organization=organization, email__iexact=new_contact['email']).exists():
                    raise ValidationError({'new_contact': 'A contact with this email already exists here. Select them instead.'})
                new_contact = Contact.objects.create(organization=organization, created_by=request.user, updated_by=request.user, **new_contact)
                audit(request.user, organization, 'contact.email_intake', ['name', 'job_title', 'email'])
            activity_data = {
                'activity_type': request.data.get('activity_type', 'note'),
                'occurred_at': request.data.get('occurred_at', item.occurred_at.isoformat()),
                'notes': request.data.get('notes', item.body),
                'milestone': request.data.get('milestone', ''),
                'direction': request.data.get('direction') or email_direction(item.sender),
                'contact': str(new_contact.pk) if new_contact else request.data.get('contact'),
                'request_id': str(uuid.uuid5(item.pk, 'activity')),
            }
            activity_serializer = ActivitySerializer(data=activity_data, context={'view': SimpleNamespace(kwargs={'pk': str(organization.pk)})})
            activity_serializer.is_valid(raise_exception=True)
            task_serializer = None
            if request.data.get('next_action') is not None:
                raw_task = request.data['next_action']
                if not isinstance(raw_task, dict):
                    raise ValidationError({'next_action': 'Provide action fields.'})
                if set(raw_task) - {'title', 'assigned_to', 'due_date', 'contact'}:
                    raise ValidationError({'next_action': 'Unsupported action fields.'})
                if new_contact:
                    raw_task = {**raw_task, 'contact': str(new_contact.pk)}
                task_serializer = NextActionSerializer(data={**raw_task, 'organization': str(organization.pk), 'request_id': str(uuid.uuid5(item.pk, 'action'))})
                task_serializer.is_valid(raise_exception=True)
            # The Activity Log's Owner is the employee who forwarded or uploaded the email, not whoever reviews it.
            item.activity = activity_serializer.save(organization=organization, author=request.user, performed_by=item.uploaded_by)
            audit(request.user, organization, 'activity.email_intake', ['activity_type', 'occurred_at', 'notes', 'milestone', 'contact'])
            if task_serializer:
                item.next_action = task_serializer.save(created_by=request.user, updated_by=request.user, activity=item.activity)
                audit(request.user, organization, 'action.email_intake', ['title', 'due_date', 'assigned_to'])
            from identity.models import User
            recipients = serializers.ListField(child=serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True).exclude(email=''))).run_validation(request.data.get('notify_users', []))
            from .reporting import delivery_recipients, queue_deliveries, validate_sender
            if recipients:
                validate_sender(request.user)
            queue_deliveries(item.activity, delivery_recipients(recipients, []))
            from .reporting import dispatch_report
            transaction.on_commit(lambda: dispatch_report(item.activity_id))
            # Files kept from the email go onto the activity.
            from .models import ReportAttachment
            ReportAttachment.objects.filter(email=item, activity__isnull=True).update(activity=item.activity)
            item.status = 'accepted'
        else:
            item.status = 'dismissed'
        item.reviewed_by = request.user
        item.reviewed_at = timezone.now()
        item.version += 1
        item.save()
        return Response(EmailIntakeSerializer(item).data)

    def restore(self, request, item):
        """A dismissal is never final: an administrator, or whoever dismissed it, puts the email back in Email Staging."""
        if item.status != 'dismissed':
            return Response({'detail': 'Only dismissed messages can be restored.'}, status=409)
        if not (is_admin(request.user) or item.reviewed_by_id == request.user.pk):
            return Response({'detail': 'Only an administrator or the person who dismissed this message can restore it.'}, status=403)
        if request.data.get('version') != item.version:
            return Response({'detail': 'This message changed. Reload it before restoring.'}, status=409)
        item.status, item.reviewed_by, item.reviewed_at = 'pending', None, None
        item.version += 1
        item.save()
        log.info('Email Staging message %s restored by user %s', item.pk, request.user.pk)
        return Response(EmailIntakeSerializer(item).data)

    @transaction.atomic
    def delete(self, request, pk):
        """Administrators can permanently delete a dismissed message (the only email action that cannot be undone)."""
        if not is_admin(request.user):
            return Response({'detail': 'Only administrators can permanently delete messages.'}, status=403)
        item = get_object_or_404(EmailIntake.objects.select_for_update(), pk=pk)
        if item.status != 'dismissed':
            return Response({'detail': 'Dismiss the message before deleting it permanently.'}, status=409)
        # Colleagues' copies of this email stay; they no longer point at it.
        EmailIntake.objects.filter(copy_of=item).update(copy_of=None)
        item.delete()
        log.info('Email Staging message %s permanently deleted by user %s', pk, request.user.pk)
        return Response(status=204)
