"""Import rows that match an existing record update it rather than adding a duplicate.

The CRM's current data is the starting point. A file value fills an empty field or replaces a
different one; a blank cell never erases CRM data; new source columns are added to the record's
source details. Every change is listed in the preview, and the commit re-checks the CRM so a
record edited after the preview is not overwritten unseen.
"""
import re
from collections import defaultdict
from urllib.parse import urlsplit
from django.db.models import F

SUFFIXES = {'inc', 'incorporated', 'llc', 'l l c', 'ltd', 'limited', 'corp', 'corporation', 'co', 'company', 'plc', 'gmbh', 'sa', 'ag', 'nv', 'bv',
            'lp', 'llp', 'pllc', 'group', 'holdings', 'holding'}
# Shared hosts say nothing about which company a record is.
SHARED_DOMAINS = {'linkedin.com', 'gmail.com', 'outlook.com', 'hotmail.com', 'yahoo.com', 'google.com', 'facebook.com', 'twitter.com', 'x.com', 'example.com'}
ORG_FIELDS = ['website', 'record_type', 'lead', 'legacy_lead', 'stage', 'segment', 'subsegment', 'market', 'tier', 'instrument', 'project_site',
              'next_step', 'follow_up_date', 'locations', 'notes']
CONTACT_FIELDS = ['name', 'job_title', 'email', 'phone', 'email_basis', 'email_verification', 'email_confidence', 'phone_basis',
                  'phone_verification', 'phone_confidence', 'location', 'notes']
FOREIGN = {'lead': 'lead_id', 'stage': 'stage_id'}
LABELS = {'project_site': 'Project / Site', 'follow_up_date': 'Reply Due', 'legacy_lead': 'Lead (Source Name)', 'job_title': 'Title', 'legacy_fields': 'Source Details'}


def exact_key(value):
    return ' '.join((value or '').casefold().split())


def company_key(name):
    """'The Acme Co., Inc.' and 'Acme' share a key."""
    words = re.sub(r'[^a-z0-9]+', ' ', (name or '').casefold()).split()
    if words[:1] == ['the']:
        words = words[1:]
    while len(words) > 1 and words[-1] in SUFFIXES:
        words.pop()
    return ' '.join(words)


def domain(url):
    url = (url or '').strip().lower()
    if not url:
        return ''
    host = urlsplit(url if '://' in url else 'https://' + url).hostname or ''
    host = host.removeprefix('www.')
    return '' if host in SHARED_DOMAINS or '.' not in host else host


class OrganizationIndex:
    """Find the organization an import row refers to: exact name first, then a near match for review."""
    def __init__(self, organizations):
        self.exact, self.loose, self.domains = defaultdict(list), defaultdict(list), defaultdict(list)
        for org in organizations:
            self.add(org)

    def add(self, org):
        self.exact[exact_key(org.name)].append(org)
        if company_key(org.name):
            self.loose[company_key(org.name)].append(org)
        if domain(getattr(org, 'website', '')):
            self.domains[domain(org.website)].append(org)

    def find(self, name, website=''):
        """Return (organization, 'exact' | 'possible' | None, reason)."""
        found = self.exact.get(exact_key(name), [])
        if len(found) == 1:
            return found[0], 'exact', ''
        if len(found) > 1:
            return None, 'ambiguous', 'Name matches several organizations.'
        for candidates, reason in ((self.loose.get(company_key(name), []), 'Similar name'), (self.domains.get(domain(website), []) if domain(website) else [], 'Same website')):
            unique = list({o.pk: o for o in candidates}.values())
            if len(unique) == 1:
                return unique[0], 'possible', reason
        return None, None, ''


def blank(value):
    return value in (None, '', [], {}, 'unknown')


def current(record, field):
    value = getattr(record, FOREIGN.get(field, field))
    return value.isoformat() if hasattr(value, 'isoformat') else value


def changes(record, incoming, fields, names=None):
    """Field changes as {field: {'from': old, 'to': new}} plus the values to save."""
    names = names or {}
    found, values = {}, {}
    for field in fields:
        if field not in incoming or blank(incoming[field]):
            continue
        new, old = incoming[field], current(record, field)
        if field == 'locations':
            new = list(old or []) + [item for item in new if item not in (old or [])]
        elif isinstance(new, str) and isinstance(old, str) and field in {'notes', 'project_site', 'next_step'} and new.strip() in old:
            continue
        elif field == 'stage' and new == 'unclassified':
            continue
        if new == old or (isinstance(new, str) and isinstance(old, str) and new.strip() == old.strip()):
            continue
        show = names.get(field, {})
        found[field] = {'label': LABELS.get(field, field.replace('_', ' ').title()), 'from': show.get(old, old) if not blank(old) else '', 'to': show.get(new, new)}
        values[FOREIGN.get(field, field)] = new
    extra = {k: v for k, v in (incoming.get('legacy_fields') or {}).items() if v not in ('', None)}
    merged = {**(record.legacy_fields or {}), **extra}
    if merged != (record.legacy_fields or {}):
        added = [k for k in extra if (record.legacy_fields or {}).get(k) != extra[k]]
        found['legacy_fields'] = {'label': LABELS['legacy_fields'], 'from': '', 'to': ', '.join(added)}
        values['legacy_fields'] = merged
    return found, values


def apply(record, values, user):
    """Save planned values; returns the changed field names."""
    for field, value in values.items():
        setattr(record, field, value)
    record.updated_by = user
    record.version = F('version') + 1
    record.save(update_fields=[*values, 'updated_by', 'version', 'updated_at'])
    return list(values)
