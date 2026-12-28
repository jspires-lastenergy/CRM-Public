from django.db import migrations


def forwards(apps, schema_editor):
    # Organizations become the tracked record: copy each one's opportunity fields onto it.
    from crm.promote import promote
    Organization = apps.get_model('crm', 'Organization')
    Opportunity = apps.get_model('crm', 'Opportunity')
    by_org = {}
    for item in Opportunity.objects.filter(deleted_at__isnull=True).order_by('created_at', 'id'):
        by_org.setdefault(item.organization_id, []).append(item)
    for organization in Organization.objects.filter(pk__in=list(by_org)):
        support = promote(organization, by_org[organization.pk], take_stage=True)
        organization.save()
        if support:
            organization.support.add(*support)


class Migration(migrations.Migration):
    dependencies = [('crm', '0014_organization_deal_fields')]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
