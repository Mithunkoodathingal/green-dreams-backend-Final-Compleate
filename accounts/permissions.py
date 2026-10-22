"""Role rules. These are the authoritative server-side versions of src/lib/access.ts."""
from rest_framework.permissions import BasePermission

from .models import Role

KNOWN_ROLES = {r.value for r in Role}
ADMINS = {Role.SUPER_ADMIN, Role.MANAGER}


def role_of(user):
    role = getattr(user, "role", None)
    return role if user and user.is_authenticated and user.is_active and role in KNOWN_ROLES else None


def is_admin(user):
    return role_of(user) in ADMINS


def is_super_admin(user):
    return role_of(user) == Role.SUPER_ADMIN


class KnownRole(BasePermission):
    """Any signed-in staff member with a recognised role. Unknown roles are denied."""
    def has_permission(self, request, view):
        return role_of(request.user) is not None


class AdminOrReadOnly(BasePermission):
    """Everyone with a role may read (data is scoped elsewhere); only SA/M may write."""
    def has_permission(self, request, view):
        if role_of(request.user) is None:
            return False
        return request.method in ("GET", "HEAD", "OPTIONS") or is_admin(request.user)


class SuperAdminOnly(BasePermission):
    def has_permission(self, request, view):
        return is_super_admin(request.user)
