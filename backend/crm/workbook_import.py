"""Previewed, atomic commercial workbook migration. Source rows remain private."""
import hashlib
import io
import json
from collections import Counter, defaultdict
from datetime import datetime, date, time
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo
from django.conf import settings
from django.core.validators import validate_email
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from identity.models import User
from .models import Organization, Opportunity, OpportunityEvent, Contact, Activity, ImportedRecord, ImportBatch, ExternalReference, StageHistory, AuditEvent, RelationshipStage
from .importing import ImportPermission
from .import_tables import measured, MAX_BYTES, MAX_COLUMNS, MAX_SCAN_ROWS, MAX_ROWS, workbook_bytes, cell_text
from .feature_services import create_lock, require_object
from .legacy_imports import normalize, basis_status

TABLES = {'Deal Tracker': ['ID', 'Counterparty'], 'Contacts': ['Account ID', 'Name'], 'Activity Log': ['Account ID', 'Date']}
# The workbook's Channel values as CRM activity types; anything else is kept as a note.
CHANNELS = {'email': 'email', 'phone': 'call', 'call': 'call', 'meeting': 'meeting', 'video': 'meeting', 'in person': 'meeting', 'site visit': 'site_visit',
            'text': 'text', 'text message': 'text', 'sms': 'text', 'whatsapp': 'text', 'linkedin': 'linkedin', 'linkedin message': 'linkedin',
            'conference': 'conference', 'intro': 'intro', 'introduction': 'intro', 'prior record': 'prior_record'}
DEFAULT_STAGES = {'S0': 'unclassified', 'S1': 'engaged', **{f'S{i}': 'qualified' for i in range(2, 9)}, 'S9': 'closed', 'Lost': 'not-interested', 'Hold': 'on-hold'}


def read_commercial_workbook(data):
    workbook_bytes(data)
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    tables = {}
    try:
        for name, required in TABLES.items():
            if name not in book.sheetnames:
                raise ValidationError(f'Missing worksheet: {name}. Use the Commercial Workbook format or import worksheets separately.')
            sheet = measured(book[name])
            if sheet.max_row > MAX_SCAN_ROWS or sheet.max_column > MAX_COLUMNS or sheet.max_row * sheet.max_column > 1000000:
                raise ValidationError(f'{name} exceeds the bounded worksheet scan limits.')
            header_row, headers = None, None
            for number, values in enumerate(sheet.iter_rows(max_row=min(50, sheet.max_row), values_only=True), 1):
                texts = [cell_text(v) for v in values]
                if all(r in texts for r in required):
                    header_row, headers = number, texts
                    break
            if headers is None or len([h for h in headers if h]) != len(set(h for h in headers if h)):
                raise ValidationError(f'Could not find unique column headers for {name}.')
            records = []
            for number, values in enumerate(sheet.iter_rows(min_row=header_row+1, values_only=True), header_row+1):
                raw = {header: cell_text(values[i]) for i, header in enumerate(headers) if header}
                # Ignore empty template/helper rows, not business records.
                if not raw.get(required[0]):
                    continue
                if any(len(v) > 10000 or '\x00' in v for v in raw.values()):
                    raise ValidationError(f'{name} row {number} contains an oversized cell or null character.')
                records.append({'sheet': name, 'row': number, 'raw': raw})
                if len(records) > MAX_ROWS:
                    raise ValidationError(f'{name} exceeds 10,000 data records.')
            tables[name] = records
    finally:
        book.close()
    if not tables['Deal Tracker']:
        raise ValidationError('Deal Tracker has no records.')
    return tables


def options(rows):
    stages = sorted({r['raw'].get('Stage', '') for r in rows['Deal Tracker']})
    owners = sorted({r['raw'].get(key, '') for sheet, key in [('Deal Tracker', 'Lead'), ('Deal Tracker', 'Support'), ('Activity Log', 'Owner')] for r in rows[sheet]} - {''})
    people = list(User.objects.filter(is_active=True, approved=True))
    active_stages = list(RelationshipStage.objects.filter(is_active=True))
    stage_mapping = {}
    for label in stages:
        exact = next((s.pk for s in active_stages if normalize(label) in {normalize(s.pk), normalize(s.name)}), None)
        stage_mapping[label] = exact or DEFAULT_STAGES.get(label, 'unclassified')
    owner_mapping = {}
    # Names an administrator linked to an account (Manage Access → Workbook Names) map to that account.
    from .models import WorkbookNameLink
    linked = {normalize(link.name): link.user_id for link in WorkbookNameLink.objects.filter(unlinked_at__isnull=True, user__is_active=True, user__approved=True)}
    for label in owners:
        matches = [p.pk for p in people if normalize(label) in {normalize(p.get_full_name()), normalize(p.username), normalize(p.email)}]
        owner_mapping[label] = linked.get(normalize(label)) or (matches[0] if len(matches) == 1 else None)
    return {'stage_mapping': stage_mapping, 'owner_mapping': owner_mapping}


def source_key(kind, raw, keys):
    text = json.dumps([kind, *[normalize(raw.get(k, '')) for k in keys]], ensure_ascii=False)
    return kind + ':' + hashlib.sha256(text.encode()).hexdigest()


def plan_workbook(batch, config):
    defaults = options(batch.rows)
    if not isinstance(config, dict) or set(config) - {'separate'} != {'stage_mapping', 'owner_mapping'}:
        raise ValidationError('Supply stage_mapping and owner_mapping.')
    stages, owners = config['stage_mapping'], config['owner_mapping']
    separate = config.get('separate') or []
    if not isinstance(separate, list) or any(not isinstance(v, str) for v in separate):
        raise ValidationError('separate must list Deal Tracker IDs.')
    separate = set(separate)
    valid_stages = set(RelationshipStage.objects.filter(is_active=True).values_list('pk', flat=True))
    valid_users = set(User.objects.filter(is_active=True, approved=True).values_list('pk', flat=True))
    if not isinstance(stages, dict) or set(stages) != set(defaults['stage_mapping']) or any(not isinstance(v, str) or v not in valid_stages for v in stages.values()):
        raise ValidationError('Map every source stage to a current CRM stage.')
    if not isinstance(owners, dict) or set(owners) != set(defaults['owner_mapping']) or any(v is not None and (type(v) is not int or v not in valid_users) for v in owners.values()):
        raise ValidationError('Map owners to active approved employees, or leave them unassigned.')
    from .merge import OrganizationIndex, ORG_FIELDS, CONTACT_FIELDS, changes as find_changes
    from .promote import JOINED, join
    from .tracker import source_only
    index = OrganizationIndex(Organization.objects.all())
    names = {'stage': dict(RelationshipStage.objects.values_list('pk', 'name')), 'lead': {u.pk: u.get_full_name() or u.username for u in User.objects.all()}}
    existing_orgs, new_orgs, match_info, org_rows = {}, {}, {}, defaultdict(list)
    existing_opps = {o.external_id: o for o in Opportunity.objects.filter(source=batch.source).select_related('organization')}
    existing_refs = {(r.entity, r.external_id): str(r.record_id) for r in ImportedRecord.objects.filter(source=batch.source)}
    known_contacts, contacts_by_name = {}, {}
    contact_records = {}
    for contact in Contact.objects.all():
        key = (str(contact.organization_id), contact.email.lower() if contact.email else normalize(contact.name))
        known_contacts.setdefault(key, str(contact.pk))
        contacts_by_name.setdefault((str(contact.organization_id), normalize(contact.name)), str(contact.pk))
        contact_records[str(contact.pk)] = contact
    plan = {'organizations': [], 'opportunities': [], 'contacts': [], 'activities': [], 'errors': [], 'warnings': []}
    org_ids, opp_ids, contact_ids = {}, {}, {}

    def warn(row, message):
        plan['warnings'].append({'sheet': row['sheet'], 'row': row['row'], 'message': message})

    def error(row, message):
        plan['errors'].append({'sheet': row['sheet'], 'row': row['row'], 'message': message})

    for row in batch.rows['Deal Tracker']:
        raw = row['raw']; key, company = raw.get('ID', ''), raw.get('Counterparty', '')
        if key in opp_ids or not company or len(company) > 200 or len(key) > 200:
            error(row, 'Account IDs must be unique; counterparty names are required and limited to 200 characters.')
            continue
        existing = existing_opps.get(key)
        normalized = normalize(company)
        if existing:
            org_id, opp_id, action = str(existing.organization_id), str(existing.pk), 'skip'
            existing_orgs.setdefault(org_id, existing.organization)
            if normalize(existing.organization.name) != normalized:
                warn(row, 'Source company differs from the existing record; the existing organization name is kept.')
        else:
            org_id = org_ids.get(normalized)
            if not org_id:
                # Exact name first; a near match (similar name) is used unless the reviewer marks it separate.
                org, kind, reason = index.find(company)
                if kind == 'ambiguous':
                    error(row, 'Counterparty name matches several organizations. Resolve that ambiguity first.')
                    continue
                if org and kind == 'possible':
                    match_info[str(org.pk) if key not in separate else str(uuid5(batch.pk, 'organization:' + normalized))] = {
                        'id': str(org.pk), 'name': org.name, 'possible': True, 'reason': reason, 'separate': key in separate, 'key': key, 'source': company}
                    org = None if key in separate else org
                org_id = str(org.pk) if org else str(uuid5(batch.pk, 'organization:' + normalized))
                org_ids[normalized] = org_id
                if org:
                    existing_orgs.setdefault(org_id, org)
                else:
                    new_orgs[org_id] = (company, key)
            opp_id, action = str(uuid5(batch.pk, 'opportunity:' + key)), 'create'
        opp_ids[key] = {'id': opp_id, 'organization': org_id}
        portfolio = {'offtake': 'key_accounts', 'partnership': 'channel_partnerships'}.get(raw.get('Record Type', '').lower(), 'unclassified')
        lead_label, support_label = raw.get('Lead', ''), raw.get('Support', '')
        site = raw.get('Project / Site', '')
        follow_up = None
        if raw.get('Reply Due'):
            try:
                follow_up = date.fromisoformat(raw['Reply Due'][:10]).isoformat()
            except ValueError:
                warn(row, 'Reply Due is not a usable date; its original value is retained.')
        fields = {'title': (site if site and site.upper() != 'TBD' else company + ' Opportunity')[:240], 'portfolio': portfolio,
            'stage': stages[raw.get('Stage', '')], 'lead': owners.get(lead_label), 'support': [owners[support_label]] if owners.get(support_label) else [],
            'legacy_lead': lead_label[:200], 'legacy_support': support_label[:500], 'record_type': raw.get('Record Type', '')[:100],
            'project_site': site[:4000], 'segment': raw.get('Segment', '')[:200], 'market': raw.get('Market', '')[:200],
            'tier': raw.get('Tier', '')[:60], 'instrument': raw.get('Instrument', '')[:100], 'next_step': raw.get('Next Step', '')[:5000],
            'follow_up_date': follow_up, 'notes': raw.get('Notes & Key Blocker', ''), 'legacy_fields': raw}
        plan['opportunities'].append({'id': opp_id, 'organization': org_id, 'external_id': key, 'row': row['row'], 'name': company, 'action': action, 'values': fields})
        org_rows[org_id].append((row, fields))

    # One entry per organization: new ones are created; existing ones are compared with the CRM's current values.
    for org_id, entries in org_rows.items():
        first = lambda field: next((f[field] for _, f in entries if f.get(field)), '')
        incoming = {field: first(field) for field in ['record_type', 'segment', 'market', 'tier', 'instrument', 'legacy_lead']}
        if any(f['lead'] for _, f in entries):
            incoming['legacy_lead'] = ''
        incoming.update({field: join([f[field] for _, f in entries], limit) for field, limit in JOINED.items()})
        incoming['lead'] = next((f['lead'] for _, f in entries if f['lead']), None)
        dates = [f['follow_up_date'] for _, f in entries if f['follow_up_date']]
        incoming['follow_up_date'] = min(dates) if dates else None
        incoming['stage'] = next((f['stage'] for r, f in entries if r['raw'].get('Stage')), None)
        legacy = {}
        for _, f in entries:
            for name, value in source_only(f['legacy_fields']).items():
                legacy.setdefault(name, value)
        incoming['legacy_fields'] = legacy
        if org_id in new_orgs:
            plan['organizations'].append({'id': org_id, 'name': new_orgs[org_id][0], 'tracker_id': new_orgs[org_id][1], 'action': 'create', 'match': match_info.get(org_id), 'changes': {}})
        else:
            org = existing_orgs[org_id]
            diff, values = find_changes(org, incoming, ORG_FIELDS, names)
            plan['organizations'].append({'id': org_id, 'name': org.name, 'action': 'update' if diff else 'skip', 'match': match_info.get(org_id), 'changes': diff, 'values': values})

    for row in batch.rows['Contacts']:
        raw = row['raw']; account = opp_ids.get(raw.get('Account ID', ''))
        if not account or not raw.get('Name'):
            error(row, 'Contact needs a name and an Account ID from Deal Tracker.')
            continue
        email = raw.get('Email', '').strip().lower()
        if email:
            try:
                validate_email(email)
                if len(email) > 254: raise DjangoValidationError('Too long')
            except DjangoValidationError:
                email = ''
                warn(row, 'Email is not valid; original retained in source fields, not used for sending.')
        contact_key = (account['organization'], email or normalize(raw['Name']))
        external_id = source_key('contact', raw, ['Account ID', 'Name', 'Email'])
        existing_id = existing_refs.get(('contacts', external_id)) or known_contacts.get(contact_key)
        record_id = existing_id or contact_ids.get(contact_key) or str(uuid5(batch.pk, external_id))
        repeated = contact_key in contact_ids
        action = 'skip' if existing_id or repeated else 'create'
        contact_ids[contact_key] = record_id
        contacts_by_name.setdefault((account['organization'], normalize(raw['Name'])), record_id)
        confidence = raw.get('Confidence', '').lower()
        fields = {'name': raw['Name'][:200], 'job_title': raw.get('Title', '')[:200], 'location': raw.get('Location', '')[:300], 'phone': raw.get('Phone', '')[:60],
                  'email': email, 'email_basis': raw.get('Email Basis', '')[:100], 'email_verification': basis_status(raw.get('Email Basis', '')) if email else 'unknown',
                  'email_confidence': confidence if confidence in {'low', 'medium', 'high'} else 'unknown', 'notes': raw.get('Notes', ''), 'legacy_fields': raw}
        if len(raw['Name']) > 200 or len(raw.get('Title', '')) > 200 or len(raw.get('Location', '')) > 300:
            warn(row, 'A display field exceeds its limit; the complete original text is retained in source fields.')
        diff = {}
        if repeated:
            warn(row, 'Contact repeated in this workbook; the first row is used.')
        elif existing_id and existing_id in contact_records:
            # An existing contact is updated from the file: blanks filled, changes applied, nothing erased.
            compare = {**fields, 'legacy_fields': source_only(raw)}
            compare.pop('email_verification')
            diff, changed = find_changes(contact_records[existing_id], compare, CONTACT_FIELDS)
            action, fields = ('update', changed) if diff else ('skip', fields)
        plan['contacts'].append({'id': record_id, 'organization': account['organization'], 'external_id': external_id,
                                 'row': row['row'], 'name': raw['Name'], 'action': action, 'values': fields, 'changes': diff})

    zone = ZoneInfo(settings.BUSINESS_TIME_ZONE)
    logged = {(str(org), when.astimezone(zone).date().isoformat(), kind, normalize(notes)): str(pk)
              for pk, org, when, kind, notes in Activity.objects.values_list('pk', 'organization_id', 'occurred_at', 'activity_type', 'notes')}
    for row in batch.rows['Activity Log']:
        raw = row['raw']; account = opp_ids.get(raw.get('Account ID', ''))
        if not account:
            error(row, 'Activity Account ID must match Deal Tracker.')
            continue
        try:
            value = datetime.fromisoformat(raw.get('Date', ''))
            value = value.replace(tzinfo=ZoneInfo(settings.BUSINESS_TIME_ZONE)) if value.tzinfo is None else value
            if value > timezone.now(): raise ValueError
        except ValueError:
            error(row, 'Activity date must be a valid date at or before today.')
            continue
        external_id = source_key('activity', raw, ['Date', 'Account ID', 'Owner', 'Contact', 'Channel', 'Milestone', 'Summary / Outcome', 'Next Step Agreed'])
        existing_id = existing_refs.get(('activities', external_id))
        person = raw.get('Contact', '')
        contact_id = contact_ids.get((account['organization'], person.lower())) or known_contacts.get((account['organization'], person.lower())) or contacts_by_name.get((account['organization'], normalize(person)))
        channel = raw.get('Channel', '')
        kind = CHANNELS.get(channel.lower(), 'note')
        fields = {'occurred_at': value.isoformat(), 'date_only': value.time().replace(tzinfo=None) == time.min,
                  'activity_type': kind, 'opportunity': account['id'], 'contact': contact_id,
                  'performed_by': owners.get(raw.get('Owner', '')), 'legacy_actor': raw.get('Owner', '')[:200] or 'Unassigned (Imported)',
                  'milestone': raw.get('Milestone', '')[:100], 'notes': raw.get('Summary / Outcome') or f'{channel or "Activity"} — {raw.get("Milestone") or "Recorded"} (Imported Activity)',
                  'next_steps': raw.get('Next Step Agreed', ''), 'legacy_fields': raw}
        same = (account['organization'], value.astimezone(ZoneInfo(settings.BUSINESS_TIME_ZONE)).date().isoformat(), kind, normalize(fields['notes']))
        existing_id = existing_id or logged.get(same)
        plan['activities'].append({'id': existing_id or str(uuid5(batch.pk, external_id)), 'organization': account['organization'],
                                  'external_id': external_id, 'row': row['row'], 'name': raw.get('Counterparty', ''),
                                  'action': 'skip' if existing_id else 'create', 'values': fields})
        logged.setdefault(same, existing_id or str(uuid5(batch.pk, external_id)))
        existing_refs[('activities', external_id)] = existing_id or str(uuid5(batch.pk, external_id))
    return plan


def summary(batch, page=1, kind='opportunities'):
    plan = batch.plan if isinstance(batch.plan, dict) else {}
    counts = {key: dict(Counter(r['action'] for r in plan.get(key, []))) for key in ['organizations', 'opportunities', 'contacts', 'activities']}
    records = plan.get(kind, [])
    return {'id': str(batch.pk), 'source': batch.source, 'filename': batch.filename, 'status': batch.status,
            'counts': counts, 'portfolios': dict(Counter(r['values']['portfolio'] for r in plan.get('opportunities', []))),
            'mapping': batch.mapping, 'errors': plan.get('errors', [])[:100], 'error_count': len(plan.get('errors', [])),
            'warnings': plan.get('warnings', [])[:100], 'warning_count': len(plan.get('warnings', [])),
            'kind': kind, 'page': page, 'count': len(records),
            'records': records[(page-1)*50:page*50], 'result_count': batch.result_count,
            'possible_matches': [{'name': r['match'].get('source') or r['name'], 'match': r['match']} for r in plan.get('organizations', []) if (r.get('match') or {}).get('possible')],
            'source_counts': {key: len(value) for key, value in batch.rows.items()}}


class UploadConflict(APIException):
    status_code = 409
    default_detail = 'Another employee already uploaded this source.'


def create_workbook_batch(user, source, filename, data):
    fingerprint = hashlib.sha256(data).hexdigest()
    existing = ImportBatch.objects.filter(source=source, fingerprint=fingerprint, entity='commercial_workbook').first()
    if existing:
        if existing.created_by_id != user.pk:
            raise UploadConflict()
        return existing, False
    try:
        rows = read_commercial_workbook(data)
    except ValidationError:
        raise
    except Exception:
        raise ValidationError('Could not read the workbook. Use a valid XLSX with saved formula values.') from None
    return ImportBatch.objects.create(source=source, fingerprint=fingerprint, entity='commercial_workbook',
        filename=filename[:200], rows=rows, mapping=options(rows), created_by=user), True


class WorkbookInspect(APIView):
    permission_classes = [ImportPermission]

    def post(self, request):
        source = serializers.CharField(max_length=100).run_validation(request.data.get('source', ''))
        upload = request.FILES.get('file')
        if not upload or not upload.name.lower().endswith('.xlsx'):
            raise ValidationError('Choose the Commercial Workbook XLSX file.')
        data = upload.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or not data:
            raise ValidationError('Use a workbook no larger than 10 MB.')
        batch, created = create_workbook_batch(request.user, source, upload.name, data)
        return Response(summary(batch), status=201 if created else 200)


class WorkbookDetail(APIView):
    permission_classes = [ImportPermission]

    def get(self, request, pk):
        batch = get_object_or_404(ImportBatch, pk=pk, created_by=request.user, entity='commercial_workbook')
        page = serializers.IntegerField(min_value=1).run_validation(request.query_params.get('page', 1))
        kind = serializers.ChoiceField(choices=['organizations', 'opportunities', 'contacts', 'activities']).run_validation(request.query_params.get('kind', 'opportunities'))
        return Response(summary(batch, page, kind))


class WorkbookPreview(APIView):
    permission_classes = [ImportPermission]

    @transaction.atomic
    def post(self, request, pk):
        require_object(request)
        batch = get_object_or_404(ImportBatch.objects.select_for_update(), pk=pk, created_by=request.user, entity='commercial_workbook')
        if batch.status == 'committed': return Response({'detail': 'This workbook is already committed.'}, status=409)
        batch.plan = plan_workbook(batch, request.data.get('mapping'))
        batch.mapping, batch.status = request.data['mapping'], 'previewed'
        batch.save()
        return Response(summary(batch))


class WorkbookCommit(APIView):
    permission_classes = [ImportPermission]

    @transaction.atomic
    def post(self, request, pk):
        batch = get_object_or_404(ImportBatch.objects.select_for_update(), pk=pk, created_by=request.user, entity='commercial_workbook')
        if batch.status == 'committed': return Response(summary(batch))
        if batch.status != 'previewed': raise ValidationError('Preview this workbook first.')
        create_lock()
        existing_org_ids = {r['organization'] for r in batch.plan.get('opportunities', [])}
        list(Organization.objects.filter(pk__in=existing_org_ids).order_by('pk').select_for_update())
        current = plan_workbook(batch, batch.mapping)
        if current != batch.plan: return Response({'detail': 'Records or owners changed. Preview again before committing.'}, status=409)
        if current['errors']: raise ValidationError('Resolve all import errors before committing.')
        # New organizations keep the workbook's Deal Tracker ID unless another organization already has it.
        from .tracker import id_allocator
        taken, fresh = set(Organization.all_objects.exclude(tracker_id='').values_list('tracker_id', flat=True)), id_allocator()
        created_orgs = []
        for r in current['organizations']:
            if r['action'] == 'create':
                tracker_id = r.get('tracker_id') or ''
                while not tracker_id or tracker_id in taken or len(tracker_id) > 40:
                    tracker_id = next(fresh)
                taken.add(tracker_id)
                created_orgs.append(Organization(id=r['id'], name=r['name'], tracker_id=tracker_id, owner=request.user, created_by=request.user, updated_by=request.user))
        Organization.objects.bulk_create(created_orgs, batch_size=500)
        StageHistory.objects.bulk_create([StageHistory(organization=o, stage_id=o.stage_id, actor=request.user) for o in created_orgs], batch_size=500)
        created_opps, links, events, references, audits = [], [], [], [], []
        existing_reference_ids = set(ExternalReference.objects.filter(source=batch.source).values_list('external_id', flat=True))
        for row in current['opportunities']:
            if row['action'] != 'create': continue
            values = dict(row['values']); supporters = values.pop('support'); lead = values.pop('lead'); stage = values.pop('stage')
            created_opps.append(Opportunity(id=row['id'], organization_id=row['organization'], source=batch.source, external_id=row['external_id'],
                lead_id=lead, stage_id=stage, created_by=request.user, updated_by=request.user, **values))
            links.extend(Opportunity.support.through(opportunity_id=row['id'], user_id=user) for user in supporters)
            events.append(OpportunityEvent(opportunity_id=row['id'], actor=request.user, changes={'imported': {'source': batch.source, 'portfolio': values['portfolio']}}))
            if row['external_id'] not in existing_reference_ids:
                references.append(ExternalReference(organization_id=row['organization'], source=batch.source, external_id=row['external_id'], batch=batch, row_number=row['row']))
        Opportunity.objects.bulk_create(created_opps, batch_size=500)
        Opportunity.support.through.objects.bulk_create(links, batch_size=500)
        # Organizations are the tracked record: fill their blank Deal Tracker fields from the imported rows.
        # Stage is taken only for organizations this import created, so existing stages are never overwritten.
        from .promote import promote
        new_org_ids = {str(o.pk) for o in created_orgs}
        imported = {}
        for item in Opportunity.objects.filter(pk__in=[o.pk for o in created_opps]).order_by('created_at', 'id').prefetch_related('support'):
            imported.setdefault(item.organization_id, []).append(item)
        support_links = []
        for organization in Organization.objects.select_for_update().filter(pk__in=list(imported)):
            if str(organization.pk) in new_org_ids:
                support = promote(organization, imported[organization.pk], take_stage=True)
                organization.save()
            else:
                support = {user.pk for item in imported[organization.pk] for user in item.support.all()}
            support_links.extend(Organization.support.through(organization_id=organization.pk, user_id=user) for user in support)
        # One insert for every new Support link; links that already exist are left as they are, as support.add() does.
        Organization.support.through.objects.bulk_create(support_links, ignore_conflicts=True, batch_size=500)
        from .merge import apply
        updated = 0
        for kind, model in (('organizations', Organization), ('contacts', Contact)):
            # Lock and load every record this import updates in one query, rather than one per row.
            records = model.objects.select_for_update().in_bulk([row['id'] for row in current[kind] if row['action'] == 'update'])
            for row in current[kind]:
                if row['action'] != 'update':
                    continue
                record = records[UUID(row['id'])]
                fields = apply(record, row['values'], request.user)
                organization_id = record.pk if kind == 'organizations' else record.organization_id
                if 'stage_id' in fields:
                    StageHistory.objects.create(organization_id=organization_id, stage_id=row['values']['stage_id'], actor=request.user)
                audits.append(AuditEvent(actor=request.user, organization_id=organization_id, action=kind + '.import_updated', changed_fields=','.join(sorted(fields))))
                updated += 1
        OpportunityEvent.objects.bulk_create(events, batch_size=500)
        ExternalReference.objects.bulk_create(references, batch_size=500)
        created_contacts = [Contact(id=r['id'], organization_id=r['organization'], created_by=request.user, updated_by=request.user, **r['values']) for r in current['contacts'] if r['action'] == 'create']
        Contact.objects.bulk_create(created_contacts, batch_size=500)
        activities, participants = [], []
        for row in current['activities']:
            if row['action'] != 'create': continue
            values = dict(row['values']); opp, person, actor = values.pop('opportunity'), values.pop('contact'), values.pop('performed_by')
            activities.append(Activity(id=row['id'], organization_id=row['organization'], opportunity_id=opp, contact_id=person, performed_by_id=actor,
                author=request.user, request_id=uuid5(UUID(row['id']), 'activity-request'), **values))
            if person: participants.append(Activity.participants.through(activity_id=row['id'], contact_id=person))
        Activity.objects.bulk_create(activities, batch_size=500)
        Activity.participants.through.objects.bulk_create(participants, batch_size=500)
        provenance = []
        for kind in ['opportunities', 'contacts', 'activities']:
            for row in current[kind]:
                if row['action'] == 'create':
                    provenance.append(ImportedRecord(entity=kind, record_id=row['id'], source=batch.source, external_id=row['external_id'], batch=batch, row_number=row['row']))
                    audits.append(AuditEvent(actor=request.user, organization_id=row['organization'], action=kind + '.imported', changed_fields='source,legacy_fields'))
        ImportedRecord.objects.bulk_create(provenance, batch_size=500)
        AuditEvent.objects.bulk_create(audits, batch_size=500)
        batch.result_count = len(created_orgs) + len(created_opps) + len(created_contacts) + len(activities) + updated
        batch.status, batch.committed_at = 'committed', timezone.now()
        batch.save()
        # Names in the workbook that match an account exactly are linked once the import is saved.
        from .name_links import auto_link_on_sign_in
        transaction.on_commit(lambda: auto_link_on_sign_in(None, request, request.user))
        return Response(summary(batch))
