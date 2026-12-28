from .models import AuditEvent


def audit(user, organization, action, fields):
    AuditEvent.objects.create(actor=user, organization=organization, action=action, changed_fields=','.join(sorted(fields)))
