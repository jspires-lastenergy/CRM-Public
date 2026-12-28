"""Commercial Workbook layout: Deal Tracker IDs and the milestone ladder behind its calculated columns.

The Excel Deal Tracker numbers each counterparty (ORG-001 …), and its Sent/Reply/Meeting/NDA/Site Screen
and Outreach Level columns come from the highest milestone reached in the Activity Log (column "Ms #").
"""
import re
from django.db.models import Case, IntegerField, Max, Min, Q, TextField, Value, When

# Position in this list is the Activity Log's "Ms #".
MILESTONES = ['Sent', 'Reply', 'Meeting', 'NDA', 'Site Screen', 'Internal Referral', 'Press Release']
# Deal Tracker yes/no columns: reached when the outreach level is at least this number.
MILESTONE_FLAGS = [('Sent', 1), ('Reply', 2), ('Meeting', 3), ('NDA', 4), ('Site Screen', 5)]
ID_PATTERN = re.compile(r'ORG-(\d+)')


def milestone_number(name):
    folded = (name or '').strip().casefold()
    return next((i for i, m in enumerate(MILESTONES, 1) if m.casefold() == folded), None)


def tracker_annotations(prefix='activities__'):
    """First touch and outreach level for organizations, from their live activities."""
    from django.utils import timezone
    from .models import Activity
    live = Q(**{prefix + 'deleted_at__isnull': True})
    return {
        'first_touch': Min(prefix + 'occurred_at', filter=live & Q(**{prefix + 'occurred_at__lte': timezone.now(), prefix + 'activity_type__in': Activity.INTERACTIONS})),
        # Highest Ms # logged; Outreach Level adds the stage floor (see outreach_level_expression).
        'milestone_level': Max(Case(*[When(**{prefix + 'milestone__iexact': name}, then=Value(i)) for i, name in enumerate(MILESTONES, 1)], default=None, output_field=IntegerField()), filter=live),
    }


def tracker_subqueries():
    """tracker_annotations as per-organization subqueries, for lists: same values, evaluated only for the rows returned."""
    from django.utils import timezone
    from .models import Activity
    from .views import per_organization
    return {
        'first_touch': per_organization(Activity.objects.filter(occurred_at__lte=timezone.now(), activity_type__in=Activity.INTERACTIONS), Min('occurred_at')),
        'milestone_level': per_organization(Activity.objects.all(), Max(Case(*[When(milestone__iexact=name, then=Value(i)) for i, name in enumerate(MILESTONES, 1)], default=None, output_field=IntegerField()))),
    }


def outreach_level_expression():
    """Outreach Level as a database expression (for sorting); needs the milestone_level annotation."""
    from django.db.models.functions import Coalesce, Greatest
    floors = [When(stage_id__in=[k for k in STAGE_CODES if stage_floor(k) == n], then=Value(n)) for n in (2, 3)]
    return Greatest(Coalesce('milestone_level', Value(0)), Case(*floors, default=Value(0), output_field=IntegerField()))


# The workbook's stage ladder (S0–S9, Lost, Hold) as the CRM's stages; S2–S8 share "Qualified".
STAGE_CODES = {'unclassified': 'S0', 'target': 'S0', 'outreach': 'S0', 'engaged': 'S1', 'qualified': 'S2', 'closed': 'S9',
               'not-interested': 'Lost', 'on-hold': 'Hold'}
STALE_DAYS = 30  # Dashboard!StaleDays
NOT_OVERDUE_STATUSES = {'Lost', 'Closed', 'On Hold'}


def stage_code(stage_key):
    return STAGE_CODES.get(stage_key, 'S0')


def in_play(stage_key):
    """Excel "In play (S1-S9)"."""
    code = stage_code(stage_key)
    return code.startswith('S') and code != 'S0'


def stage_floor(stage_key):
    """Outreach Level implied by the stage: S1 means a reply (2); S2 and later mean a meeting (3)."""
    return 2 if stage_code(stage_key) == 'S1' else 3 if in_play(stage_key) else 0


def overdue_organizations(organizations, today):
    """workbook_values' Overdue as a database filter: Reply Due before today, Status not Lost, Closed or On Hold."""
    from django.db.models.fields.json import KT
    from django.db.models.functions import Coalesce, Trim
    return organizations.alias(workbook_status=Coalesce(Trim(KT('legacy_fields__Status')), Value(''), output_field=TextField())).filter(
        follow_up_date__lt=today).exclude(workbook_status__in=NOT_OVERDUE_STATUSES)


def workbook_values(status, stage_key, milestone_level, last_interaction_day, reply_due, today):
    """The Deal Tracker's calculated columns, as the workbook's formulas define them.

    Outreach Level  =MAX(highest Ms # logged, stage floor)
    Sent…Site Screen =IF(Outreach Level >= n, 1, 0)
    Days Since      =AsOfDate - Last Interaction
    Stale           =1 when Status is Active and Days Since > StaleDays
    Overdue         =1 when Reply Due is before AsOfDate and Status is not Lost, Closed or On Hold
    """
    level = max(milestone_level or 0, stage_floor(stage_key))
    days = (today - last_interaction_day).days if last_interaction_day else None
    return {
        'outreach_level': level,
        'milestones': {name: int(level >= n) for name, n in MILESTONE_FLAGS},
        'days_since': days,
        'stale': int(days is not None and (status or '').strip() == 'Active' and days > STALE_DAYS),
        'overdue': int(bool(reply_due and reply_due < today and (status or '').strip() not in NOT_OVERDUE_STATUSES)),
    }


def used_numbers():
    from .models import Opportunity, Organization
    values = list(Organization.all_objects.values_list('tracker_id', flat=True)) + list(Opportunity.objects.values_list('external_id', flat=True))
    return {int(m[1]) for v in values if (m := ID_PATTERN.fullmatch(v or ''))}


def format_id(number):
    return f'ORG-{number:03d}'


def id_allocator():
    """Yield unused Deal Tracker IDs after the highest one in use (callers hold the creation lock)."""
    number = max(used_numbers(), default=0)
    while True:
        number += 1
        yield format_id(number)


def next_tracker_id():
    return next(id_allocator())


# The Commercial Workbook's sheets in its own column order.
# The hidden Action Key column is a sort helper and is not reproduced. Phone is a CRM addition after the workbook's columns.
DEAL_TRACKER = ['ID', 'Counterparty', 'Project / Site', 'Record Type', 'Segment', 'Market', 'Tier', 'Lead', 'Support', 'Stage', 'Status', 'Instrument',
                'First Touch', 'Last Interaction', 'Days Since', 'Stale', 'Outreach Level', *[name for name, _ in MILESTONE_FLAGS], 'Next Step', 'Reply Due',
                'Overdue', 'Email Format (confidence)', 'Company Context', 'Notes & Key Blocker']
CONTACTS = ['Account ID', 'Counterparty', 'Acct Rank', 'Owner', 'Name', 'Title', 'Function', 'Location', 'Email', 'Email Basis', 'Confidence', 'Last Touched', 'Notes', 'Phone']
ACTIVITY_LOG = ['Date', 'Account ID', 'Counterparty', 'Owner', 'Contact', 'Channel', 'Milestone', 'Ms #', 'Summary / Outcome', 'Next Step Agreed']
# The workbook's Lists sheet: dropdown values for each column.
LISTS = {
    'Status': ['Active', 'Target', 'Dormant', 'On Hold', 'Lost', 'Closed'],
    'Record Type': ['Offtake', 'Partnership', 'Supply', 'Capital'],
    'Segment': ['Investors', 'Real Estate', 'Defense', 'Energy',
                'Manufacturing', 'Government', 'Technology', 'Industrial', 'Europe',
                'Asia Pacific', 'Mining', 'Software', 'Project Developers', 'Other (Monitor)',
                'Suppliers', 'Utilities'],
    'Tier': ['Tier 1', 'Tier 2', 'Tier 3'],
    'Channel': ['Email', 'LinkedIn', 'Call', 'Meeting', 'Conference', 'Intro', 'Prior record', 'Text'],
    'Function': ['Procurement', 'Operations', 'Infrastructure', 'Corporate Development', 'Strategy',
                 'Public Affairs', 'Executive Sponsor'],
    'Email Basis': ['Verified', 'Assumed', 'None', 'CRM record'],
    'Confidence': ['High', 'Medium', 'Low'],
}
# Columns the CRM calculates or stores in its own fields; source-detail copies of them are not kept or compared on import.
# Contacts' Owner is looked up from the account's Lead, so it is calculated too (the Activity Log's Owner is stored separately).
CALCULATED = {'Outreach Level', *[name for name, _ in MILESTONE_FLAGS], 'First Touch', 'Last Interaction', 'Days Since', 'Stale', 'Overdue', 'Action Key', 'Last Touched',
              'Owner'}
STORED = {'ID', 'Counterparty', 'Record Type', 'Segment', 'Market', 'Tier', 'Project / Site', 'Instrument', 'Lead', 'Support', 'Stage', 'Next Step', 'Reply Due',
          'Notes & Key Blocker', 'Account ID', 'Name', 'Title', 'Email', 'Phone', 'Email Basis', 'Confidence', 'Location', 'Notes'}


def source_only(raw):
    """Imported columns the CRM has no field for (Status, Company Context, Function …)."""
    return {k: v for k, v in raw.items() if k not in CALCULATED and k not in STORED}
