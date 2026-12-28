import uuid
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from identity.models import User
from crm.models import Organization, Activity
from crm.services import audit


class Command(BaseCommand):
    help = 'Explicit, repeatable fictional sample data. Does not create usable passwords.'

    @transaction.atomic
    def handle(self, **options):
        if settings.APP_ENV != 'development':
            raise CommandError('Sample data is restricted to development.')
        users = []
        for username, name, role in [('demo.contributor', 'Alex Morgan', 'contributor'), ('demo.viewer', 'Jamie Chen', 'viewer'), ('demo.admin', 'Robin Ellis', 'administrator')]:
            user, created = User.objects.get_or_create(username=username, defaults={'email': username + '@example.invalid', 'first_name': name.split()[0], 'last_name': name.split()[1], 'role': role, 'approved': True})
            if created:
                user.set_unusable_password()
                user.save()
            users.append(user)
        for index, name in enumerate(['Alder Industrial Group', 'Cedar Ridge Manufacturing', 'Harbor Process Systems', 'Northfield Materials', 'Westhaven Infrastructure']):
            owner = users[index % 2]
            organization, created = Organization.objects.get_or_create(id=uuid.uuid5(uuid.NAMESPACE_DNS, 'crm-demo-' + str(index)), defaults={'name': name, 'website': 'https://example.com', 'owner': owner, 'created_by': users[0], 'updated_by': users[0]})
            if created:
                audit(users[0], organization, 'organization.created', ['name', 'website', 'owner'])
                Activity.objects.create(organization=organization, author=users[0], activity_type='email', occurred_at=timezone.now(), notes='Fictional sample: initial commercial introduction sent. Follow up on energy requirements.', request_id=uuid.uuid4())
                audit(users[0], organization, 'activity.created', ['activity_type', 'occurred_at', 'notes'])
        self.stdout.write('Fictional sample data loaded. Set your own development password with manage_user --set-password.')
