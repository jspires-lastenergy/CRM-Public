import re
from django.conf import settings
from django.db import migrations, models

PATTERN = re.compile(r'ORG-(\d+)')


def assign_ids(apps, schema_editor):
    """Give each organization its Deal Tracker ID: the imported one where known, otherwise the next free ORG number."""
    Organization = apps.get_model('crm', 'Organization')
    Opportunity = apps.get_model('crm', 'Opportunity')
    organizations = list(Organization._base_manager.order_by('created_at', 'id'))
    from_rows = {}
    for org_id, external_id in Opportunity._base_manager.exclude(external_id='').order_by('created_at', 'external_id').values_list('organization_id', 'external_id'):
        from_rows.setdefault(org_id, []).append(external_id)
    taken, chosen = set(), {}
    for org in organizations:
        for candidate in [*from_rows.get(org.pk, []), str((org.legacy_fields or {}).get('ID') or '').strip()]:
            if candidate and candidate not in taken and len(candidate) <= 40:
                chosen[org.pk] = candidate
                taken.add(candidate)
                break
    numbers = [int(m[1]) for v in [*taken, *(x for ids in from_rows.values() for x in ids)] if (m := PATTERN.fullmatch(v))]
    number = max(numbers, default=0)
    for org in organizations:
        if org.pk not in chosen:
            number += 1
            chosen[org.pk] = f'ORG-{number:03d}'
        org.tracker_id = chosen[org.pk]
    Organization._base_manager.bulk_update(organizations, ['tracker_id'], batch_size=500)


class Migration(migrations.Migration):

    dependencies = [
        ('crm', '0015_promote_opportunity_fields'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='organization',
            name='tracker_id',
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.RunPython(assign_ids, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='organization',
            constraint=models.UniqueConstraint(condition=models.Q(('tracker_id', ''), _negated=True), fields=('tracker_id',), name='organization_tracker_id'),
        ),
    ]
