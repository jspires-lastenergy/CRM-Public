from rest_framework.permissions import BasePermission, SAFE_METHODS

ROLE_CAPABILITIES = {
    'administrator': {'organization.read', 'organization.write', 'activity.write', 'user.manage'},
    'contributor': {'organization.read', 'organization.write', 'activity.write'},
    'viewer': {'organization.read'},
}


def capabilities(user):
    if not user.is_authenticated or not user.is_active or not user.approved:
        return set()
    return ROLE_CAPABILITIES.get(user.role, set())


class AppPermission(BasePermission):
    def has_permission(self, request, view):
        required = getattr(view, 'write_capability', 'organization.write')
        if request.method in SAFE_METHODS:
            required = 'organization.read'
        return required in capabilities(request.user)
