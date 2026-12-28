"""Link the people named in the Commercial Workbook (Lead, Support, Activity Log Owner) to their CRM accounts.

Imported records keep the workbook's name (legacy_lead, legacy_support, legacy_actor). Linking a name to an account:
  - makes the account the Lead of every organization and opportunity whose workbook Lead is that name and that has no Lead,
  - adds the account as Support where the workbook Support lists the name,
  - credits activities whose workbook Owner is that name and that have no recorded performer,
  - and is remembered, so later imports map the name to the account.
Every change is previewed first and audited. Unlinking reverses exactly those changes, using the workbook name kept on each record.

A name that exactly matches the full name of one active account (and no other) is linked automatically, whenever someone
signs in and after a workbook import. A name an administrator has unlinked is never linked automatically again.
"""
import logging
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from identity.admin_api import AdministratorOnly
from identity.models import User
from .models import Activity, AuditEvent, Opportunity, Organization, WorkbookNameLink

# Workbook placeholders, not people.
NOT_PEOPLE = {'', 'other', 'unassigned', 'unassigned (imported)', 'tbd', 'n/a'}


def fold(value):
    return ' '.join((value or '').casefold().split())


def support_names(value):
    return [part.strip() for part in (value or '').replace(';', ',').split(',') if part.strip()]


def person(user):
    return user.get_full_name() or user.username


def workbook_names():
    """Every person named in the workbook fields, with how many records carry the name and any link."""
    names = {}
    def add(name, field):
        if fold(name) in NOT_PEOPLE:
            return
        entry = names.setdefault(fold(name), {'name': name.strip(), 'lead': 0, 'support': 0, 'activities': 0})
        entry[field] += 1
    for model in (Organization, Opportunity):
        for lead, support in model.objects.values_list('legacy_lead', 'legacy_support'):
            add(lead, 'lead')
            for name in support_names(support):
                add(name, 'support')
    for actor in Activity.objects.values_list('legacy_actor', flat=True):
        add(actor, 'activities')
    links = {fold(link.name): link for link in WorkbookNameLink.objects.filter(unlinked_at__isnull=True).select_related('user')}
    people = list(User.objects.filter(is_active=True, approved=True))
    rows = []
    for key, entry in sorted(names.items()):
        link = links.get(key)
        suggested = [u for u in people if fold(person(u)) == key]
        rows.append({**entry, 'linked_user': {'id': link.user_id, 'name': person(link.user)} if link else None,
                     'suggested_user': suggested[0].pk if len(suggested) == 1 else None})
    return rows


def matches(field, name):
    return Q(**{field + '__iexact': name.strip()})


def plan(name, user):
    """What linking would change: records still uncredited that carry this workbook name."""
    support_ids = [o.pk for model in (Organization, Opportunity) for o in model.objects.exclude(support=user).only('pk', 'legacy_support')
                   if fold(name) in {fold(n) for n in support_names(o.legacy_support)}]
    return {
        'organizations_lead': Organization.objects.filter(matches('legacy_lead', name), lead__isnull=True),
        'opportunities_lead': Opportunity.objects.filter(matches('legacy_lead', name), lead__isnull=True),
        'organizations_support': Organization.objects.filter(pk__in=support_ids),
        'opportunities_support': Opportunity.objects.filter(pk__in=support_ids),
        'activities': Activity.objects.filter(matches('legacy_actor', name), performed_by__isnull=True),
    }


def counts(changes):
    return {
        'lead': changes['organizations_lead'].count() + changes['opportunities_lead'].count(),
        'support': changes['organizations_support'].count() + changes['opportunities_support'].count(),
        'activities': changes['activities'].count(),
    }


def apply_link(name, user, actor, automatic=False):
    """Link the name to the account and credit the records that carry it; returns the counts changed."""
    changes = plan(name, user)
    summary = counts(changes)
    with transaction.atomic():
        row = WorkbookNameLink.objects.select_for_update().filter(name__iexact=name).first()
        if row is None:
            WorkbookNameLink.objects.create(name=name, user=user, created_by=actor)
        elif row.unlinked_at or row.user_id != user.pk:
            row.user, row.created_by, row.unlinked_at = user, actor, None
            row.save(update_fields=['user', 'created_by', 'unlinked_at'])
        touched = set(changes['organizations_lead'].values_list('pk', flat=True))
        changes['organizations_lead'].update(lead=user)
        changes['opportunities_lead'].update(lead=user)
        for record in list(changes['organizations_support']) + list(changes['opportunities_support']):
            record.support.add(user)
        touched |= set(changes['organizations_support'].values_list('pk', flat=True))
        activity_orgs = set(changes['activities'].values_list('organization_id', flat=True))
        changes['activities'].update(performed_by=user)
        AuditEvent.objects.bulk_create([AuditEvent(actor=actor, organization_id=pk, action='workbook_name.linked',
                                                   changed_fields='lead,support,performed_by' + (',automatic' if automatic else ''))
                                        for pk in touched | activity_orgs])
    return summary


def auto_link():
    """Link every workbook name that exactly matches one active account's full name, unless it was ever linked or unlinked."""
    known = {fold(name) for name in WorkbookNameLink.objects.values_list('name', flat=True)}
    rows = workbook_names()
    people = User.objects.in_bulk({row['suggested_user'] for row in rows if row['suggested_user']})
    linked = []
    for row in rows:
        if row['suggested_user'] and fold(row['name']) not in known:
            user = people[row['suggested_user']]
            try:
                apply_link(row['name'], user, user, automatic=True)
                linked.append(row['name'])
            except IntegrityError:  # Someone else linked it at the same moment.
                pass
    return linked


def auto_link_on_sign_in(sender, request, user, **kwargs):
    # Never stands in the way of signing in.
    try:
        auto_link()
    except Exception:
        logging.getLogger(__name__).exception('Automatic workbook name linking failed')


class LinkRequest(serializers.Serializer):
    name = serializers.CharField(max_length=200)
    user = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True, approved=True), required=False)
    apply = serializers.BooleanField(default=False)

    def validate_name(self, value):
        if fold(value) in NOT_PEOPLE:
            raise serializers.ValidationError('This workbook value is a placeholder, not a person.')
        return value.strip()


class WorkbookNames(APIView):
    permission_classes = [AdministratorOnly]

    def get(self, request):
        return Response(workbook_names())


class WorkbookNameLinkView(APIView):
    """POST {name, user, apply: false} previews; apply: true links and credits the records."""
    permission_classes = [AdministratorOnly]

    def post(self, request):
        data = LinkRequest(data=request.data)
        data.is_valid(raise_exception=True)
        name, user = data.validated_data['name'], data.validated_data.get('user')
        if user is None:
            raise serializers.ValidationError({'user': 'Choose the account to link.'})
        existing = WorkbookNameLink.objects.filter(name__iexact=name, unlinked_at__isnull=True).first()
        if existing and existing.user_id != user.pk:
            raise serializers.ValidationError({'name': f'{name} is linked to {person(existing.user)}. Unlink it first.'})
        if not data.validated_data['apply']:
            return Response({'name': name, 'user': person(user), 'changes': counts(plan(name, user))})
        summary = apply_link(name, user, request.user)
        return Response({'name': name, 'user': person(user), 'changes': summary, 'linked': True})


class WorkbookNameUnlink(APIView):
    """Reverse a link: records credited because of the workbook name go back to the name alone."""
    permission_classes = [AdministratorOnly]

    def post(self, request):
        data = LinkRequest(data=request.data)
        data.is_valid(raise_exception=True)
        link = WorkbookNameLink.objects.filter(name__iexact=data.validated_data['name'], unlinked_at__isnull=True).select_related('user').first()
        if not link:
            raise serializers.ValidationError({'name': 'This name is not linked.'})
        user, name = link.user, link.name
        with transaction.atomic():
            organizations = Organization.objects.filter(matches('legacy_lead', name), lead=user)
            touched = set(organizations.values_list('pk', flat=True))
            organizations.update(lead=None)
            Opportunity.objects.filter(matches('legacy_lead', name), lead=user).update(lead=None)
            for model in (Organization, Opportunity):
                for record in model.objects.filter(support=user):
                    if fold(name) in {fold(n) for n in support_names(record.legacy_support)}:
                        record.support.remove(user)
                        if model is Organization:
                            touched.add(record.pk)
            activities = Activity.objects.filter(matches('legacy_actor', name), performed_by=user)
            touched |= set(activities.values_list('organization_id', flat=True))
            activities.update(performed_by=None)
            AuditEvent.objects.bulk_create([AuditEvent(actor=request.user, organization_id=pk, action='workbook_name.unlinked', changed_fields='lead,support,performed_by')
                                            for pk in touched])
            link.unlinked_at = timezone.now()
            link.save(update_fields=['unlinked_at'])
        return Response({'name': name, 'unlinked': True})
