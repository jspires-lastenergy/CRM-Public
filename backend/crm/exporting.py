import io
import json
import re
from copy import copy
from datetime import date, datetime
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from rest_framework.views import APIView
from identity.permissions import capabilities
from .models import Organization, Contact, Activity, NextAction, StageHistory, ExternalReference, ReportAttachment, ReportDelivery, ImportBatch, EmailIntake, AuditEvent, SavedView, ImportedRecord, Opportunity, OpportunityEvent


CONTROLS = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f]')


def text(value):
    if value is None:
        return ''
    if hasattr(value, 'isoformat'):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    value = str(value)
    # Strip XML-invalid controls; force user content to text, never Excel formulas.
    return CONTROLS.sub('', value)


WRAP = Alignment(vertical='top', wrap_text=True)
HEADER_FONT, HEADER_FILL = Font(color='FBF8ED', bold=True), PatternFill('solid', fgColor='1F2942')


def styled(ws, value, wrap=False, header=False):
    """A plain value where possible; a styled cell for headers, dates, wrapped text, and text that must never become a formula."""
    is_date = isinstance(value, date)
    if not (header or wrap or is_date or (isinstance(value, str) and value.startswith('='))):
        return value
    cell = WriteOnlyCell(ws, value=value)
    number_format = ('yyyy-mm-dd hh:mm' if isinstance(value, datetime) and value.time() != datetime.min.time() else 'yyyy-mm-dd') if is_date and not header else None
    if isinstance(value, str) and not header:
        cell.data_type = 's'
    # Registering a style with the workbook hashes it each time; hundreds of thousands of cells share a few styles, so each is registered once.
    styles = ws.parent.__dict__.setdefault('_crm_cell_styles', {})
    key = (header, number_format, wrap and not header)
    if key in styles:
        cell._style = copy(styles[key])
        return cell
    if header:
        cell.font, cell.fill = HEADER_FONT, HEADER_FILL
    elif number_format:
        cell.number_format = number_format
    if wrap and not header:
        cell.alignment = WRAP
    styles[key] = copy(cell._style)
    return cell


def xlsx(content, filename):
    response = HttpResponse(content, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response['Cache-Control'] = 'private, no-store'
    return response


class ExportWorkbook(APIView):
    """The Commercial Workbook workbook, filled from the CRM (see legacy_export)."""
    @transaction.atomic
    def get(self, request):
        from .legacy_export import legacy_workbook
        stamp = timezone.localdate().strftime('%m.%d.%y')
        return xlsx(legacy_workbook(), f'Commercial Workbook ({stamp}).xlsx')


class ExportBackup(APIView):
    """Every CRM record this role can see, one table per sheet."""
    @transaction.atomic
    def get(self, request):
        # Streaming (write-only) workbook: the full backup runs to hundreds of thousands of cells.
        workbook = Workbook(write_only=True)

        def sheet(name, headers, rows):
            ws = workbook.create_sheet(name)
            # Local dates/times (no timezone) become real Excel dates; UTC timestamps stay ISO text as before.
            rows = [[value if isinstance(value, (int, float, bool)) or (isinstance(value, date) and getattr(value, 'tzinfo', None) is None) else text(value) for value in row] for row in rows]
            for i, header in enumerate(headers, 1):
                width = max([len(str(header))] + [len(str(r[i - 1] if r[i - 1] is not None else '').split('\n')[0]) for r in rows[:1000] if len(r) >= i])
                ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 14), 55)
            ws.freeze_panes = 'A2'
            ws.auto_filter.ref = f'A1:{get_column_letter(max(len(headers), 1))}{len(rows) + 1}'
            ws.append([styled(ws, header, header=True) for header in headers])
            # Very large backup sheets skip per-cell wrapping so the export stays fast.
            wrap = len(rows) <= 20000
            for row in rows:
                ws.append([styled(ws, value, wrap) for value in row])

        organizations = Organization.objects.select_related('owner', 'stage', 'lead').prefetch_related('support').order_by('name', 'id')
        contacts = Contact.objects.select_related('organization').order_by('organization__name', 'name', 'id')
        activities = Activity.objects.select_related('organization', 'author', 'contact', 'performed_by').prefetch_related('participants', 'internal_attendees').order_by('occurred_at', 'id')
        sheet('Read me', ['Item', 'Detail'], [
            ['Exported at (UTC)', timezone.now().replace(tzinfo=None)],
            ['Layout', 'A complete backup, one table per sheet. For the Commercial Workbook layout, use Download Excel.'],
            ['Ordering', 'Organizations/contacts alphabetically; activities chronologically; IDs preserve relationships.'],
            ['Contents', 'All CRM business records visible to this role. Personal saved views and import batches are limited to the requesting user.'],
            ['Attachments', 'Metadata and authenticated download paths only; binary files remain in CRM.'],
            ['Excluded', 'Passwords, sessions, tokens and operational secrets. No authorization credentials are exported.'],
            ['Legacy values', 'Unmapped source fields are retained in Legacy fields; original source rows are in Import rows for your batches.'],
        ])
        sheet('Organization details', ['Organization ID', 'Organization name', 'Record type', 'Lead', 'Support', 'Stage', 'Segment', 'Market', 'Tier', 'Instrument', 'Project site', 'Next step', 'Reply due', 'Notes', 'Website', 'Locations', 'Subsegment', 'Latitude', 'Longitude', 'Location', 'Source lead', 'Source support', 'Owner', 'Created UTC', 'Updated UTC', 'Version'],
              ([o.pk, o.name, o.record_type, (o.lead.get_full_name() or o.lead.username) if o.lead_id else '', '\n'.join(u.get_full_name() or u.username for u in o.support.all()), o.stage.name, o.segment, o.market, o.tier, o.instrument, o.project_site, o.next_step, o.follow_up_date, o.notes, o.website, '\n'.join(o.locations), o.subsegment, o.latitude, o.longitude, o.location_label, o.legacy_lead, o.legacy_support, o.owner.get_full_name() or o.owner.username, o.created_at, o.updated_at, o.version] for o in organizations))
        opportunities = Opportunity.objects.select_related('organization', 'stage', 'lead').prefetch_related('support').order_by('portfolio', 'organization__name', 'title', 'id')
        sheet('Opportunities', ['Record ID', 'Organization ID', 'Organization', 'Title', 'Portfolio', 'Stage', 'Lead', 'Support', 'Source lead', 'Source support', 'Record type', 'Segment', 'Market', 'Tier', 'Instrument', 'Project site', 'Next step', 'Follow-up date', 'Notes', 'Latitude', 'Longitude', 'Location', 'Source', 'External ID'], ([r.pk, r.organization_id, r.organization.name, r.title, r.get_portfolio_display(), r.stage.name, (r.lead.get_full_name() or r.lead.username) if r.lead_id else '', '\n'.join(u.get_full_name() or u.username for u in r.support.all()), r.legacy_lead, r.legacy_support, r.record_type, r.segment, r.market, r.tier, r.instrument, r.project_site, r.next_step, r.follow_up_date, r.notes, r.latitude, r.longitude, r.location_label, r.source, r.external_id] for r in opportunities))
        sheet('Record history', ['Record ID', 'Actor ID', 'Changes', 'Date UTC'], OpportunityEvent.objects.order_by('created_at', 'id').values_list('opportunity_id', 'actor_id', 'changes', 'created_at'))
        sheet('Contact provenance', ['Contact ID', 'Email basis', 'Email verification', 'Email confidence', 'Phone basis', 'Phone verification', 'Phone confidence'], contacts.values_list('pk', 'email_basis', 'email_verification', 'email_confidence', 'phone_basis', 'phone_verification', 'phone_confidence'))
        sheet('Activity record links', ['Activity ID', 'Record ID', 'Performer ID', 'Source performer', 'Date only', 'Milestone'], activities.values_list('pk', 'opportunity_id', 'performed_by_id', 'legacy_actor', 'date_only', 'milestone'))
        sheet('Contact details', ['Contact ID', 'Organization ID', 'Organization name', 'Name', 'Title', 'Email', 'Phone', 'Location', 'Notes', 'Active', 'Created UTC', 'Updated UTC', 'Version'], ([c.pk, c.organization_id, c.organization.name, c.name, c.job_title, c.email, c.phone, c.location, c.notes, c.is_active, c.created_at, c.updated_at, c.version] for c in contacts))
        sheet('Activity details', ['Activity ID', 'Related activity ID', 'Organization ID', 'Organization name', 'Type', 'Date UTC', 'Direction', 'Primary contact ID', 'External participants', 'Internal attendees', 'Notes', 'Next steps', 'Submitted by', 'Created UTC'], ([a.pk, a.related_activity_id, a.organization_id, a.organization.name, a.activity_type, a.occurred_at, a.direction, a.contact_id, '\n'.join(c.name for c in a.participants.all()), '\n'.join(u.get_full_name() or u.username for u in a.internal_attendees.all()), a.notes, a.next_steps, a.author.get_full_name() or a.author.username, a.created_at] for a in activities))
        sheet('Attached emails', ['Email ID', 'Activity ID', 'Subject', 'Sender', 'Date UTC'], EmailIntake.objects.filter(activity__isnull=False).order_by('occurred_at', 'id').values_list('id', 'activity_id', 'subject', 'sender', 'occurred_at'))
        sheet('Report participants', ['Activity ID', 'Contact ID', 'Contact name', 'Organization ID'], ([a.pk, c.pk, c.name, c.organization_id] for a in activities for c in a.participants.all()))
        sheet('Internal attendees', ['Activity ID', 'Employee ID', 'Employee'], ([a.pk, u.pk, u.get_full_name() or u.username] for a in activities for u in a.internal_attendees.all()))
        sheet('Follow-ups', ['Action ID', 'Activity ID', 'Organization ID', 'Organization', 'Contact ID', 'Action', 'Assigned to', 'Due date', 'Status', 'Completed UTC'], ([a.pk, a.activity_id, a.organization_id, a.organization.name, a.contact_id, a.title, a.assigned_to.get_full_name() or a.assigned_to.username, a.due_date, a.status, a.completed_at] for a in NextAction.objects.select_related('organization', 'assigned_to').order_by('due_date', 'id')))
        sheet('Stage history', ['Organization ID', 'Previous stage', 'Stage', 'Changed by', 'Date UTC'], ([h.organization_id, h.previous_stage.name if h.previous_stage_id else '', h.stage.name, h.actor.get_full_name() or h.actor.username, h.created_at] for h in StageHistory.objects.select_related('previous_stage', 'stage', 'actor').order_by('created_at', 'id')))
        sheet('Sources', ['Organization ID', 'Source', 'External ID', 'Batch ID', 'Row'], ExternalReference.objects.order_by('source', 'external_id').values_list('organization_id', 'source', 'external_id', 'batch_id', 'row_number'))
        sheet('Imported record links', ['Entity', 'Record ID', 'Source', 'External ID', 'Batch ID', 'Row'], ImportedRecord.objects.order_by('entity', 'source', 'external_id').values_list('entity', 'record_id', 'source', 'external_id', 'batch_id', 'row_number'))
        sheet('Attachments', ['Attachment ID', 'Activity ID', 'Filename', 'Bytes', 'Download path'], ([a.pk, a.activity_id, a.filename, a.size, f'/api/attachments/{a.pk}/'] for a in ReportAttachment.objects.filter(activity__isnull=False).defer('content').order_by('filename', 'id')))
        # Source-only columns; copies of columns the CRM stores or calculates are left out (original rows are in Import rows).
        from .tracker import source_only
        from .intake import visible_intake
        sheet('Legacy fields', ['Entity', 'Record ID', 'Source field', 'Value'], ([kind, obj.pk, k, v] for kind, records in [('Organization', organizations), ('Contact', contacts), ('Activity', activities), ('Opportunity', opportunities)] for obj in records for k, v in sorted(source_only(obj.legacy_fields).items())))
        sheet('Audit history', ['Event ID', 'Organization ID', 'Employee ID', 'Action', 'Changed fields', 'Date UTC'], AuditEvent.objects.order_by('created_at', 'id').values_list('id', 'organization_id', 'actor_id', 'action', 'changed_fields', 'created_at'))
        sheet('My saved views', ['Name', 'Filters'], SavedView.objects.filter(user=request.user).order_by('name').values_list('name', 'filters'))
        if 'organization.write' in capabilities(request.user):
            sheet('Email deliveries', ['Delivery ID', 'Activity ID', 'Employee ID', 'Email', 'Status', 'Attempts', 'Sent UTC', 'Transport', 'Sender Email', 'Provider Message ID'], ReportDelivery.objects.order_by('created_at', 'id').values_list('id', 'activity_id', 'recipient_id', 'email', 'status', 'attempts', 'sent_at', 'transport', 'sender_email', 'provider_message_id'))
            sheet('Email intake', ['Intake ID', 'Sender', 'Subject', 'Body', 'Date UTC', 'Status', 'Activity ID', 'Action ID'], visible_intake(request.user).order_by('occurred_at', 'id').values_list('id', 'sender', 'subject', 'body', 'occurred_at', 'status', 'activity_id', 'next_action_id'))
            batches = ImportBatch.objects.filter(created_by=request.user).order_by('created_at', 'id')
            sheet('My imports', ['Batch ID', 'Source', 'Entity', 'Filename', 'Status', 'Created records', 'Created UTC'], ([b.pk, b.source, b.entity, b.filename, b.status, b.result_count, b.created_at] for b in batches))
            sheet('Import rows', ['Batch ID', 'Worksheet', 'Row', 'Column', 'Value'], source_rows(batches))
        buffer = io.BytesIO()
        workbook.save(buffer)
        return xlsx(buffer.getvalue(), 'corporate-development-crm-backup.xlsx')


def source_rows(batches):
    for batch in batches:
        if batch.entity == 'commercial_workbook':
            for name, rows in batch.rows.items():
                for row in rows:
                    for header, value in row['raw'].items():
                        yield [batch.pk, name, row['row'], header, value]
        else:
            for i, row in enumerate(batch.rows):
                for j, header in enumerate(batch.headers):
                    yield [batch.pk, '', i + 2, header, row[j]]

