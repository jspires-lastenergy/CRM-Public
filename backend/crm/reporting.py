"""Private report attachments and durable, separately configured email delivery."""
from pathlib import Path
from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.http import content_disposition_header
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import ReportAttachment, ReportDelivery
from .importing import ImportPermission
from identity.models import User
from identity.permissions import capabilities
from identity.gmail import GmailUnavailable, send_connection, send_message

MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024
TYPES = {'.pdf': 'application/pdf', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.txt': 'text/plain', '.csv': 'text/csv', '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}


def checked_attachment(name, data):
    """The content type of an allowed attachment; raises ValidationError otherwise."""
    suffix = Path(name).suffix.lower()
    if suffix not in TYPES or not data or len(data) > MAX_ATTACHMENT_BYTES or len(name) > 200:
        raise ValidationError('Use PDF, PNG, JPEG, TXT, CSV, DOCX or XLSX, up to 5 MB each.')
    signatures = {'.pdf': b'%PDF-', '.png': b'\x89PNG\r\n\x1a\n', '.jpg': b'\xff\xd8\xff', '.jpeg': b'\xff\xd8\xff', '.docx': b'PK\x03\x04', '.xlsx': b'PK\x03\x04'}
    if suffix in signatures and not data.startswith(signatures[suffix]):
        raise ValidationError('The file content does not match its extension.')
    if suffix in {'.txt', '.csv'}:
        try:
            if '\x00' in data.decode('utf-8-sig'):
                raise ValueError
        except (UnicodeError, ValueError):
            raise ValidationError('Text attachments must be UTF-8 text.')
    return {'content_type': TYPES[suffix], 'data': data}


class AttachmentUpload(APIView):
    permission_classes = [ImportPermission]

    def post(self, request):
        upload = request.FILES.get('file')
        if not upload:
            raise ValidationError({'file': 'Choose a file.'})
        name = Path(upload.name).name
        data = upload.read(MAX_ATTACHMENT_BYTES + 1)
        kind = checked_attachment(name, data)['content_type']
        item = ReportAttachment.objects.create(uploaded_by=request.user, filename=name, content_type=kind, size=len(data), content=data)
        return Response({'id': str(item.pk), 'filename': item.filename, 'size': item.size}, status=201)


class AttachmentDownload(APIView):
    def get(self, request, pk):
        item = get_object_or_404(ReportAttachment, pk=pk)
        if item.activity_id is None and item.uploaded_by_id != request.user.pk:
            # A file kept from a staged email: whoever can open that email can open its files.
            from .intake import visible_intake
            if not (item.email_id and visible_intake(request.user).filter(pk=item.email_id).exists()):
                return Response(status=404)
        response = HttpResponse(bytes(item.content), content_type=item.content_type)
        response['Content-Disposition'] = content_disposition_header(True, item.filename)
        response['X-Content-Type-Options'] = 'nosniff'
        response['Cache-Control'] = 'private, no-store'
        return response


def delivery_recipients(users, emails):
    recipients = {u.email.lower(): u for u in users}
    for email in emails:
        email = email.strip().lower()
        known = User.objects.filter(email__iexact=email).first()
        if known and (not known.is_active or not known.approved):
            raise ValidationError({'notify_emails': 'A selected employee is inactive or unapproved.'})
        recipients.setdefault(email, known)
    if len(recipients) > 50:
        raise ValidationError({'notify_users': 'Choose at most 50 unique email recipients.'})
    return recipients


def validate_sender(user):
    if settings.REPORT_EMAIL_TRANSPORT == 'gmail':
        if not settings.REPORT_EMAIL_ENABLED:
            raise ValidationError({'email_summary': 'Gmail report sending is not enabled yet. Save without emailing.'})
        try:
            send_connection(user)
        except GmailUnavailable as error:
            raise ValidationError({'email_summary': str(error)}) from None


def queue_deliveries(activity, recipients):
    sender = ''
    if recipients and settings.REPORT_EMAIL_TRANSPORT == 'gmail':
        validate_sender(activity.author)
        sender = send_connection(activity.author).email
    ReportDelivery.objects.bulk_create([ReportDelivery(activity=activity, recipient=user, email=email,
        transport=settings.REPORT_EMAIL_TRANSPORT, sender_email=sender) for email, user in recipients.items()])


def dispatch_delivery(pk):
    if not settings.REPORT_EMAIL_ENABLED:
        return
    with transaction.atomic():
        delivery = ReportDelivery.objects.select_for_update(of=('self',)).select_related('recipient', 'activity__organization', 'activity__author').get(pk=pk)
        if delivery.status != 'pending':
            return
        if delivery.transport != settings.REPORT_EMAIL_TRANSPORT:
            return  # Never silently send an old SMTP queue through a new mailbox.
        if ('activity.write' not in capabilities(delivery.activity.author)
                or (delivery.recipient_id and (not delivery.recipient.is_active or not delivery.recipient.approved
                                              or delivery.recipient.email.lower() != delivery.email.lower()))):
            delivery.status = 'blocked'
            delivery.last_error = 'Recipient access or address changed; review required.'
            delivery.save()
            return
        delivery.status = 'sending'
        delivery.attempts += 1
        delivery.save()
    activity = delivery.activity
    link = settings.CRM_PUBLIC_URL.rstrip('/') + '/#organization/' + str(activity.organization_id) + '?activity=' + str(activity.pk)
    external = ', '.join(activity.participants.values_list('name', flat=True)) or (activity.contact.name if activity.contact_id else 'Not specified')
    internal = ', '.join(u.get_full_name() or u.username for u in activity.internal_attendees.all()) or 'Not specified'
    body = f'{activity.get_activity_type_display()} report: {activity.organization.name}\nDate: {activity.occurred_at.isoformat()}\nSubmitted by: {activity.author.get_full_name() or activity.author.username}\nDirection: {activity.get_direction_display()}\nExternal attendees: {external}\nInternal attendees: {internal}\n\nNotes\n{activity.notes}\n\nNext steps\n{activity.next_steps or "None recorded"}\n\nView report and protected attachments: {link}\n'
    body += f'\nStage: {activity.organization.stage.name}\n'
    if activity.milestone:
        body += f'\nMilestone: {activity.milestone}\n'
    tasks = list(activity.follow_up_items.select_related('assigned_to'))
    if tasks:
        body += '\nFollow-ups\n' + '\n'.join(f'{task.title} — {task.assigned_to.get_full_name() or task.assigned_to.username} — due {task.due_date} ({task.status})' for task in tasks) + '\n'
    try:
        subject = settings.EMAIL_SUBJECT_TAG + f'{activity.get_activity_type_display()} report — {activity.organization.name}'[:200].replace('\r', ' ').replace('\n', ' ')
        message = EmailMessage(subject=subject, body=body,
            from_email=delivery.sender_email if delivery.transport == 'gmail' else settings.DEFAULT_FROM_EMAIL,
            to=[delivery.email], headers={'Message-ID': f'<crm-report-{delivery.pk}@{settings.REPORT_MESSAGE_DOMAIN}>'})
        if delivery.transport == 'gmail':
            status, message_id, error = send_message(activity.author, message, delivery.sender_email)
            ReportDelivery.objects.filter(pk=pk).update(status=status, provider_message_id=message_id,
                last_error=error, sent_at=timezone.now() if status == 'sent' else None)
            return
        if message.send(fail_silently=False) != 1:
            raise RuntimeError('Email backend did not acknowledge delivery.')
    except GmailUnavailable as error:
        ReportDelivery.objects.filter(pk=pk).update(status='failed', last_error=str(error))
    except Exception:
        # SMTP failure after DATA may have delivered. Never auto-retry ambiguous sends.
        ReportDelivery.objects.filter(pk=pk).update(status='unknown', last_error='Delivery not confirmed. Operator review required before retry.')
    else:
        ReportDelivery.objects.filter(pk=pk).update(status='sent', sent_at=timezone.now(), last_error='')


def dispatch_report(activity_id):
    if settings.REPORT_EMAIL_TRANSPORT == 'gmail':
        return  # Durable queue is drained by send_report_emails, outside HTTP requests.
    for pk in ReportDelivery.objects.filter(activity_id=activity_id, status='pending').values_list('pk', flat=True):
        dispatch_delivery(pk)


class RetryDelivery(APIView):
    permission_classes = [ImportPermission]

    @transaction.atomic
    def post(self, request, pk):
        item = get_object_or_404(ReportDelivery.objects.select_for_update().select_related('activity__author'),
                                 pk=pk, activity__author=request.user)
        if item.status not in {'pending', 'failed'}:
            return Response({'detail': 'Only queued or definitively failed sends can be retried. Uncertain sends require operator review.'}, status=409)
        if not settings.REPORT_EMAIL_ENABLED or item.transport != settings.REPORT_EMAIL_TRANSPORT:
            raise ValidationError('This report email transport is not enabled.')
        validate_sender(request.user)
        item.status, item.last_error = 'pending', ''
        item.save(update_fields=['status', 'last_error'])
        return Response({'detail': 'Email queued. The delivery worker will process it.'})
