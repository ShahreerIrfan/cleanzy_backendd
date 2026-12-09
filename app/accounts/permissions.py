from rest_framework.permissions import BasePermission

from .security import ADMIN_ROLES


class IsPortalAdmin(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user.is_authenticated and request.user.role in ADMIN_ROLES)
