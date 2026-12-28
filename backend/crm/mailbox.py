"""Stage emails forwarded to the dedicated CRM mailbox in Email Staging.

An approved employee forwards a message to the mailbox. The poller reads unread messages over IMAP,
accepts only forwards from an approved contributor/administrator at an allowed company domain, unwraps
the original message (attached, or Gmail/Outlook inline forward), and stages it as that employee's pending
intake. Nothing else in the CRM changes until someone reviews it in Email Staging, as with uploads.
Each processed message is marked read so it is not fetched again; Message-IDs also prevent duplicates.
"""
import hashlib
import imaplib
import logging
import re
from datetime import datetime
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parseaddr
from zoneinfo import ZoneInfo
from django.conf import settings
from django.db import IntegrityError
from rest_framework.exceptions import ValidationError
from identity.models import User
from identity.permissions import capabilities
from .intake import MAX_EMAIL_BYTES, finish_message, parse_message, stage_email
from .models import EmailIntake

log = logging.getLogger(__name__)
FORWARD_MARKERS = re.compile(r'^-{3,}\s*(Forwarded message|Original Message)\s*-{3,}\s*$', re.I | re.M)
# Outlook's plain-text forwards bold the labels as *From:* / *Sent:*.
OUTLOOK_HEADER = re.compile(r'^\*?From:\*?\s*.+\n(?:.*\n){0,2}?\*?(Sent|Date):\*?\s*.+$', re.I | re.M)
DATE_FORMATS = ['%a, %b %d, %Y at %I:%M %p', '%a, %b %d, %Y at %H:%M', '%A, %B %d, %Y %I:%M %p', '%A, %B %d, %Y at %I:%M %p',
                '%a, %d %b %Y %H:%M:%S %z', '%d %B %Y %H:%M', '%m/%d/%Y %I:%M %p', '%B %d, %Y at %I:%M %p']


def forwarder(message):
    """The approved employee who forwarded the message, or None."""
    address = parseaddr(str(message.get('From', '')))[1].strip().lower()
    domain = address.rpartition('@')[2]
    if not address or (settings.GOOGLE_ALLOWED_DOMAINS and domain not in settings.GOOGLE_ALLOWED_DOMAINS):
        return None
    # A message the receiving server marked as failing sender checks is never trusted.
    results = ' '.join(str(v) for v in message.get_all('Authentication-Results', [])).lower()
    if 'dmarc=fail' in results or ('spf=fail' in results and 'dkim=pass' not in results):
        return None
    user = User.objects.filter(email__iexact=address, is_active=True, approved=True).first()
    return user if user and 'organization.write' in capabilities(user) else None


def mailbox_address(value):
    local, _, domain = parseaddr(value)[1].strip().lower().rpartition('@')
    return local.split('+', 1)[0], domain


def sent_to_no_reply(message):
    """True for a message addressed to the no-reply sending alias and not to the mailbox itself (a reply to a CRM email)."""
    no_reply, mailbox = mailbox_address(settings.DEFAULT_FROM_EMAIL), mailbox_address(settings.INTAKE_IMAP_USER)
    if not no_reply[0] or no_reply == mailbox:
        return False
    recipients = {mailbox_address(a) for _, a in getaddresses([str(v) for v in message.get_all('To', []) + message.get_all('Cc', [])])}
    return no_reply in recipients and mailbox not in recipients


ADDRESS = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def header_date(text):
    text = re.sub(r'\s+', ' ', text.strip())
    for fmt in DATE_FORMATS:
        try:
            value = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return value if value.tzinfo else value.replace(tzinfo=ZoneInfo(settings.BUSINESS_TIME_ZONE))
    return None


def unwrap_inline(values):
    """Use the original sender, subject and date from an inline forward's quoted header block."""
    body = values['body']
    marker = FORWARD_MARKERS.search(body) or OUTLOOK_HEADER.search(body)
    if not marker:
        return values
    block = body[marker.start():marker.start() + 1500]
    found = {}
    for line in block.splitlines()[:12]:
        key, _, value = line.partition(':')
        key, value = key.strip(' *').lower(), value.strip(' *')
        if key in {'from', 'date', 'sent', 'subject', 'to', 'cc'} and value and key not in found:
            found[key] = value
    if found.get('from'):
        # Outlook writes 'Doe, Jane <jane@x.com>' or 'Jane Doe [mailto:jane@x.com]', which parseaddr cannot read.
        address = parseaddr(found['from'])[1] or next(iter(ADDRESS.findall(found['from'])), '')
        if '@' in address:
            values['sender'] = address.lower()[:320]
    if found.get('subject'):
        values['subject'] = found['subject'][:500]
    if found.get('to') or found.get('cc'):
        # The forward's own To is the CRM mailbox; the quoted block names who the original went to.
        from .intake import address_list
        values['recipients'] = address_list([found.get('to', ''), found.get('cc', '')])
    when = header_date(found.get('date') or found.get('sent') or '')
    if when:
        values['occurred_at'] = when
    return values


def stage(raw):
    """Stage one mailbox message. Returns ('staged' | 'duplicate' | 'rejected', detail)."""
    if len(raw) > MAX_EMAIL_BYTES:
        return 'rejected', 'larger than 10 MB'
    message = BytesParser(policy=policy.default).parsebytes(raw)
    if sent_to_no_reply(message):
        return 'rejected', 'sent to the no-reply address'
    user = forwarder(message)
    if not user:
        return 'rejected', 'not forwarded by an approved CRM employee'
    attached = next((part for part in message.walk() if part.get_content_type() == 'message/rfc822'), None)
    try:
        if attached is not None:
            # Forwarded as an attachment: the attached message is the original, headers included.
            inner = attached.get_content()
            values = parse_message(inner.as_bytes(policy=policy.default) if hasattr(inner, 'as_bytes') else bytes(inner))
        else:
            values = unwrap_inline(parse_message(raw))
            values = finish_message({**values, 'html': None})
    except ValidationError as error:
        return 'rejected', str(error.detail[0] if isinstance(error.detail, list) else error.detail)
    identity = values['message_id'] or hashlib.sha256(raw).hexdigest()
    if attached is None and values['sender'] != parseaddr(str(message.get('From', '')))[1].strip().lower():
        # Each inline forward gets its own Message-ID, so recognise the same original by its sender, subject and date.
        identity = f"inline:{values['sender']}|{values['subject'].strip().lower()}|{values['occurred_at'].isoformat()}"
    _, outcome = stage_email(user, identity, values)
    return ('duplicate' if outcome == 'duplicate' else 'staged'), values['subject']


def poll(limit=50, connect=imaplib.IMAP4_SSL):
    """Fetch unread messages, stage them, and mark each processed message read. Returns a count per outcome."""
    counts = {'staged': 0, 'duplicate': 0, 'rejected': 0}
    client = connect(settings.INTAKE_IMAP_HOST, settings.INTAKE_IMAP_PORT, timeout=30)
    try:
        client.login(settings.INTAKE_IMAP_USER, settings.INTAKE_IMAP_PASSWORD)
        folder = settings.INTAKE_IMAP_FOLDER
        status, _ = client.select(folder if folder == 'INBOX' else '"%s"' % folder.replace('"', ''))
        if status != 'OK':
            raise RuntimeError(f'Mailbox folder "{folder}" was not found.')
        status, data = client.uid('SEARCH', None, 'UNSEEN')
        if status != 'OK':
            raise RuntimeError('Mailbox search failed.')
        for uid in data[0].split()[:limit]:
            status, parts = client.uid('FETCH', uid, '(BODY.PEEK[])')
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None) if status == 'OK' else None
            if raw is None:
                continue  # Left unread; retried next time.
            outcome, detail = stage(raw)
            counts[outcome] += 1
            if outcome == 'rejected':
                log.warning('Intake mailbox message %s not staged: %s', uid.decode(), detail)
            client.uid('STORE', uid, '+FLAGS', '(\\Seen)')
    finally:
        try:
            client.logout()
        except (imaplib.IMAP4.error, OSError):
            pass
    return counts
