from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from django.conf import settings
from django.db.models import Q
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from .feature_services import business_today
from .models import Activity, NextAction


class Calendar(APIView):
    def get(self, request):
        today = business_today()
        month = serializers.RegexField(r'^(19|20|21)\d{2}-(0[1-9]|1[0-2])$').run_validation(request.query_params.get('month') or today.strftime('%Y-%m'))
        first = date.fromisoformat(month + '-01')
        start = first - timedelta(days=first.weekday())
        end = start + timedelta(days=42)
        zone = ZoneInfo(settings.BUSINESS_TIME_ZONE)
        scope = serializers.ChoiceField(choices=['mine', 'team']).run_validation(request.query_params.get('scope', 'mine'))
        completed = serializers.BooleanField().run_validation(request.query_params.get('include_completed', 'false'))
        activities = Activity.objects.filter(occurred_at__gte=datetime.combine(start, time.min, tzinfo=zone), occurred_at__lt=datetime.combine(end, time.min, tzinfo=zone)).select_related('organization', 'author', 'performed_by')
        tasks = NextAction.objects.filter(due_date__gte=start, due_date__lt=end, status__in=['open', 'completed'] if completed else ['open']).select_related('organization', 'assigned_to')
        if scope == 'mine':
            from .opportunities import personal_activity_query
            activities = activities.filter(personal_activity_query(request.user)).distinct()
            tasks = tasks.filter(assigned_to=request.user)
        events = []
        for a in activities:
            events.append({'id': 'activity:' + str(a.pk), 'kind': 'activity', 'activity_type': a.activity_type, 'title': f'{a.get_activity_type_display()} · {a.organization.name}', 'day': str(a.occurred_at.astimezone(zone).date()), 'occurred_at': a.occurred_at, 'all_day': a.date_only, 'organization': str(a.organization_id), 'organization_name': a.organization.name, 'activity': str(a.pk), 'status': 'logged', 'person': (a.performed_by.get_full_name() or a.performed_by.username) if a.performed_by_id else (a.legacy_actor or a.author.get_full_name() or a.author.username)})
        for task in tasks:
            events.append({'id': 'task:' + str(task.pk), 'kind': 'follow_up', 'activity_type': None, 'title': task.title, 'day': str(task.due_date), 'occurred_at': None, 'all_day': True, 'organization': str(task.organization_id), 'organization_name': task.organization.name, 'activity': str(task.activity_id) if task.activity_id else None, 'status': task.status, 'person': task.assigned_to.get_full_name() or task.assigned_to.username})
        events.sort(key=lambda e: (e['day'], not e['all_day'], str(e['occurred_at'] or ''), e['title'].casefold(), e['id']))
        return Response({'month': month, 'today': str(today), 'grid_start': str(start), 'grid_end': str(end), 'time_zone': settings.BUSINESS_TIME_ZONE, 'scope': scope, 'google_connected': False, 'events': events})
