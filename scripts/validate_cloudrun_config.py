"""Validate the non-secret staging (or, with --production, production) config before running the documented gcloud commands."""
import argparse
import json
import re
from email.utils import parseaddr
from pathlib import Path
from urllib.parse import urlsplit

EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[a-z0-9]+(?:[.-][a-z0-9]+)*\.[a-z]{2,}')
# The CRM mailbox (SMTP summaries + IMAP intake). Present as a group or not at all; the app password is a secret.
MAILBOX_KEYS = {'EMAIL_HOST', 'EMAIL_PORT', 'EMAIL_USE_TLS', 'EMAIL_HOST_USER', 'DEFAULT_FROM_EMAIL',
                'REPORT_EMAIL_TRANSPORT', 'INTAKE_IMAP_ENABLED', 'INTAKE_IMAP_FOLDER'}


def validate(path, migration=False, gmail_sending=False, production=False):
    if migration and gmail_sending:
        raise ValueError('Do not enable email sending in migration configuration.')
    values = json.loads(Path(path).read_text(encoding='utf-8'))
    required = {
        'APP_ENV': 'production' if production else 'staging', 'DEV_LOGIN_ENABLED': 'false', 'SERVE_FRONTEND': 'true',
        'TRUST_PROXY_HTTPS': 'true', 'POSTGRES_DB': 'crm',
        'POSTGRES_USER': 'crm_migrator' if migration else 'crm_app',
        'DB_PORT': '5432',
    }
    other = {'DB_HOST', 'DJANGO_ALLOWED_HOSTS', 'CSRF_TRUSTED_ORIGINS', 'CRM_PUBLIC_URL',
             'GOOGLE_CLIENT_ID', 'GOOGLE_ALLOWED_DOMAINS', 'BUSINESS_TIME_ZONE', 'REPORT_EMAIL_ENABLED'}
    if not isinstance(values, dict):
        raise ValueError('Use a JSON object.')
    # REPORT_EMAIL_TRANSPORT is shared with Gmail sending, so it alone does not mean the mailbox is configured.
    mailbox = bool(set(values) & (MAILBOX_KEYS - {'REPORT_EMAIL_TRANSPORT'}))
    if mailbox:
        other |= MAILBOX_KEYS
    if gmail_sending:
        required.update(REPORT_EMAIL_ENABLED='true', REPORT_EMAIL_TRANSPORT='gmail', GMAIL_SENDING_ENABLED='true')
    if set(values) != set(required) | other:
        raise ValueError('Use only the keys in staging.env.example.json. Supply secret values through Secret Manager.')
    if any(not isinstance(v, str) or 'REPLACE' in v.upper() for v in values.values()):
        raise ValueError('Replace every placeholder and keep all configuration values as strings.')
    for key, expected in required.items():
        if values[key] != expected:
            raise ValueError(f'Incorrect setting: {key}')
    sending, intake = values['REPORT_EMAIL_ENABLED'], values.get('INTAKE_IMAP_ENABLED', 'false')
    if sending not in {'true', 'false'} or intake not in {'true', 'false'}:
        raise ValueError('Email switches must be "true" or "false".')
    if migration and 'true' in {sending, intake}:
        raise ValueError('Migration configuration must not send or read email; set both email switches to "false".')
    if mailbox:
        for key, expected in {'EMAIL_HOST': 'smtp.gmail.com', 'EMAIL_PORT': '587', 'EMAIL_USE_TLS': 'true'}.items():
            if values[key] != expected:
                raise ValueError(f'Incorrect mailbox setting: {key}')
        if not gmail_sending and values['REPORT_EMAIL_TRANSPORT'] != 'smtp':
            raise ValueError('Incorrect mailbox setting: REPORT_EMAIL_TRANSPORT')
        sender = values['DEFAULT_FROM_EMAIL']
        if not EMAIL.fullmatch(values['EMAIL_HOST_USER']) or '\n' in sender or '\r' in sender or not EMAIL.fullmatch(parseaddr(sender)[1]):
            raise ValueError('Supply the mailbox address and a valid From address.')
        if production and values['INTAKE_IMAP_FOLDER'].strip().upper() != 'INBOX':
            raise ValueError('Production reads the mailbox inbox (INTAKE_IMAP_FOLDER=INBOX); dev and staging use their own labels.')
        if not production and values['INTAKE_IMAP_FOLDER'].strip().upper() in {'', 'INBOX'}:
            raise ValueError('Staging must read its own mailbox folder (CRM Staging), never the production inbox.')
    elif sending == 'true' and not gmail_sending:
        raise ValueError('Sending email needs the mailbox settings.')
    staging_db = '/cloudsql/exampcrm-staging:us-east1:crm-staging-db'
    if production:
        if values['DB_HOST'] == staging_db or not re.fullmatch(r'/cloudsql/[a-z][a-z0-9-]{4,28}[a-z0-9]:us-east1:crm-db', values['DB_HOST']):
            raise ValueError('DB_HOST must be the production instance /cloudsql/<project>:us-east1:crm-db, never staging.')
    elif values['DB_HOST'] != staging_db:
        raise ValueError('Incorrect setting: DB_HOST')
    origin = urlsplit(values['CRM_PUBLIC_URL'])
    if origin.scheme != 'https' or not origin.hostname or origin.username or origin.password or origin.port or origin.path or origin.query or origin.fragment:
        raise ValueError('CRM_PUBLIC_URL must be an HTTPS origin with no path, port, credentials, or query.')
    if values['DJANGO_ALLOWED_HOSTS'] != origin.hostname or values['CSRF_TRUSTED_ORIGINS'] != values['CRM_PUBLIC_URL']:
        raise ValueError('Allowed host, trusted origin, and public URL must match the one approved staging origin.')
    if not re.fullmatch(r'[A-Za-z0-9._-]+\.apps\.googleusercontent\.com', values['GOOGLE_CLIENT_ID']):
        raise ValueError('Supply the real staging Google web client ID.')
    if not all(re.fullmatch(r'[a-z0-9]+(?:[.-][a-z0-9]+)*\.[a-z]{2,}', d) for d in values['GOOGLE_ALLOWED_DOMAINS'].split(',')):
        raise ValueError('Supply exact verified Workspace domains, lowercase and comma-separated without spaces.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config')
    parser.add_argument('--migration', action='store_true')
    parser.add_argument('--production', action='store_true', help='Validate production instead of staging settings.')
    parser.add_argument('--gmail-sending', action='store_true', help='Explicitly validate approved Gmail-enabled web/worker settings.')
    args = parser.parse_args()
    try:
        validate(args.config, args.migration, args.gmail_sending, args.production)
    except (ValueError, OSError) as error:
        # Messages are fixed text, never file contents, so accidentally pasted credentials are not echoed.
        raise SystemExit(f'Invalid config: {error} Check against staging.env.example.json; never put secret values in this file.')
    print('Staging configuration passed validation; secret values must still be injected separately.')
