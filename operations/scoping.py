"""Single server-side visibility rule (mirrors scopeData in the frontend's src/lib/access.ts).

Collection Agent  : assigned routes, customers on those routes, own collections and their payments.
Panchayath User   : assigned Panchayath only. No assignment => nothing.
Super Admin/Manager: whole organisation.
Unknown role      : nothing.
"""
from django.contrib.auth import get_user_model

from accounts.models import Role
from accounts.permissions import role_of
from geography.models import Panchayath, Ward

from .models import Collection, Customer, Payment, Route


class Scope:
    def __init__(self, user):
        self.user = user
        self.role = role_of(user)

    # -- helpers
    @property
    def is_org(self):
        return self.role in (Role.SUPER_ADMIN, Role.MANAGER)

    @property
    def pid(self):
        return self.user.panchayath_id if self.role == Role.PANCHAYATH_USER else None

    @property
    def blocked(self):
        if self.role == Role.AGENT and not Route.objects.filter(agent=self.user).exists():
            return "No routes are assigned to you yet. Ask a manager to assign a route."
        if self.role == Role.PANCHAYATH_USER and not self.pid:
            return "No Panchayath is assigned to your account. An administrator must assign one before you can view records."
        if self.role is None:
            return "Your account has no recognised role."
        return None

    # -- querysets
    def routes(self):
        qs = Route.objects.prefetch_related("wards").select_related("agent")
        if self.is_org:
            return qs
        if self.role == Role.AGENT:
            return qs.filter(agent=self.user)
        if self.pid:
            return qs.filter(wards__panchayath_id=self.pid).distinct()
        return qs.none()

    def wards(self):
        if self.is_org:
            return Ward.objects.all()
        if self.role == Role.AGENT:
            return Ward.objects.filter(routes__agent=self.user).distinct()
        if self.pid:
            return Ward.objects.filter(panchayath_id=self.pid)
        return Ward.objects.none()

    def ward_id_set(self):
        return None if self.is_org else set(self.wards().values_list("id", flat=True))

    def panchayaths(self):
        if self.is_org:
            return Panchayath.objects.all()
        if self.role == Role.AGENT:
            return Panchayath.objects.filter(wards__in=self.wards()).distinct()
        if self.pid:
            return Panchayath.objects.filter(id=self.pid)
        return Panchayath.objects.none()

    def customers(self):
        qs = Customer.objects.select_related("panchayath", "ward", "route")
        if self.is_org:
            return qs
        if self.role == Role.AGENT:
            return qs.filter(route__agent=self.user)
        if self.pid:
            return qs.filter(panchayath_id=self.pid)
        return qs.none()

    def collections(self):
        qs = Collection.objects.prefetch_related("lines", "payments")
        if self.is_org:
            return qs
        if self.role == Role.AGENT:
            return qs.filter(agent=self.user)
        if self.pid:
            return qs.filter(panchayath_id_snap=str(self.pid))
        return qs.none()

    def payments(self):
        if self.is_org:
            return Payment.objects.all()
        return Payment.objects.filter(collection__in=self.collections())

    def agents(self):
        User = get_user_model()
        qs = User.objects.filter(role=Role.AGENT)
        if self.is_org:
            return qs
        if self.role == Role.AGENT:
            return qs.filter(id=self.user.id)
        if self.pid:
            return qs.filter(routes__in=self.routes()).distinct()
        return qs.none()


def scope_for(user):
    return Scope(user)
