import csv
import io
from uuid import UUID
from datetime import datetime, time

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from accounts.models import Role
from accounts.permissions import AdminOrReadOnly, KnownRole, SuperAdminOnly, is_admin, role_of
from geography.models import Panchayath, Ward

from . import output as o
from . import services
from .models import AuditLog, Brand, Category, Enquiry, Rate, Route, Settings
from .scoping import scope_for

User = get_user_model()


def no_store(resp):
    resp["Cache-Control"] = "no-store"
    return resp


class HealthView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"status": "ok"})


# --------------------------------------------------------------------------- workspace
class WorkspaceView(APIView):
    """Everything the operations app needs, already scoped to the signed-in staff member."""
    permission_classes = [KnownRole]

    def get(self, request):
        s = scope_for(request.user)
        allowed = s.ward_id_set()
        org = s.is_org
        data = {
            "customers": [o.customer_out(c) for c in s.customers()],
            "collections": [o.collection_out(c) for c in s.collections().select_related("customer")],
            "payments": [o.payment_out(p) for p in s.payments()],
            "panchayathUsers": [o.panchayath_user_out(u) for u in User.objects.filter(role=Role.PANCHAYATH_USER)] if org else [],
            "audit": [o.audit_out(a) for a in AuditLog.objects.all()[:500]] if org else [],
            "masters": {
                "categories": [o.master_out(m) for m in Category.objects.all()],
                "brands": [o.master_out(m) for m in Brand.objects.all()],
                "panchayaths": [o.panchayath_master(p) for p in s.panchayaths()],
                "wards": [o.ward_master(w) for w in s.wards().select_related("panchayath")],
                "routes": [o.route_out(r, allowed) for r in s.routes()],
                "agents": [o.agent_out(u) for u in s.agents()],
                "rates": [o.rate_out(r) for r in Rate.objects.all()],
            },
            "settings": o.settings_out(Settings.load()),
        }
        if s.blocked:
            data["blocked"] = s.blocked
        return no_store(Response(data))


# --------------------------------------------------------------------------- customers
class CustomerListView(APIView):
    permission_classes = [KnownRole]

    def get(self, request):
        qs = scope_for(request.user).customers()
        q = request.query_params.get("search", "").strip()
        if q:
            from django.db.models import Q
            qs = qs.filter(Q(id__icontains=q) | Q(name__icontains=q) | Q(mobile__icontains=q))
        return no_store(Response([o.customer_out(c) for c in qs]))

    def post(self, request):
        c = services.create_customer(request.user, request.data)
        return Response(o.customer_out(c), status=201)


class CustomerDetailView(APIView):
    permission_classes = [KnownRole]

    def get_object(self, request, pk):
        return get_object_or_404(scope_for(request.user).customers(), id=pk)

    def get(self, request, pk):
        return no_store(Response(o.customer_out(self.get_object(request, pk))))

    def patch(self, request, pk):
        c = services.update_customer(request.user, self.get_object(request, pk), request.data)
        return Response(o.customer_out(c))


class CustomerReissueQRView(APIView):
    permission_classes = [KnownRole]

    def post(self, request, pk):
        c = get_object_or_404(scope_for(request.user).customers(), id=pk)
        return Response(o.customer_out(services.reissue_qr(request.user, c)))


class CustomerLedgerView(APIView):
    permission_classes = [KnownRole]

    def get(self, request, pk):
        if role_of(request.user) == Role.AGENT:
            raise PermissionDenied("Collection agents cannot view customer ledgers.")
        s = scope_for(request.user)
        c = get_object_or_404(s.customers(), id=pk)
        cols = s.collections().filter(customer=c).order_by("date")
        return no_store(Response(services.customer_ledger(c, cols)))


class QRLookupView(APIView):
    permission_classes = [KnownRole]

    def get(self, request):
        c = services.lookup_qr(request.user, request.query_params.get("token") or request.query_params.get("payload"))
        return no_store(Response(o.customer_out(c)))


# --------------------------------------------------------------------------- collections / payments
class CollectionListView(APIView):
    permission_classes = [KnownRole]

    def get(self, request):
        qs = filter_collections(request, scope_for(request.user).collections().select_related("customer"))
        return no_store(Response([o.collection_out(c) for c in qs]))

    def post(self, request):
        col, created = services.create_collection(request.user, request.data, request.headers.get("Idempotency-Key"))
        return Response(o.collection_out(col), status=201 if created else 200)


class CollectionDetailView(APIView):
    """Invoice data. Totals and balances always come from the server."""
    permission_classes = [KnownRole]

    def get(self, request, pk):
        c = get_object_or_404(scope_for(request.user).collections().select_related("customer"), id=pk)
        out = o.collection_out(c)
        out["customer"] = o.customer_out(c.customer)
        out["cgstRate"], out["sgstRate"] = o.num(c.cgst_rate), o.num(c.sgst_rate)
        out["balance"] = o.num(c.balance)
        out["payments"] = [o.payment_out(p) for p in c.payments.all()]
        return no_store(Response(out))


class PaymentListView(APIView):
    permission_classes = [KnownRole]

    def get(self, request):
        qs = scope_for(request.user).payments()
        if cid := request.query_params.get("customer"):
            qs = qs.filter(customer_id=cid)
        return no_store(Response([o.payment_out(p) for p in qs]))

    def post(self, request):
        p, created = services.record_payment(request.user, request.data, request.headers.get("Idempotency-Key"))
        return Response(o.payment_out(p), status=201 if created else 200)


class SyncView(APIView):
    """Offline queue flush. Each record is processed independently and idempotently."""
    permission_classes = [KnownRole]

    def post(self, request):
        results = {"collections": [], "payments": []}
        for kind, fn, key in (("collections", services.create_collection, "clientId"),
                              ("payments", services.record_payment, "id")):
            items = request.data.get(kind) or []
            if not isinstance(items, list) or len(items) > 200:
                raise ValidationError({kind: "Send a list of at most 200 records."})
            for item in items:
                ref = str(item.get(key, "")) if isinstance(item, dict) else ""
                try:
                    obj, created = fn(request.user, item if isinstance(item, dict) else {}, None)
                    results[kind].append({"clientId": ref, "id": obj.id, "status": "created" if created else "duplicate"})
                except (ValidationError, PermissionDenied) as e:
                    results[kind].append({"clientId": ref, "status": "error", "error": e.detail})
        return Response(results)


# --------------------------------------------------------------------------- masters
class SimpleMasterView(APIView):
    """List/create for categories, brands and rates. Reads: any role. Writes: SA/M."""
    permission_classes = [AdminOrReadOnly]
    model = None
    with_value = False

    def out(self, m):
        return o.rate_out(m) if self.with_value else o.master_out(m)

    def apply(self, obj, data, partial):
        if not partial or "name" in data:
            obj.name = services.text(data, "name", max_len=120)
        if "detail" in data:
            obj.detail = services.text(data, "detail", required=False)
        if "status" in data:
            obj.is_active = data["status"] == "Active"
        if self.with_value and (not partial or "value" in data):
            v = services.money(services.dec(data.get("value"), "value"))
            if v <= 0:
                raise ValidationError({"value": "Rate must be greater than zero."})
            obj.value = v
        if self.model.objects.filter(name__iexact=obj.name).exclude(pk=obj.pk).exists():
            raise ValidationError({"name": "This name already exists."})
        obj.save()
        AuditLog.record(self.request.user, f"{'Updated' if partial else 'Created'} {self.model._meta.verbose_name} {obj.name}")
        return obj

    def get(self, request, pk=None):
        if pk:
            return Response(self.out(get_object_or_404(self.model, pk=pk)))
        return Response([self.out(m) for m in self.model.objects.all()])

    def post(self, request):
        return Response(self.out(self.apply(self.model(), request.data, False)), status=201)

    def patch(self, request, pk):
        return Response(self.out(self.apply(get_object_or_404(self.model, pk=pk), request.data, True)))


class CategoryView(SimpleMasterView):
    model = Category


class BrandView(SimpleMasterView):
    model = Brand


class RateView(SimpleMasterView):
    model = Rate
    with_value = True


class RouteView(APIView):
    permission_classes = [AdminOrReadOnly]

    def apply(self, route, data, partial):
        if not partial or "name" in data:
            route.name = services.text(data, "name", max_len=120)
        if "detail" in data:
            route.detail = services.text(data, "detail", required=False)
        if "status" in data:
            if data["status"] not in ("Active", "Inactive"):
                raise ValidationError({"status": "Select Active or Inactive."})
            route.is_active = data["status"] == "Active"
        if "agentId" in data:
            aid = data["agentId"]
            if aid:
                try:
                    aid = UUID(str(aid))
                except (ValueError, TypeError, AttributeError):
                    raise ValidationError({"agentId": "Select an active collection agent."})
            route.agent = User.objects.filter(id=aid, role=Role.AGENT, is_active=True).first() if aid else None
            if aid and not route.agent:
                raise ValidationError({"agentId": "Select an active collection agent."})
        if Route.objects.filter(name__iexact=route.name).exclude(pk=route.pk).exists():
            raise ValidationError({"name": "A route with this name already exists."})
        def uuid_list(field):
            ids = data.get(field)
            if not isinstance(ids, list) or not ids:
                raise ValidationError({field: "Select one or more records."})
            try:
                return {UUID(str(value)) for value in ids}
            except (ValueError, TypeError, AttributeError):
                raise ValidationError({field: "Select valid records."})

        with transaction.atomic():
            wards = list(route.wards.all()) if route.pk and partial else []
            if not partial or "wardIds" in data:
                ids = uuid_list("wardIds")
                wards = list(Ward.objects.filter(id__in=ids, is_active=True, panchayath__is_active=True))
                if len(wards) != len(ids):
                    raise ValidationError({"wardIds": "Select active wards in active Panchayaths."})
            if "panchayathIds" in data:
                pids = uuid_list("panchayathIds")
                if pids != {w.panchayath_id for w in wards}:
                    raise ValidationError({"wardIds": "Every ward must belong to a selected Panchayath; select a ward in each Panchayath."})
            if partial:
                customers = route.customers.filter(status="Active")
                if not route.is_active and customers.exists():
                    raise ValidationError({"status": "Reassign active customers before deactivating this route."})
                if customers.exclude(ward_id__in=[w.id for w in wards]).exists():
                    raise ValidationError({"wardIds": "Reassign active customers before removing their wards."})
            route.save()
            if not partial or "wardIds" in data:
                route.wards.set(wards)
            AuditLog.record(self.request.user, f"Saved route {route.name}")
        return route

    def get(self, request, pk=None):
        s = scope_for(request.user)
        if pk:
            return Response(o.route_out(get_object_or_404(s.routes(), pk=pk), s.ward_id_set()))
        return Response([o.route_out(r, s.ward_id_set()) for r in s.routes()])

    def post(self, request):
        return Response(o.route_out(self.apply(Route(), request.data, False)), status=201)

    def patch(self, request, pk):
        return Response(o.route_out(self.apply(get_object_or_404(Route, pk=pk), request.data, True)))


def _apply_account(user_obj, data, partial, role):
    """Shared create/update for staff accounts managed through the API (agents, Panchayath Users)."""
    if not partial or "name" in data:
        user_obj.full_name = services.text(data, "name", max_len=150)
    if not partial or "username" in data:
        uname = services.text(data, "username", max_len=150) if role == Role.PANCHAYATH_USER else (data.get("username") or str(data.get("email", ""))).strip()
        if User.objects.filter(username__iexact=uname).exclude(pk=user_obj.pk).exists():
            raise ValidationError({"username": "This username is already taken."})
        user_obj.username = uname
    if not partial or "email" in data:
        email = services.text(data, "email", max_len=254).lower()
        if User.objects.filter(email__iexact=email).exclude(pk=user_obj.pk).exists():
            raise ValidationError({"email": "This email is already registered."})
        user_obj.email = email
    if "mobile" in data:
        mobile = services.text(data, "mobile", required=False, max_len=15)
        if mobile and User.objects.filter(mobile=mobile, role=role).exclude(pk=user_obj.pk).exists():
            raise ValidationError({"mobile": "This mobile number is already registered."})
        user_obj.mobile = mobile
    if "detail" in data:
        user_obj.detail = services.text(data, "detail", required=False)
    if "status" in data:
        user_obj.is_active = data["status"] == "Active"
    if role == Role.PANCHAYATH_USER and (not partial or "panchayathId" in data):
        p = Panchayath.objects.filter(id=data.get("panchayathId"), is_active=True).first() if data.get("panchayathId") else None
        if not p:
            raise ValidationError({"panchayathId": "Select an active Panchayath."})
        user_obj.panchayath = p
    user_obj.role = role  # role is fixed by the endpoint and never taken from the request body
    if data.get("password"):
        try:
            validate_password(data["password"], user_obj)
        except DjangoValidationError as e:
            raise ValidationError({"password": list(e.messages)})
        user_obj.set_password(data["password"])
    elif not partial:
        raise ValidationError({"password": "Set an initial password."})
    user_obj.save()
    return user_obj


class AgentView(APIView):
    """Collection agents. Reads are scoped; create/update is Super Admin only."""
    permission_classes = [KnownRole]

    def get(self, request, pk=None):
        qs = scope_for(request.user).agents()
        if pk:
            return Response(o.agent_out(get_object_or_404(qs, pk=pk)))
        return Response([o.agent_out(u) for u in qs])

    def post(self, request):
        if role_of(request.user) != Role.SUPER_ADMIN:
            raise PermissionDenied("Only a Super Admin can create agent accounts.")
        u = _apply_account(User(), request.data, False, Role.AGENT)
        AuditLog.record(request.user, f"Created agent {u.display_name}")
        return Response(o.agent_out(u), status=201)

    def patch(self, request, pk):
        if role_of(request.user) != Role.SUPER_ADMIN:
            raise PermissionDenied("Only a Super Admin can edit agent accounts.")
        u = _apply_account(get_object_or_404(User, pk=pk, role=Role.AGENT), request.data, True, Role.AGENT)
        AuditLog.record(request.user, f"Updated agent {u.display_name}")
        return Response(o.agent_out(u))


class PanchayathUserView(APIView):
    """Panchayath User accounts: Super Admin manages, Manager may view."""
    permission_classes = [KnownRole]

    def get(self, request, pk=None):
        if not is_admin(request.user):
            raise PermissionDenied()
        qs = User.objects.filter(role=Role.PANCHAYATH_USER)
        if pk:
            return Response(o.panchayath_user_out(get_object_or_404(qs, pk=pk)))
        return Response([o.panchayath_user_out(u) for u in qs])

    def post(self, request):
        if role_of(request.user) != Role.SUPER_ADMIN:
            raise PermissionDenied("Only a Super Admin can create Panchayath User accounts.")
        u = _apply_account(User(), request.data, False, Role.PANCHAYATH_USER)
        AuditLog.record(request.user, f"Created Panchayath User {u.username}")
        return Response(o.panchayath_user_out(u), status=201)

    def patch(self, request, pk):
        if role_of(request.user) != Role.SUPER_ADMIN:
            raise PermissionDenied("Only a Super Admin can edit Panchayath User accounts.")
        u = _apply_account(get_object_or_404(User, pk=pk, role=Role.PANCHAYATH_USER), request.data, True, Role.PANCHAYATH_USER)
        AuditLog.record(request.user, f"Updated Panchayath User {u.username}")
        return Response(o.panchayath_user_out(u))


class SettingsView(APIView):
    permission_classes = [KnownRole]

    def get(self, request):
        return Response(o.settings_out(Settings.load()))

    def patch(self, request):
        if role_of(request.user) != Role.SUPER_ADMIN:
            raise PermissionDenied("Only a Super Admin can change settings.")
        s = Settings.load()
        for f in ("cgst", "sgst"):
            if f in request.data:
                v = services.dec(request.data[f], f)
                if not 0 <= v <= 50:
                    raise ValidationError({f: "Enter a percentage between 0 and 50."})
                setattr(s, f, v)
        if "rate" in request.data:
            v = services.money(services.dec(request.data["rate"], "rate"))
            if v <= 0:
                raise ValidationError({"rate": "Rate must be greater than zero."})
            s.rate = v
        if "distance" in request.data:
            v = int(services.dec(request.data["distance"], "distance"))
            if not 10 <= v <= 5000:
                raise ValidationError({"distance": "Enter metres between 10 and 5000."})
            s.distance = v
        s.save()
        AuditLog.record(request.user, "Updated tax/rate settings")
        return Response(o.settings_out(s))

    put = patch


class AuditView(APIView):
    permission_classes = [KnownRole]

    def get(self, request):
        if not is_admin(request.user):
            raise PermissionDenied()
        return no_store(Response([o.audit_out(a) for a in AuditLog.objects.all()[:1000]]))


# --------------------------------------------------------------------------- reports / exports
def _day_bounds(day):
    tz = timezone.get_current_timezone()
    return timezone.make_aware(datetime.combine(day, time.min), tz), timezone.make_aware(datetime.combine(day, time.max), tz)


def filter_collections(request, qs):
    p = request.query_params
    try:
        if p.get("from"):
            qs = qs.filter(date__gte=_day_bounds(datetime.fromisoformat(p["from"]).date())[0])
        if p.get("to"):
            qs = qs.filter(date__lte=_day_bounds(datetime.fromisoformat(p["to"]).date())[1])
    except ValueError:
        raise ValidationError({"date": "Use YYYY-MM-DD."})
    for param, field in (("panchayath", "panchayath_id_snap"), ("ward", "ward_id_snap"),
                         ("route", "route_id_snap"), ("agent", "agent_id"), ("customer", "customer_id")):
        if p.get(param):
            qs = qs.filter(**{field: p[param]})
    return qs


def csv_response(filename, header, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    for r in rows:
        # Neutralise spreadsheet formula injection.
        w.writerow(["'" + str(v) if str(v)[:1] in "=+-@" and not isinstance(v, (int, float)) else v for v in r])
    resp = HttpResponse(buf.getvalue(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return no_store(resp)


class CustomerExportView(APIView):
    permission_classes = [KnownRole]

    def get(self, request):
        if not is_admin(request.user):
            raise PermissionDenied("Only Super Admin or Manager can export customers.")
        rows = [[c.id, c.name, c.mobile, c.house, c.address, c.panchayath.name, c.ward.label, c.route.name,
                 c.type, c.frequency, c.status, c.registered.isoformat()] for c in scope_for(request.user).customers()]
        return csv_response("customers.csv", ["Customer ID", "Name", "Mobile", "House", "Address", "Panchayath",
                                              "Ward", "Route", "Type", "Frequency", "Status", "Registered"], rows)


class CollectionExportView(APIView):
    permission_classes = [KnownRole]

    def get(self, request):
        role = role_of(request.user)
        qs = scope_for(request.user).collections().select_related("customer")
        if role == Role.AGENT:
            start, end = _day_bounds(timezone.localdate())
            qs = qs.filter(date__range=(start, end))  # agents may export only today's (IST) own collections
        elif role == Role.PANCHAYATH_USER:
            raise PermissionDenied("Collection export is not available for Panchayath Users.")
        else:
            qs = filter_collections(request, qs)
        rows = []
        for c in qs:
            paid = c.paid
            rows.append([c.id, timezone.localtime(c.date).strftime("%Y-%m-%d %H:%M"), c.customer_id, c.customer.name,
                         c.agent_name, c.panchayath_name, c.ward_name, c.route_name,
                         float(sum(l.weight for l in c.lines.all())), float(c.gross), float(c.cgst), float(c.sgst),
                         float(c.net), float(paid), float(max(c.net - paid, 0))])
        return csv_response("collections.csv", ["Invoice", "Date", "Customer ID", "Customer", "Agent", "Panchayath",
                                                "Ward", "Route", "Weight (kg)", "Gross", "CGST", "SGST", "Net",
                                                "Paid", "Balance"], rows)


class LedgerExportView(APIView):
    permission_classes = [KnownRole]

    def get(self, request, pk):
        if role_of(request.user) == Role.AGENT:
            raise PermissionDenied()
        s = scope_for(request.user)
        c = get_object_or_404(s.customers(), id=pk)
        led = services.customer_ledger(c, s.collections().filter(customer=c).order_by("date"))
        rows = [[e["date"][:10], e["type"], e.get("invoice", e["reference"]), e["reference"], e["debit"], e["credit"], e["balance"]]
                for e in led["entries"]]
        return csv_response(f"ledger-{c.id}.csv", ["Date", "Type", "Invoice", "Reference", "Debit", "Credit", "Balance"], rows)


class ReportSummaryView(APIView):
    """Filtered KPIs computed from the same filtered set as the collection export."""
    permission_classes = [KnownRole]

    def get(self, request):
        qs = filter_collections(request, scope_for(request.user).collections())
        billed = paid = weight = 0
        count = 0
        for c in qs:
            count += 1
            billed += c.net
            paid += c.paid
            weight += sum(l.weight for l in c.lines.all())
        out = {"collections": count, "weight": float(weight)}
        if role_of(request.user) != Role.AGENT:
            out.update({"billed": float(billed), "paid": float(paid), "outstanding": float(max(billed - paid, 0))})
        return no_store(Response(out))


# --------------------------------------------------------------------------- public website
class PublicFormView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_scope = "public_form"
    kind = "enquiry"

    def get_throttles(self):
        return [ScopedRateThrottle()]

    def post(self, request):
        d = request.data
        if d.get("consent") is not True:
            raise ValidationError({"consent": "Please agree to be contacted about this request."})
        mobile = str(d.get("mobile", ""))
        if not (len(mobile) == 10 and mobile.isdigit() and mobile[0] in "6789"):
            raise ValidationError({"mobile": "Enter a valid 10-digit Indian mobile number."})
        name = services.text(d, "name", max_len=100)
        if len(name) < 2:
            raise ValidationError({"name": "Enter your name."})
        e = Enquiry.objects.create(
            kind=self.kind, name=name, mobile=mobile, email=services.text(d, "email", required=False, max_len=254),
            address=services.text(d, "address", max_len=500), panchayath=services.text(d, "panchayath", max_len=100),
            ward=services.text(d, "ward", required=False, max_len=100), category=services.text(d, "category", max_len=100),
            remarks=services.text(d, "remarks", required=False, max_len=1000),
        )
        return Response({"id": str(e.id), "status": "received"}, status=status.HTTP_201_CREATED)


class CollectionRequestView(PublicFormView):
    kind = "collection"


class EnquiryAdminView(APIView):
    permission_classes = [KnownRole]

    def get(self, request):
        if not is_admin(request.user):
            raise PermissionDenied()
        return no_store(Response([o.enquiry_out(e) for e in Enquiry.objects.all()[:1000]]))

    def patch(self, request, pk):
        if not is_admin(request.user):
            raise PermissionDenied()
        e = get_object_or_404(Enquiry, pk=pk)
        if request.data.get("status") not in ("New", "Contacted", "Closed"):
            raise ValidationError({"status": "Choose New, Contacted or Closed."})
        e.status = request.data["status"]
        e.save(update_fields=["status"])
        return Response(o.enquiry_out(e))
