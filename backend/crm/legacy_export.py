"""The Excel export in the team's Commercial Workbook layout.

workbook_template/commercial-workbook.xlsx is that workbook with its data removed:
the same tabs, styles, widths, header blocks, Dashboard, Lists, conditional formats and defined names. The CRM's
records fill the data rows; each row takes the first data row's styling and formulas, so Excel calculates the
Counterparty, First Touch, Outreach Level, Dashboard and other formula cells exactly as the workbook does. Formula
ranges, dropdowns and conditional formats are sized to the exported rows plus spare rows for new entries.
"""
import io
import re
from copy import copy
from pathlib import Path
from zoneinfo import ZoneInfo
from django.conf import settings
from django.db.models import Prefetch
from openpyxl import load_workbook
from openpyxl.formatting.formatting import ConditionalFormattingList
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import PatternFill
from openpyxl.formula.tokenizer import Token
from openpyxl.formula.translate import Translator
from openpyxl.worksheet.datavalidation import DataValidation
from .models import Activity, Contact, ExternalReference, ImportedRecord, Opportunity, WorkbookNameLink

TEMPLATE = Path(__file__).parent / 'workbook_template' / 'commercial-workbook.xlsx'
SPARE_ROWS = 200
CONTROLS = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f]')
# Each sheet's first data row.
LAYOUT = {'Activity Log': 9, 'Deal Tracker': 10, 'Contacts': 10}
# The workbook's dropdowns (Excel's newer format, which openpyxl cannot keep, so they are rebuilt here).
DROPDOWNS = {
    'Activity Log': [('F', 'Lists!$C$10:$C$14'), ('H', 'Lists!$O$10:$O$17'), ('I', 'Lists!$C$32:$C$38')],
    'Deal Tracker': [('J', 'Lists!$C$10:$C$14'), ('K', 'Lists!$C$10:$C$14'), ('L', 'Lists!$C$18:$C$29'), ('M', 'Lists!$G$10:$G$15'),
                     ('F', 'Lists!$I$10:$I$13'), ('G', 'Lists!$K$10:$K$25'), ('I', 'Lists!$M$10:$M$12')],
    'Contacts': [('I', 'Lists!$G$22:$G$28'), ('L', 'Lists!$I$22:$I$25'), ('M', 'Lists!$K$42:$K$44')],
}
# The team's yellow flags, applied by hand in the workbook: an unassigned Lead or Support ("Other"), and a logged activity with no contact.
YELLOW = lambda: PatternFill('solid', fgColor='FFFFFF00', bgColor='FFFFFF00')
HIGHLIGHTS = {
    'Deal Tracker': [('JK', lambda: CellIsRule(operator='equal', formula=['"Other"'], fill=YELLOW()))],
    'Activity Log': [('G', lambda: FormulaRule(formula=['AND($D9<>"",$G9="")'], fill=YELLOW()))],
}
# Channel names as the workbook's Lists sheet writes them, where they differ from the CRM's labels.
WORKBOOK_CHANNELS = {'text': 'Text', 'prior_record': 'Prior record'}
SHEET_RANGE = re.compile(r"('(Activity Log|Deal Tracker|Contacts)'!\$[A-Z]{1,3}\$\d+:\$[A-Z]{1,3}\$)(\d+)")
# Only the columns the export writes: whole related organizations (notes, source fields) are not loaded for every contact and activity.
PEOPLE = [f'{relation}__{field}' for relation in ('author', 'performed_by') for field in ('first_name', 'last_name', 'username')]
CONTACT_COLUMNS = ['id', 'created_at', 'name', 'job_title', 'location', 'email', 'email_basis', 'email_confidence', 'notes', 'legacy_fields',
                   'organization', 'organization__tracker_id']
ACTIVITY_COLUMNS = ['id', 'created_at', 'occurred_at', 'date_only', 'activity_type', 'milestone', 'notes', 'next_steps', 'legacy_actor', 'legacy_fields',
                    'organization', 'organization__tracker_id', 'author', 'performed_by', *PEOPLE, 'contact', 'contact__name', 'contact__email']


def clean(value):
    return CONTROLS.sub('', value) if isinstance(value, str) else value


def put(cell, value):
    if value in (None, ''):
        return
    cell.value = clean(value)
    if isinstance(cell.value, str) and cell.data_type == 'f':
        cell.data_type = 's'  # User text is never an Excel formula.


def extend(formula, ends):
    """Make a formula's whole-column ranges reach the last exported row of the sheet they refer to."""
    return SHEET_RANGE.sub(lambda m: m.group(1) + str(ends[m.group(2)]), formula)


def row_shifter(formula, origin):
    """Translator(formula, origin).translate_formula(dest) for destinations further down the same column, as a function of the row offset.

    Gives exactly openpyxl's result, but parses each reference once: references that no row offset changes
    (absolute ranges such as 'Deal Tracker'!$C$10:$C$1306, named ranges such as AsOfDate) are kept as text, and
    only relative references (C10) are translated for each row.
    """
    translator = Translator(formula, origin=origin)
    tokens = translator.get_tokens()
    if not tokens or tokens[0].type == Token.LITERAL:
        fixed = translator.translate_formula()
        return lambda offset: fixed
    parts = []  # Alternating constant text and relative references, as (text, is_relative).
    for token in tokens:
        relative = token.type == Token.OPERAND and token.subtype == Token.RANGE and Translator.translate_range(token.value, 1, 0) != token.value
        if not relative and parts and not parts[-1][1]:
            parts[-1] = (parts[-1][0] + token.value, False)
        else:
            parts.append((token.value, relative))
    return lambda offset: '=' + ''.join(Translator.translate_range(text, offset, 0) if relative else text for text, relative in parts)


def fill(ws, rows, ends):
    """Write rows ({column letter: value}) from the first data row, copying its styles and formulas to every row."""
    first = LAYOUT[ws.title]
    pattern = [(cell.column, cell.column_letter, copy(cell._style), cell.value if cell.data_type == 'f' else None) for cell in ws[first]]
    height = ws.row_dimensions[first].height
    formulas = {letter: row_shifter(extend(formula, ends), f'{letter}{first}') for _, letter, _, formula in pattern if formula}
    for offset in range(len(rows) + SPARE_ROWS):
        number = first + offset
        values = rows[offset] if offset < len(rows) else {}
        for column, letter, style, _ in pattern:
            cell = ws.cell(number, column)
            cell._style = copy(style)
            if letter in formulas:
                cell.value = formulas[letter](offset)
            else:
                put(cell, values.get(letter))
        ws.row_dimensions[number].height = height


def size(ws, ends):
    first = LAYOUT[ws.title]
    end = ends[ws.title]
    old = ws.conditional_formatting
    ws.conditional_formatting = ConditionalFormattingList()
    for rule_range in old:
        cells = ' '.join(re.sub(r'(\d+)$', str(end), part) for part in str(rule_range.sqref).split())
        for rule in rule_range.rules:
            ws.conditional_formatting.add(cells, rule)
    for letter, source in DROPDOWNS[ws.title]:
        dropdown = DataValidation(type='list', formula1=source, allow_blank=True)
        dropdown.add(f'{letter}{first}:{letter}{end}')
        ws.add_data_validation(dropdown)
    for columns, rule in HIGHLIGHTS.get(ws.title, []):
        ws.conditional_formatting.add(' '.join(f'{c}{first}:{c}{end}' for c in columns), rule())
    if ws.auto_filter.ref:
        ws.auto_filter.ref = re.sub(r'\d+$', str(end), ws.auto_filter.ref)
    if ws.print_area:
        ws.print_area = re.sub(r'\d+$', str(end), ws.print_area.split('!')[-1].replace('$', ''))


def names_for_people():
    """Each employee as the workbook names them (a linked Workbook Name), else their CRM name."""
    linked = {}
    for link in WorkbookNameLink.objects.filter(unlinked_at__isnull=True).order_by('created_at', 'pk'):
        linked.setdefault(link.user_id, link.name)
    return lambda user: (linked.get(user.pk) or user.get_full_name() or user.username) if user else ''


def source_order(pairs):
    """Record id -> its row in the most recent workbook it was imported from; records added in the CRM sort after them."""
    rows = {}
    for record, row in pairs:
        rows[record] = row  # Ordered oldest batch first, so the latest import wins.
    return lambda record, created: (0, rows[record], created) if record in rows else (1, 0, created)


def typed(record, column):
    return str((record.legacy_fields or {}).get(column) or '')


def legacy_workbook():
    from .tracker import stage_code
    from .models import Organization
    from .workbook_import import CHANNELS, DEFAULT_STAGES
    zone, types = ZoneInfo(settings.BUSINESS_TIME_ZONE), dict(Activity.Type.choices)
    local = lambda value: value.astimezone(zone).replace(tzinfo=None) if value else None
    person = names_for_people()
    # The workbook's own S-code where the CRM stage still agrees with it (S2-S8 share one CRM stage).
    imported_codes = {}
    for org_id, code in Opportunity.objects.exclude(legacy_fields__Stage=None).values_list('organization_id', 'legacy_fields__Stage'):
        imported_codes.setdefault(org_id, []).append(str(code))

    def stage(o):
        return next((c for c in imported_codes.get(o.pk, []) if DEFAULT_STAGES.get(c) == o.stage_id), stage_code(o.stage_id))

    # Rows keep the order of the team's workbook; records added in the CRM follow, oldest first.
    tracker_order = source_order(ExternalReference.objects.order_by('batch__created_at', 'pk').values_list('organization_id', 'row_number'))
    imported = lambda entity: source_order(ImportedRecord.objects.filter(entity=entity).order_by('batch__created_at', 'pk').values_list('record_id', 'row_number'))
    contact_order, activity_order = imported('contacts'), imported('activities')

    tracker = []
    for o in sorted(Organization.objects.select_related('lead').prefetch_related('support'), key=lambda o: tracker_order(o.pk, o.created_at)):
        source = o.legacy_fields or {}
        tracker.append({'C': o.tracker_id, 'D': o.name, 'E': o.project_site, 'F': o.record_type, 'G': o.segment, 'H': o.market, 'I': o.tier,
                        'J': person(o.lead) or o.legacy_lead, 'K': ', '.join(person(u) for u in o.support.all()) or o.legacy_support,
                        'L': stage(o), 'M': source.get('Status', ''), 'N': o.instrument, 'Y': o.next_step, 'Z': o.follow_up_date,
                        'AB': source.get('Email Format (confidence)', ''), 'AC': source.get('Company Context', ''), 'AD': o.notes})
    contacts = []
    for c in sorted(Contact.objects.select_related('organization').only(*CONTACT_COLUMNS), key=lambda c: contact_order(c.pk, c.created_at)):
        source = c.legacy_fields or {}
        contacts.append({'C': c.organization.tracker_id, 'E': source.get('Acct Rank', ''), 'G': c.name, 'H': c.job_title, 'I': source.get('Function', ''),
                         'J': c.location, 'K': c.email, 'L': c.email_basis, 'M': '' if c.email_confidence == 'unknown' else c.email_confidence.title(), 'O': c.notes})

    def contact(a):
        """The contact as the workbook wrote it (an email or a name), unless the activity now names someone else."""
        first, written = a.contact or next(iter(a.participants.all()), None), typed(a, 'Contact')
        if first is None or written.casefold() in {first.email.casefold(), first.name.casefold()} - {''}:
            return written
        return first.email or first.name

    def channel(a):
        written = typed(a, 'Channel')
        if written and CHANNELS.get(written.lower(), 'note') == a.activity_type:
            return written
        return WORKBOOK_CHANNELS.get(a.activity_type) or types.get(a.activity_type, a.activity_type)

    def summary(a):
        # A blank workbook summary was stored as a generated "(Imported Activity)" note; it goes back out blank.
        return '' if a.legacy_fields and a.notes.endswith('(Imported Activity)') and not typed(a, 'Summary / Outcome') else a.notes
    activities = [{
        'C': local(a.occurred_at).replace(hour=0, minute=0, second=0, microsecond=0) if a.date_only else local(a.occurred_at).replace(microsecond=0),
        'D': a.organization.tracker_id, 'F': person(a.performed_by) or a.legacy_actor or person(a.author), 'G': contact(a),
        'H': channel(a), 'I': a.milestone, 'K': summary(a), 'L': a.next_steps,
    } for a in sorted(Activity.objects.select_related('organization', 'author', 'contact', 'performed_by').only(*ACTIVITY_COLUMNS).prefetch_related(
                          Prefetch('participants', queryset=Contact.objects.only('id', 'name', 'email'))),
                      key=lambda a: activity_order(a.pk, a.created_at))]

    book = load_workbook(TEMPLATE)
    rows = {'Deal Tracker': tracker, 'Contacts': contacts, 'Activity Log': activities}
    ends = {name: LAYOUT[name] + len(data) + SPARE_ROWS - 1 for name, data in rows.items()}
    for name, data in rows.items():
        fill(book[name], data, ends)
        size(book[name], ends)
    for cell in (c for row in book['Dashboard'].iter_rows() for c in row):
        if cell.data_type == 'f' and isinstance(cell.value, str):
            cell.value = extend(cell.value, ends)
    book.calculation.fullCalcOnLoad = True  # Excel calculates every formula when the file opens.
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
