import time
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Stage emails forwarded to the CRM mailbox in Email Staging. Use --loop SECONDS to keep polling.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=50)
        parser.add_argument('--loop', type=int, default=0, help='Poll every N seconds (minimum 60) instead of once.')

    def handle(self, *args, **options):
        if not settings.INTAKE_IMAP_ENABLED:
            if options['loop']:
                self.stdout.write('Intake mailbox is not enabled (INTAKE_IMAP_ENABLED=false); the poller is idle.')
                return
            raise CommandError('Intake mailbox is not enabled. Set INTAKE_IMAP_ENABLED=true with the mailbox credentials.')
        from crm.mailbox import poll
        if options['loop'] and options['loop'] < 60:
            raise CommandError('Poll no more often than every 60 seconds.')
        while True:
            try:
                counts = poll(limit=options['limit'])
                self.stdout.write(f"Intake mailbox: {counts['staged']} staged, {counts['duplicate']} already staged, {counts['rejected']} not staged.")
            except Exception as error:  # A failed poll is reported and retried; credentials never appear in the message.
                if not options['loop']:
                    raise CommandError(f'Intake mailbox poll failed: {type(error).__name__}: {error}') from None
                self.stderr.write(f'Intake mailbox poll failed: {type(error).__name__}: {error}')
            if not options['loop']:
                return
            time.sleep(options['loop'])
