from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from crm.models import ReportDelivery
from crm.reporting import dispatch_delivery


class Command(BaseCommand):
    help = 'Deliver pending call-report emails. Never retries sent, sending or unknown deliveries.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=20)

    def handle(self, *args, **options):
        if not settings.REPORT_EMAIL_ENABLED:
            raise CommandError('Report email is not configured/enabled. Pending reports are preserved.')
        if not 1 <= options['limit'] <= 100:
            raise CommandError('Use a limit from 1 to 100.')
        ids = list(ReportDelivery.objects.filter(status='pending', transport=settings.REPORT_EMAIL_TRANSPORT).order_by('created_at').values_list('pk', flat=True)[:options['limit']])
        for pk in ids:
            dispatch_delivery(pk)
        self.stdout.write(f'Processed {len(ids)} pending deliveries. Review delivery status for results.')
