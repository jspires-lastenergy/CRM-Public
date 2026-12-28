"""The welcome email a person receives when an administrator adds them. Sent from the CRM mailbox (noreplycrm@)."""
import logging
from email.mime.image import MIMEImage
from html import escape
from pathlib import Path
from django.conf import settings
from django.core.mail import EmailMultiAlternatives

log = logging.getLogger(__name__)
OVERVIEW = Path(__file__).resolve().parent / 'assets' / 'crm-overview.png'
OVERVIEW_CID = 'crm-overview'

# Kept short on purpose: what each part of the CRM is for, in the words the site uses.
OVERVIEW_BULLETS = [
    ('Deal Tracker', 'every organization we are working with, its stage, lead and next step.'),
    ('Activity Log', 'each call, email, meeting and message, so the whole team sees the history.'),
    ('Email Staging', 'forward an email to crm@example.com and log it with one click.'),
    ('Dashboard', 'your next steps and the team pipeline at a glance.'),
]
ROLE_LINES = {
    'administrator': 'As an administrator you can also add people and manage access.',
    'contributor': 'As a contributor you can add and update records.',
    'viewer': 'As a viewer you can see everything; ask an administrator if you need to make changes.',
}


def invitation_email(email, role, invited_by):
    """Build the message: plain text for every client, HTML with the overview image for those that show it."""
    url = settings.CRM_PUBLIC_URL.rstrip('/') + '/'
    role_line = ROLE_LINES.get(role, '')
    subject = settings.EMAIL_SUBJECT_TAG + 'You have been added to the CRM'
    bullets_text = '\n'.join(f'- {name}: {text}' for name, text in OVERVIEW_BULLETS)
    text = (f'{invited_by} has added you to the Corporate Development CRM.\n\n'
            f'Sign in: {url}\nUse "Continue with Google" with this address ({email}).\n\n'
            f'What it is for\n{bullets_text}\n\n{role_line}\n')
    image = OVERVIEW.read_bytes() if OVERVIEW.is_file() else None
    bullets_html = ''.join(f'<li style="margin:0 0 6px"><strong>{escape(name)}</strong>: {escape(text)}</li>' for name, text in OVERVIEW_BULLETS)
    picture = (f'<p style="margin:24px 0 8px;font-weight:600">How it fits together</p>'
               f'<img src="cid:{OVERVIEW_CID}" alt="Overview of how the CRM works" width="600" style="max-width:100%;height:auto;border:1px solid #d6d3c8">') if image else ''
    html = f'''<div style="background:#fbf8ed;padding:24px;font-family:Arial,Helvetica,sans-serif;color:#1f2942;font-size:16px;line-height:1.5">
<div style="max-width:600px;margin:0 auto">
<p style="font-size:13px;letter-spacing:2px;font-weight:700;margin:0 0 16px">CORPORATE DEVELOPMENT</p>
<h1 style="font-size:24px;margin:0 0 12px">You have been added to the CRM</h1>
<p style="margin:0 0 20px">{escape(invited_by)} has added you to the Corporate Development CRM.</p>
<p style="margin:0 0 8px"><a href="{escape(url)}" style="display:inline-block;background:#e37056;color:#1f2942;font-weight:700;text-decoration:none;padding:12px 24px">Sign In</a></p>
<p style="margin:0 0 24px">Use <strong>Continue with Google</strong> with this address ({escape(email)}).</p>
<p style="margin:0 0 8px;font-weight:600">What it is for</p>
<ul style="margin:0 0 12px;padding-left:20px">{bullets_html}</ul>
<p style="margin:0">{escape(role_line)}</p>
{picture}
</div></div>'''
    message = EmailMultiAlternatives(subject=subject, body=text, from_email=settings.DEFAULT_FROM_EMAIL, to=[email])
    message.attach_alternative(html, 'text/html')
    if image:
        message.mixed_subtype = 'related'
        part = MIMEImage(image, 'png')
        part.add_header('Content-ID', f'<{OVERVIEW_CID}>')
        part.add_header('Content-Disposition', 'inline', filename='crm-overview.png')
        message.attach(part)
    return message


def send_invitation_email(email, role, invited_by):
    """Send the welcome email. Returns True when sent; adding the person never fails because email could not go out."""
    if not settings.REPORT_EMAIL_ENABLED or settings.REPORT_EMAIL_TRANSPORT != 'smtp' or not settings.EMAIL_HOST:
        return False
    try:
        return invitation_email(email, role, invited_by).send(fail_silently=False) == 1
    except Exception:  # noqa: BLE001 - any mail failure is reported to the administrator, never raised
        log.exception('Invitation email to a new user could not be sent.')
        return False
