from datetime import datetime, time, timedelta
from collections import Counter, defaultdict
from django.conf import settings
from django.db.models import Max, Min, Q, Count, Case, When, F, IntegerField, Exists, OuterRef, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import Organization, Activity, Contact, NextAction, RelationshipStage, ReportDelivery, Opportunity
from .serializers import ActivitySerializer
from .feature_services import business_today, period_start
from .tracker import LISTS
from .opportunities import personal_activity_query, needs_attention, personal_organization_query
from identity.models import User


INACTIVE_STAGES = ['closed', 'not-interested', 'on-hold']
MEETINGS = ['meeting', 'site_visit', 'conference']
MESSAGES = ['text', 'linkedin']


def attention_queryset():
    # Open organizations with no correspondence in 14 days, or an overdue next step or reply date.
    now = timezone.now()
    return Organization.objects.select_related('owner').exclude(stage_id__in=INACTIVE_STAGES).annotate(
        last_interaction=Max('activities__occurred_at', filter=Q(activities__activity_type__in=Activity.INTERACTIONS, activities__occurred_at__lte=now, activities__deleted_at__isnull=True)),
        next_due=Min('next_actions__due_date', filter=Q(next_actions__status='open', next_actions__deleted_at__isnull=True)),
    ).annotate(last_touch=Coalesce('last_interaction', 'created_at')).filter(Q(last_touch__lte=now - timedelta(days=14)) | Q(next_due__lt=business_today()) | Q(follow_up_date__lt=business_today()))


def owner_summary(organizations, activities, today, days=30):
    """The workbook Dashboard's "Who has done what" table, from the same calculations as the Deal Tracker.

    Accounts owned, Deals in play (Status Active and stage S1-S9), Stale and Overdue count each lead's accounts as they stand;
    Reached out / Got a reply / Had a meeting count the accounts that reached that milestone in the period (All Time: the Deal
    Tracker's Sent, Reply and Meeting flags, as the workbook shows them); Reached out also counts every account with an
    interaction in the period, so it includes every counterparty the Counterparties Reached tile counts. Touches counts Activity Log interactions by their Owner
    in the period, and "Other" takes every touch not credited to another listed lead, as the workbook's formula does.
    The Dashboard's Period picker sets the period (days=None: all time); Calls, Meetings, Emails and Messages split the
    touches by channel with the same crediting, so one table shows both who owns what and who has done what.
    """
    from zoneinfo import ZoneInfo
    from .models import StageHistory
    from .tracker import MILESTONE_FLAGS, in_play, stage_floor, tracker_annotations, workbook_values
    from .views import activity_annotations
    zone = ZoneInfo(settings.BUSINESS_TIME_ZONE)
    rows = list(organizations.annotate(**activity_annotations(), **tracker_annotations()).values(
        'id', 'lead_id', 'legacy_lead', 'stage_id', 'legacy_fields', 'follow_up_date', 'last_interaction', 'milestone_level'))
    start, now = (None if days is None else timezone.make_aware(datetime.combine(today - timedelta(days=days), time.min), zone)), timezone.now()
    reached = {}
    if start is not None:
        # Milestones reached in the period (the Outreach Funnel and the Reached Out to Had a Meeting columns): the highest
        # milestone logged in the period, or the level a stage someone moved the organization to in the period implies.
        # Stage records made by imports and new records (no previous stage) are not moves; All Time uses the Deal Tracker's level.
        logged_levels = Activity.objects.filter(organization__in=organizations, occurred_at__gte=start, occurred_at__lte=now).order_by().values(
            'organization').annotate(level=tracker_annotations('')['milestone_level']).values_list('organization', 'level')
        for org, level in logged_levels:
            reached[org] = max(reached.get(org, 0), level or 0)
        moves = StageHistory.objects.filter(organization__in=organizations, previous_stage__isnull=False, created_at__gte=start, created_at__lte=now)
        for org, stage in moves.values_list('organization', 'stage'):
            reached[org] = max(reached.get(org, 0), stage_floor(stage))
    # Every counterparty the Counterparties Reached tile counts (an interaction in the period) has been reached out to,
    # whether or not a milestone was logged with it.
    interactions = Activity.objects.filter(organization__in=organizations, activity_type__in=Activity.INTERACTIONS, occurred_at__lte=now)
    contacted = set((interactions if start is None else interactions.filter(occurred_at__gte=start)).order_by().values_list('organization', flat=True).distinct())
    people = User.objects.in_bulk({r['lead_id'] for r in rows if r['lead_id']})
    person = lambda user: user.get_full_name() or user.username
    channels = ['calls', 'meetings', 'emails', 'messages']
    fields = ['accounts', *channels, 'touches', 'reached_out', 'replied', 'met', 'nda', 'site_screen', 'in_play', 'stale', 'overdue']
    table = defaultdict(lambda: dict.fromkeys(fields, 0))
    for r in rows:
        status = (r['legacy_fields'] or {}).get('Status', '').strip()
        last = r['last_interaction'].astimezone(zone).date() if r['last_interaction'] else None
        calc = workbook_values(status, r['stage_id'], r['milestone_level'], last, r['follow_up_date'], today)
        row = table[person(people[r['lead_id']]) if r['lead_id'] else (r['legacy_lead'] or 'Unassigned')]
        row['accounts'] += 1
        flags = dict(calc['milestones']) if start is None else {name: int(reached.get(r['id'], 0) >= n) for name, n in MILESTONE_FLAGS}
        flags['Sent'] = max(flags['Sent'], int(r['id'] in contacted))
        row['reached_out'] += flags['Sent']; row['replied'] += flags['Reply']; row['met'] += flags['Meeting']
        row['nda'] += flags['NDA']; row['site_screen'] += flags['Site Screen']
        row['in_play'] += int(status == 'Active' and in_play(r['stage_id']))
        row['stale'] += calc['stale']; row['overdue'] += calc['overdue']
    # The same interactions and period as the Touches tile: internal notes and entries dated later than now are not touches.
    logged = activities.filter(activity_type__in=Activity.INTERACTIONS, occurred_at__lte=now)
    if start is not None:
        logged = logged.filter(occurred_at__gte=start)
    logged = list(logged.values('performed_by_id', 'legacy_actor', 'author_id', 'activity_type'))
    actors = User.objects.in_bulk({a['performed_by_id'] or a['author_id'] for a in logged})
    channel = {'call': 'calls', 'email': 'emails', **dict.fromkeys(MEETINGS, 'meetings'), **dict.fromkeys(MESSAGES, 'messages')}
    touched = defaultdict(Counter)
    for a in logged:
        name = (person(actors[a['performed_by_id']]) if a['performed_by_id'] else
                a['legacy_actor'] if a['legacy_actor'] and a['legacy_actor'] != 'Unassigned (Imported)' else person(actors[a['author_id']]))
        touched[name]['touches'] += 1
        if a['activity_type'] in channel:
            touched[name][channel[a['activity_type']]] += 1
    everyone = sum(touched.values(), Counter())
    for name in table:
        if name != 'Other':
            table[name].update({f: touched[name][f] for f in ['touches', *channels]})
    others = {f: everyone[f] - sum(table[name][f] for name in table if name != 'Other') for f in ['touches', *channels]}
    if others['touches'] or 'Other' in table:
        table['Other'].update(others)
    ordered = sorted(table, key=lambda name: (name in ('Other', 'Unassigned'), name == 'Unassigned', name.casefold()))
    result = [{'name': name, **table[name]} for name in ordered]
    return result + [{'name': 'Team', **{f: sum(r[f] for r in result) for f in fields}}]


def outreach_trends(today, days):
    """The Dashboard's headline numbers (for the Period) and the last eight weeks, from the Activity Log's interactions.

    Touches: interactions logged. Counterparties Reached: organizations with at least one. Two-Way Dialogue: organizations
    that wrote back (an inbound interaction or a Reply milestone) or met with us. Meetings Held: meetings, site visits and
    conferences up to now. New Counterparties in a week: organizations whose first interaction fell in that week.
    """
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(settings.BUSINESS_TIME_ZONE)
    at = lambda day: timezone.make_aware(datetime.combine(day, time.min), zone)
    live = Activity.objects.filter(activity_type__in=Activity.INTERACTIONS, occurred_at__lte=timezone.now())
    period = live if days is None else live.filter(occurred_at__gte=at(today - timedelta(days=days)))
    two_way = Q(direction='inbound') | Q(milestone__iexact='Reply') | Q(activity_type__in=MEETINGS)
    headline = period.aggregate(touches=Count('pk'), reached=Count('organization', distinct=True),
                                dialogue=Count('organization', distinct=True, filter=two_way), meetings=Count('pk', filter=Q(activity_type__in=MEETINGS)))
    first_week = today - timedelta(days=today.weekday() + 7 * 7)
    weeks = [{'week_start': first_week + timedelta(weeks=i), 'touches': 0, 'new_counterparties': 0, 'meetings': 0} for i in range(8)]
    slot = lambda moment: (moment.astimezone(zone).date() - first_week).days // 7
    for occurred, kind in live.filter(occurred_at__gte=at(first_week)).values_list('occurred_at', 'activity_type'):
        weeks[slot(occurred)]['touches'] += 1
        weeks[slot(occurred)]['meetings'] += kind in MEETINGS
    firsts = live.order_by().values('organization').annotate(first=Min('occurred_at')).filter(first__gte=at(first_week)).values_list('first', flat=True)
    for first in firsts:
        weeks[slot(first)]['new_counterparties'] += 1
    return {'headline': headline, 'weeks': weeks}


class Dashboard(APIView):
    def get(self, request):
        days = serializers.ChoiceField(choices=['7', '30', '90', 'all']).run_validation(request.query_params.get('days', '30'))
        scope = serializers.ChoiceField(choices=['mine', 'team']).run_validation(request.query_params.get('scope', 'team'))
        # The workbook's stage table counts Offtake deals; "all" counts every record type.
        stage_type = serializers.CharField(max_length=100).run_validation(request.query_params.get('stage_record_type', 'Offtake'))
        from types import SimpleNamespace
        from .views import activity_annotations, activity_queryset
        organizations = Organization.objects.all()
        if scope == 'mine':
            organizations = organizations.filter(personal_organization_query(request.user))
        # Only the fields the roll-ups need; full objects for every organization are slow to build.
        records = [SimpleNamespace(pk=row['id'], **row) for row in organizations.annotate(**activity_annotations()).values(
            'id', 'name', 'stage_id', 'lead_id', 'legacy_lead', 'record_type', 'created_at', 'follow_up_date', 'last_interaction', 'next_due')]
        stage_names = dict(RelationshipStage.objects.values_list('pk', 'name'))
        now = timezone.now()
        activities = Activity.objects.filter(occurred_at__lte=now)
        if scope == 'mine':
            activities = activities.filter(personal_activity_query(request.user)).distinct()
        if days != 'all':
            activities = activities.filter(occurred_at__gte=period_start(int(days)))
        activity_type = serializers.ChoiceField(choices=['all', *Activity.Type.values]).run_validation(request.query_params.get('activity_type', 'all'))
        recent = activities if activity_type == 'all' else activities.filter(activity_type=activity_type)
        staged = [r for r in records if stage_type == 'all' or r.record_type == stage_type]
        counts = Counter(item.stage_id for item in staged)
        stale_records = [r for r in records if needs_attention(r)]
        stale_rows = [{'id': str(r.pk), 'name': r.name, 'stage_name': stage_names[r.stage_id], 'lead_id': r.lead_id, 'last_interaction': r.last_interaction, 'days_inactive': (now - (r.last_interaction or r.created_at)).days, 'next_due': min([d for d in [r.next_due, r.follow_up_date] if d], default=None), 'reason': 'Overdue Follow-Up' if any(d and d < business_today() for d in [r.next_due, r.follow_up_date]) else 'No Interaction in 14 Days'} for r in stale_records]
        owner_counts = defaultdict(Counter)
        for item in staged:
            owner_counts[item.lead_id if item.lead_id is not None else ('name', item.legacy_lead) if item.legacy_lead else None][item.stage_id] += 1
        performer = Case(When(performed_by__isnull=False, then=F('performed_by_id')),
                         When(legacy_actor='', then=F('author_id')), default=None, output_field=IntegerField())
        activity_counts = list(activities.filter(activity_type__in=Activity.INTERACTIONS).order_by().annotate(
            credited_user=performer, credited_name=Case(When(performed_by__isnull=True, then=F('legacy_actor')), default=Value(''))).values('credited_user', 'credited_name').annotate(
                calls=Count('pk', filter=Q(activity_type='call'), distinct=True),
                meetings=Count('pk', filter=Q(activity_type__in=MEETINGS), distinct=True),
                emails=Count('pk', filter=Q(activity_type='email'), distinct=True),
                messages=Count('pk', filter=Q(activity_type__in=MESSAGES), distinct=True)))
        people = User.objects.in_bulk({key for key in owner_counts if isinstance(key, int)} | {r.lead_id for r in records if r.lead_id} |
                                      {row['credited_user'] for row in activity_counts if row['credited_user'] is not None})
        def person_name(key):
            if key is None: return 'Unassigned'
            if isinstance(key, tuple): return key[1]
            person = people[key]
            return person.get_full_name() or person.username
        for row in stale_rows:
            row['owner_name'] = person_name(row.pop('lead_id'))
        # One row per person: an account and the same name written on imported rows (not yet linked under
        # Workbook Names) are the same lead, as on Who Has Done What.
        by_name = {}
        for key, lead_counts in owner_counts.items():
            row = by_name.setdefault(person_name(key), {'id': None, 'name': person_name(key), 'counts': Counter()})
            row['id'] = row['id'] or (key if isinstance(key, int) else None)
            row['counts'].update(lead_counts)
        owner_rows = [{'id': row['id'], 'name': row['name'], 'total': sum(row['counts'].values()), 'by_stage': dict(row['counts'])}
                      for row in sorted(by_name.values(), key=lambda row: (row['name'] == 'Unassigned', row['name'].casefold()))]
        for row in activity_counts:
            if row['credited_user'] is None and row['credited_name'] and row['credited_name'] != 'Unassigned (Imported)':
                row['credited_user'] = ('name', row['credited_name'])
        # One row per person, by name: see the stage table above.
        merged = {}
        for row in activity_counts:
            key = row['credited_user']
            total = merged.setdefault(person_name(key), {'id': None, 'name': person_name(key), 'calls': 0, 'meetings': 0, 'emails': 0, 'messages': 0})
            total['id'] = total['id'] or (key if isinstance(key, int) else None)
            for field in ('calls', 'meetings', 'emails', 'messages'):
                total[field] += row[field]
        activity_rows = [{**row, 'total': row['calls'] + row['meetings'] + row['emails'] + row['messages']} for row in merged.values()]
        activity_rows.sort(key=lambda row: (row['name'] == 'Unassigned', row['name'].casefold()))
        references = {}
        for key, kinds in [('calls', ['call']), ('meetings', MEETINGS), ('emails', ['email']), ('messages', MESSAGES)]:
            references[key] = [{'id': str(a.pk), 'organization': str(a.organization_id), 'name': a.organization.name, 'date': a.occurred_at, 'date_label': 'Logged'} for a in activities.filter(activity_type__in=kinds).select_related('organization')[:3]]
        references['organizations'] = [{'id': str(o.pk), 'organization': str(o.pk), 'name': o.name, 'date': o.created_at, 'date_label': 'Added'} for o in organizations[:3]]
        references['stale'] = [{'id': row['id'], 'organization': row['id'], 'name': row['name'], 'date': row['last_interaction'] or stale_records[i].created_at, 'date_label': 'Last Interaction' if row['last_interaction'] else 'Added'} for i, row in enumerate(stale_rows[:3])]
        return Response({
            'scope': scope, 'stage_entity': 'organizations', 'stage_record_type': stage_type, 'tracked_records': len(staged),
            'owner_summary': owner_summary(organizations, Activity.objects.filter(personal_activity_query(request.user)).distinct() if scope == 'mine' else Activity.objects.all(), business_today(), None if days == 'all' else int(days)), 'record_types': dict(Counter(r.record_type or 'Not Set' for r in records).most_common()), 'owner_rollup': owner_rows, 'activity_rollup': activity_rows,
            'as_of': now, 'days': days, 'stale_days': 14, 'trends': outreach_trends(business_today(), None if days == 'all' else int(days)),
            'kpi_items': references,
            'organizations': organizations.count(), 'contacts': Contact.objects.filter(is_active=True, organization__in=organizations).count(),
            'calls': activities.filter(activity_type='call').count(), 'meetings': activities.filter(activity_type__in=MEETINGS).count(), 'messages': activities.filter(activity_type__in=MESSAGES).count(),
            'emails': activities.filter(activity_type='email').count(), 'outbound': activities.filter(direction='outbound').exclude(activity_type='note').count(),
            'overdue_follow_ups': NextAction.objects.filter(status='open', due_date__lt=business_today()).filter(**({'assigned_to': request.user} if scope == 'mine' else {})).count(),
            'by_stage': [{'key': s.pk, 'name': s.name, 'count': counts.get(s.pk, 0)} for s in RelationshipStage.objects.filter(is_active=True)],
            'recent': ActivitySerializer(activity_queryset(recent)[:5], many=True).data,
            'stale_count': len(stale_rows),
            'stale': stale_rows[:20],
            'email_enabled': settings.REPORT_EMAIL_ENABLED,
            'pending_deliveries': ReportDelivery.objects.exclude(status='sent').count() if request.user.role != 'viewer' else None,
        })



def with_list(column, in_use):
    listed = LISTS[column]
    return listed + [v for v in in_use if v not in listed]


class OrganizationOptions(APIView):
    def get(self, request):
        return Response({'organizations': list(Organization.objects.order_by('name', 'id').values('id', 'name')), 'locations': list(Contact.objects.exclude(location='').values_list('location', flat=True).order_by('location').distinct()), 'subsegments': list(Organization.Subsegment.values),
                         # The workbook's dropdown lists first, then any other values already in use.
                         'record_types': with_list('Record Type', Organization.objects.exclude(record_type='').order_by('record_type').values_list('record_type', flat=True).distinct()),
                         'segments': with_list('Segment', Organization.objects.exclude(segment='').order_by('segment').values_list('segment', flat=True).distinct()),
                         'workbook_lists': LISTS,
                         # Lead names from imported workbooks that are not linked to an employee account.
                         'lead_names': list(Organization.objects.filter(lead__isnull=True).exclude(legacy_lead='').order_by('legacy_lead').values_list('legacy_lead', flat=True).distinct())})
