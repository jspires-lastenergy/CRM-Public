"""Explicit, previewed mappings; retain every unmapped source column."""
import re
from datetime import datetime
from types import SimpleNamespace
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from identity.models import User
from .models import Organization, Contact, Activity, RelationshipStage, ImportedRecord, ExternalReference
from .serializers import OrganizationSerializer, ActivitySerializer
from .feature_serializers import ContactSerializer

FIELDS = {
    'organizations': ['name', 'website', 'record_type', 'lead', 'stage', 'segment', 'subsegment', 'market', 'tier', 'instrument', 'project_site', 'next_step', 'follow_up_date', 'locations', 'notes', 'owner_email', 'source_id'],
    'contacts': ['organization', 'name', 'job_title', 'email', 'phone', 'email_basis', 'email_verification', 'email_confidence', 'phone_basis', 'phone_verification', 'phone_confidence', 'location', 'notes', 'source_id'],
    'activities': ['organization', 'contact_email', 'participant_emails', 'activity_type', 'occurred_at', 'direction', 'notes', 'next_steps', 'source_id'],
}


def normalize(value):
    return ' '.join(value.casefold().split())


def header_key(value):
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', value.casefold()).split())


ALIASES = {
    'website': ['website', 'company website', 'company site', 'url', 'web', 'domain'],
    'record_type': ['record type', 'type', 'category', 'relationship type'],
    'lead': ['lead', 'account lead', 'relationship lead', 'owner'],
    'stage': ['stage', 'status', 'pipeline stage'],
    'segment': ['segment', 'sector', 'industry', 'vertical'],
    'subsegment': ['subsegment', 'sub segment'],
    'market': ['market', 'region', 'iso', 'geography', 'country'],
    'tier': ['tier', 'priority'],
    'instrument': ['instrument', 'structure', 'deal type'],
    'project_site': ['project site', 'project', 'site', 'project location'],
    'next_step': ['next step', 'next steps', 'next action'],
    'follow_up_date': ['reply due', 'follow up date', 'follow up', 'next follow up', 'due date', 'next touch'],
    'locations': ['locations', 'location', 'hq', 'headquarters'],
    'notes': ['notes', 'description', 'comments', 'key blocker', 'notes key blocker'],
    'owner_email': ['owner email', 'lead email'],
    'source_id': ['source id', 'record id', 'id'],
    'organization': ['organization', 'organization name', 'company', 'company name', 'account', 'account name', 'organization id', 'account id', 'counterparty'],
    'email': ['email', 'email address', 'e mail', 'work email'],
    'job_title': ['job title', 'title', 'role', 'position'],
    'phone': ['phone', 'phone number', 'mobile', 'cell'],
    'location': ['location', 'city', 'based in'],
    'occurred_at': ['occurred at', 'date', 'activity date', 'date time'],
    'activity_type': ['activity type', 'type', 'channel'],
    'next_steps': ['next steps', 'next step', 'follow up'],
}
# Generic words match only a whole header, never part of a longer one.
GENERIC = {'name', 'type', 'date', 'id', 'site', 'project', 'owner', 'status', 'web', 'role', 'cell', 'account', 'title', 'company', 'follow up', 'location', 'region', 'lead', 'notes', 'email', 'phone', 'tier', 'iso', 'hq'}


def suggest_mapping(entity, headers):
    """Exact alias matches first, then a header containing a specific alias (e.g. "Company Website URL")."""
    aliases = dict(ALIASES)
    aliases['name'] = ['name', 'company', 'company name', 'organization', 'organization name', 'account name', 'counterparty'] if entity == 'organizations' else ['name', 'full name', 'contact name']
    if entity != 'organizations':
        aliases['notes'] = ['notes', 'description', 'comments', 'summary']
    keys = {h: header_key(h) for h in headers}
    used, mapping = set(), {}
    for exact in (True, False):
        for field in FIELDS[entity]:
            if field in mapping:
                continue
            names = [header_key(a) for a in aliases.get(field, [field.replace('_', ' ')])]
            if not exact:
                names = [n for n in names if n not in GENERIC]
            match = next((h for n in names for h in headers if h not in used and (keys[h] == n if exact else f' {n} ' in f' {keys[h]} ')), None)
            if match:
                mapping[field] = [match]
                used.add(match)
    if entity == 'contacts' and 'name' not in mapping:
        names = [next((h for h in headers if keys[h] == part and h not in used), None) for part in ['first name', 'last name']]
        if all(names):
            mapping['name'] = names
    return mapping


def as_date(text):
    text = text.strip()
    found = re.match(r'^(\d{4}-\d{2}-\d{2})', text)
    if found:
        return found.group(1)
    for pattern in ('%m/%d/%Y', '%m/%d/%y', '%d %b %Y', '%b %d, %Y', '%B %d, %Y'):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            pass
    return None


def plan_import(batch, mapping, default_owner, separate=()):
    fields = FIELDS[batch.entity]
    required = ['name'] if batch.entity == 'organizations' else ['organization', 'name'] if batch.entity == 'contacts' else ['organization', 'activity_type', 'occurred_at', 'notes']
    if not isinstance(mapping, dict) or set(mapping) - set(fields) or any(not mapping.get(f) for f in required):
        raise ValidationError({'mapping': 'Map required fields: ' + ', '.join(required) + '.'})
    columns = {}
    selected = []
    for key, value in mapping.items():
        value = [value] if isinstance(value, str) else value
        if not isinstance(value, list) or any(not isinstance(v, str) or v not in batch.headers for v in value):
            raise ValidationError({'mapping': 'Unknown source column.'})
        columns[key] = value
        selected.extend(value)
    if len(selected) != len(set(selected)):
        raise ValidationError({'mapping': 'Map each source column once. Multiple columns may combine into one CRM field.'})
    owner = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True)).run_validation(default_owner)
    from .merge import OrganizationIndex, ORG_FIELDS, CONTACT_FIELDS, changes as find_changes
    live = list(Organization.objects.all())
    index, by_id = OrganizationIndex(live), {str(o.pk): o for o in live}
    by_reference = {normalize(r.external_id): r.organization for r in ExternalReference.objects.filter(source=batch.source).select_related('organization')}
    names = {'stage': dict(RelationshipStage.objects.values_list('pk', 'name')), 'lead': {u.pk: u.get_full_name() or u.username for u in User.objects.all()}}
    separate = set(separate)

    def find_org(text):
        text = text.strip()
        if text in by_id or normalize(text) in by_reference:
            return by_id.get(text) or by_reference[normalize(text)], ''
        org, kind, reason = index.find(text)
        if kind == 'exact':
            return org, ''
        if kind == 'possible':
            return org, f'Matched to {org.name} ({reason.lower()}).'
        return None, ''
    seen, seen_ids = set(), set()
    references = set(ImportedRecord.objects.filter(entity=batch.entity, source=batch.source).values_list('external_id', flat=True))
    if batch.entity == 'organizations':
        references |= set(ExternalReference.objects.filter(source=batch.source).values_list('external_id', flat=True))
    plan = []
    people = {}
    for user in User.objects.filter(is_active=True, approved=True, removed_at__isnull=True):
        for key in {normalize(user.email), normalize(user.get_full_name()), normalize(user.username)} - {''}:
            people.setdefault(key, []).append(user)
    for number, row in enumerate(batch.rows, 2):
        values = {key: ('\n' if key in {'notes', 'locations', 'next_steps'} else ' ').join(row[batch.headers.index(c)] for c in headers if row[batch.headers.index(c)]) for key, headers in columns.items()}
        legacy = {header: row[i] for i, header in enumerate(batch.headers) if header not in selected}
        errors, payload, kept = [], {}, {}
        source_id = values.get('source_id', '')
        row_owner = owner
        if len(source_id) > 200:
            errors.append('Source ID must be 200 characters or fewer.')
        if values.get('owner_email'):
            matches = list(User.objects.filter(email__iexact=values['owner_email'], is_active=True, approved=True))
            if len(matches) != 1:
                errors.append('Owner email is not one active approved employee.')
            else:
                row_owner = matches[0]
        org, notes, target, match = None, [], None, None
        if batch.entity != 'organizations':
            org, note = find_org(values.get('organization', ''))
            if not org:
                errors.append('Organization must match one existing name or ID. Import organizations first.')
            elif note:
                notes.append(note)
        duplicate = False
        if batch.entity == 'organizations':
            payload = {k: values[k] for k in ['name', 'website', 'subsegment', 'notes', 'record_type', 'segment', 'market', 'tier', 'instrument', 'project_site', 'next_step'] if k in values}
            if values.get('lead'):
                # A lead naming one CRM user is linked; anything else is kept as the source lead name.
                leads = people.get(normalize(values['lead']), [])
                if len(leads) == 1:
                    payload['lead'] = leads[0].pk
                else:
                    kept['legacy_lead'] = values['lead'][:200]
            if payload.get('website') and not re.match(r'^[a-z][a-z0-9+.-]*://', payload['website'], re.IGNORECASE) and re.match(r'^[\w-]+(\.[\w-]+)+(/\S*)?$', payload['website']):
                # Spreadsheets usually hold bare domains such as acme.com.
                payload['website'] = 'https://' + payload['website']
            if values.get('follow_up_date'):
                due = as_date(values['follow_up_date'])
                if due:
                    payload['follow_up_date'] = due
                else:
                    legacy[' / '.join(columns['follow_up_date'])] = values['follow_up_date']
            payload['owner'] = row_owner.pk
            if 'locations' in values:
                payload['locations'] = [v.strip() for v in re.split(r'[;\n]', values['locations']) if v.strip()]
            if values.get('stage'):
                stages = list(RelationshipStage.objects.filter(is_active=True))
                stage = next((s for s in stages if normalize(values['stage']) in {normalize(s.name), normalize(s.pk)}), None)
                if not stage:
                    errors.append('Unknown stage. Use N/A, Reached Out, Engaged, Not Interested, Qualified, Closed or On Hold.')
                else:
                    payload['stage'] = stage.pk
            # An existing organization is updated, not added again: source ID first, then name or website.
            found, kind, reason = (by_reference[normalize(source_id)], 'exact', 'Same source ID') if source_id and normalize(source_id) in by_reference else index.find(values.get('name', ''), payload.get('website', ''))
            if kind == 'ambiguous':
                errors.append('Name matches several organizations. Merge or rename them in the CRM first.')
            elif found:
                match = {'id': str(found.pk), 'name': found.name, 'possible': kind == 'possible', 'reason': reason, 'separate': number in separate}
                target = None if match['separate'] else found
            serializer = OrganizationSerializer(target, data=payload | {'legacy_fields': legacy}, partial=target is not None)
            key = str(target.pk) if target else normalize(values.get('name', ''))
        elif batch.entity == 'contacts':
            payload = {k: values[k] for k in ['name', 'job_title', 'email', 'phone', 'email_basis', 'email_verification', 'email_confidence', 'phone_basis', 'phone_verification', 'phone_confidence', 'location', 'notes'] if k in values}
            payload['organization'] = str(org.pk) if org else None
            payload['email'] = payload.get('email', '').lower()
            if 'email_basis' in payload and 'email_verification' not in payload:
                payload['email_verification'] = basis_status(payload['email_basis'])
            for field in ['email_verification', 'phone_verification', 'email_confidence', 'phone_confidence']:
                if field in payload:
                    payload[field] = payload[field].lower() or 'unknown'
            if org:
                people_here = Contact.objects.filter(organization=org)
                target = (people_here.filter(email__iexact=payload['email']) if payload['email'] else people_here.filter(name__iexact=payload.get('name', ''))).first()
                if target:
                    match = {'id': str(target.pk), 'name': target.name, 'possible': False, 'reason': '', 'separate': False}
            serializer = ContactSerializer(target, data=payload | {'legacy_fields': legacy}, partial=target is not None)
            key = (str(org.pk) if org else '', payload.get('email') or normalize(payload.get('name', '')))
        else:
            payload = {k: values[k] for k in ['activity_type', 'occurred_at', 'notes', 'direction', 'next_steps'] if k in values}
            payload['activity_type'] = payload.get('activity_type', '').lower()
            payload['direction'] = payload.get('direction', 'outbound').lower()
            if not re.search(r'(Z|[+-]\d{2}:?\d{2})$', payload.get('occurred_at', ''), re.IGNORECASE):
                errors.append('Activity dates must include time and timezone (e.g. 2026-11-13T14:00:00-06:00).')
            payload['request_id'] = '00000000-0000-0000-0000-000000000000'
            participant_ids = []
            for email in filter(None, re.split(r'[;,\s]+', values.get('participant_emails', ''))):
                contacts = list(Contact.objects.filter(organization=org, email__iexact=email, is_active=True)) if org else []
                if len(contacts) != 1:
                    errors.append(f'Participant email must match an active contact at the organization: {email}')
                else:
                    participant_ids.append(str(contacts[0].pk))
            payload['participants'] = participant_ids
            if values.get('contact_email'):
                contact = Contact.objects.filter(organization=org, email__iexact=values['contact_email'], is_active=True).first() if org else None
                if not contact:
                    errors.append('Primary contact email must match this organization.')
                else:
                    payload['contact'] = str(contact.pk)
            serializer = ActivitySerializer(data=payload | {'legacy_fields': legacy}, context={'view': SimpleNamespace(kwargs={'pk': str(org.pk) if org else ''})})
            key = (str(org.pk) if org else '', payload.get('activity_type'), payload.get('occurred_at'), payload.get('notes'))
            if org and serializer.is_valid():
                duplicate = Activity.objects.filter(organization=org, activity_type=payload['activity_type'], occurred_at=serializer.validated_data['occurred_at'], notes=payload['notes']).exists()
            payload['organization'] = str(org.pk) if org else None
        valid = serializer.is_valid()
        if not valid:
            # A matching existing contact is a duplicate, not a validation failure.
            details = dict(serializer.errors)
            if duplicate and batch.entity == 'contacts':
                details.pop('email', None)
                details.pop('non_field_errors', None)
            errors.extend(f'{field}: {str(messages)}' for field, messages in details.items())
        repeated = key in seen or bool(source_id and source_id in seen_ids)
        duplicate = duplicate or repeated or bool(target is None and source_id and source_id in references and batch.entity != 'organizations' and not match)
        payload.update(kept)
        payload['legacy_fields'] = legacy
        name = values.get('name') or (org.name if org else values.get('organization', ''))
        diff = {}
        if errors:
            action, messages = 'error', errors
        elif repeated:
            action, messages = 'skip', ['Repeated in this file; the first row is used.']
        elif target is not None:
            # Compare with the CRM's current values: fill blanks, update changes, never erase.
            diff, payload = find_changes(target, payload, ORG_FIELDS if batch.entity == 'organizations' else CONTACT_FIELDS, names)
            action, messages = ('update', notes) if diff else ('skip', notes + ['Already up to date.'])
        elif duplicate:
            action, messages = 'skip', ['Already in the CRM.']
        else:
            action, messages = 'create', notes
        plan.append({'row': number, 'name': name, 'website': payload.get('website', ''), 'owner': row_owner.pk, 'owner_name': row_owner.get_full_name() or row_owner.username, 'source_id': source_id, 'action': action, 'messages': messages, 'values': payload, 'unmapped_fields': legacy, 'match': match, 'changes': diff})
        seen.add(key)
        if source_id:
            seen_ids.add(source_id)
    return plan


def basis_status(basis):
    value = normalize(basis)
    if value == 'verified': return 'verified'
    if value.startswith('assumed'): return 'assumed'
    if 'scrap' in value: return 'scraped'
    return 'unknown'
