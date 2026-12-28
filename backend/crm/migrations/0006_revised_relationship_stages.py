from django.db import migrations


def revise_stages(apps, schema_editor):
    Stage = apps.get_model('crm', 'RelationshipStage')
    Organization = apps.get_model('crm', 'Organization')
    History = apps.get_model('crm', 'StageHistory')
    labels = [('unclassified', 'N/A', False), ('outreach', 'Reached Out', False), ('engaged', 'Engaged', False), ('not-interested', 'Not Interested', True), ('qualified', 'Qualified', False), ('closed', 'Closed', True), ('on-hold', 'On Hold', False)]
    for position, (key, name, closed) in enumerate(labels):
        Stage.objects.update_or_create(key=key, defaults={'name': name, 'position': position, 'is_closed': closed, 'is_active': True})
    # Preserve the old stage and historical references without offering it for new edits.
    Stage.objects.filter(key='target').update(is_active=False)
    for org in Organization.objects.filter(stage_id='target'):
        History.objects.create(organization_id=org.pk, previous_stage_id='target', stage_id='unclassified', actor_id=org.updated_by_id)
        org.stage_id = 'unclassified'
        org.version += 1
        org.save(update_fields=['stage', 'version'])


class Migration(migrations.Migration):
    dependencies = [('crm', '0005_activity_direction_activity_internal_attendees_and_more')]
    operations = [migrations.RunPython(revise_stages, reverse_code=migrations.RunPython.noop)]
