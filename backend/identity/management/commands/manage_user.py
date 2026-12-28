from getpass import getpass
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from identity.access import access_transaction
from allauth.socialaccount.models import SocialAccount
from identity.models import User


class Command(BaseCommand):
    help = 'Operator-only user provisioning. Run only through administrator-controlled server access.'

    def add_arguments(self, parser):
        parser.add_argument('username')
        parser.add_argument('--email')
        parser.add_argument('--name')
        parser.add_argument('--role', choices=User.Role.values)
        parser.add_argument('--google-sub')
        parser.add_argument('--set-password', action='store_true')
        parser.add_argument('--disable', action='store_true')
        parser.add_argument('--enable', action='store_true')
        parser.add_argument('--allow-last-admin-change', action='store_true', help='Explicit operator recovery override; may leave no active application administrator.')

    @access_transaction()
    def handle(self, username, **options):
        user = User.objects.select_for_update().filter(username=username).first()
        new = user is None
        was_admin = bool(user and user.role == User.Role.ADMIN and user.approved and user.is_active)
        if new:
            if not options['email'] or not options['role']:
                raise CommandError('New users require --email and --role.')
            user = User(username=username, email=options['email'].lower(), role=options['role'], approved=True)
            user.set_unusable_password()
        if options['email']:
            user.email = options['email'].lower()
        if options['name']:
            parts = options['name'].split(' ', 1)
            user.first_name, user.last_name = parts[0], parts[1] if len(parts) > 1 else ''
        if options['role']:
            user.role = options['role']
        if options['disable']:
            user.is_active = False
        if options['enable']:
            user.is_active = True
            user.approved = True
        remains_admin = user.role == User.Role.ADMIN and user.approved and user.is_active
        if was_admin and not remains_admin and not options['allow_last_admin_change']:
            if not User.objects.filter(role=User.Role.ADMIN, approved=True, is_active=True).exclude(pk=user.pk).exists():
                raise CommandError('Keep an active administrator. For deliberate recovery only, use --allow-last-admin-change.')
        if options['set_password']:
            from django.conf import settings
            if settings.APP_ENV != 'development' or not settings.DEV_LOGIN_ENABLED:
                raise CommandError('Password login is only available in explicitly enabled development.')
            password = getpass('New password: ')
            if password != getpass('Repeat password: '):
                raise CommandError('Passwords did not match.')
            try:
                validate_password(password, user)
            except ValidationError as error:
                raise CommandError('; '.join(error.messages))
            user.set_password(password)
        if not new:
            user.access_version += 1
        user.full_clean()
        user.save()
        if options['google_sub']:
            sub = options['google_sub']
            if not sub.isdigit():
                raise CommandError('Supply the verified numeric Google subject ID from IT.')
            existing = SocialAccount.objects.filter(provider='google', uid=sub).first()
            if existing and existing.user_id != user.pk:
                raise CommandError('That Google identity is already assigned.')
            if SocialAccount.objects.filter(user=user, provider='google').exclude(uid=sub).exists():
                raise CommandError('User already has a different Google identity. Investigate before changing it.')
            SocialAccount.objects.get_or_create(user=user, provider='google', uid=sub)
        self.stdout.write(self.style.SUCCESS('User updated. No credentials printed.'))
