from datetime import timedelta
from zoneinfo import ZoneInfo
from django.conf import settings
from django.db import connection
from django.db.models import Q, Exists, OuterRef
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from .models import Contact, NextAction, RelationshipStage


def business_today():
    return timezone.localdate(timezone=ZoneInfo(settings.BUSINESS_TIME_ZONE))


def period_start(days):
    """Where "Last N Days" begins on the Dashboard and the Activity Log: midnight, business time, N days before today."""
    from datetime import datetime, time
    return timezone.make_aware(datetime.combine(business_today() - timedelta(days=days), time.min), ZoneInfo(settings.BUSINESS_TIME_ZONE))


def create_lock():
    # Serialize organization creation/import commits while checking duplicate names.
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s)', [1703202601])


def validate_filters(value):
    if not isinstance(value, dict) or set(value) - {'q', 'owner', 'lead', 'stage', 'follow_up', 'subsegment', 'stale', 'record_type', 'sort'}:
        raise ValidationError('Unsupported filter fields.')
    result = {}
    for key, item in value.items():
        if not isinstance(item, str) or len(item) > 200:
            raise ValidationError('Filter values must be short strings.')
        if key in {'owner', 'lead'} and item and not (item.isdigit() or item == 'none' or (key == 'lead' and item.startswith('name:') and len(item) > 5)):
            raise ValidationError('Invalid lead filter.')
        if key == 'stage' and item and not RelationshipStage.objects.filter(pk=item).exists():
            raise ValidationError('Invalid stage filter.')
        if key == 'follow_up' and item not in {'', 'overdue', 'due_soon', 'none'}:
            raise ValidationError('Invalid follow-up filter.')
        result[key] = item
    return result


def filter_organizations(queryset, params):
    filters = validate_filters({key: params[key] for key in ['q', 'owner', 'lead', 'stage', 'follow_up', 'record_type'] if key in params})
    if filters.get('q'):
        query = filters['q'].strip()
        contacts = Contact.objects.filter(Q(name__icontains=query) | Q(email__icontains=query), organization_id=OuterRef('pk'), deleted_at__isnull=True)
        queryset = queryset.filter(Q(name__icontains=query) | Q(website__icontains=query) | Q(market__icontains=query) | Q(segment__icontains=query) | Q(project_site__icontains=query) | Q(Exists(contacts)))
    # Saved views from before November 2026 store the lead as 'owner'.
    lead = filters.get('lead') or filters.get('owner')
    if lead == 'none':
        queryset = queryset.filter(lead__isnull=True, legacy_lead='')
    elif lead and lead.startswith('name:'):
        queryset = queryset.filter(lead__isnull=True, legacy_lead__iexact=lead[5:])
    elif lead:
        queryset = queryset.filter(lead_id=lead)
    if filters.get('stage'):
        queryset = queryset.filter(stage_id=filters['stage'])
    if filters.get('record_type'):
        # 'none': Record Type left blank, the Dashboard's "Not Set" count.
        queryset = queryset.filter(record_type='' if filters['record_type'] == 'none' else filters['record_type'])
    action = NextAction.objects.filter(organization_id=OuterRef('pk'), status='open')
    follow_up = filters.get('follow_up')
    if follow_up == 'overdue':
        # The Deal Tracker's Overdue column and the Dashboard's Overdue Follow-Ups tile: Reply Due has passed.
        # Overdue next-step tasks show under Needs Follow-Up.
        from .tracker import overdue_organizations
        queryset = overdue_organizations(queryset, business_today())
    elif follow_up == 'due_soon':
        queryset = queryset.filter(Exists(action.filter(due_date__range=(business_today(), business_today() + timedelta(days=7)))))
    elif follow_up == 'none':
        queryset = queryset.filter(~Exists(action))
    return queryset



def require_object(request):
    from collections.abc import Mapping
    if not isinstance(request.data, Mapping):
        raise ValidationError('Provide a JSON object.')
