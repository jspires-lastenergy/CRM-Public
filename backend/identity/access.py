from contextlib import contextmanager
from django.db import connection, transaction
from rest_framework.exceptions import PermissionDenied
from .models import User
from .permissions import capabilities


@contextmanager
def access_transaction():
    # Serialize access mutations, including concurrent last-admin removals and invite acceptance.
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [771245019])
        yield


def current_administrator(actor):
    user = User.objects.get(pk=actor.pk)
    if 'user.manage' not in capabilities(user):
        raise PermissionDenied('Administrator access is required.')
    return user
