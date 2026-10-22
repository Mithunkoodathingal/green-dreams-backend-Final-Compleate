"""Business rules: hierarchy validation, invoice totals, idempotent collections and payments.

The browser never decides prices, totals, balances or who may see a record — these functions do.
"""
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError

from accounts.models import Role
from accounts.permissions import is_admin, role_of
from geography.models import Panchayath, Ward

from .models import (ACTIVE, FREQUENCY_CHOICES, PAYMENT_METHODS, AuditLog, Brand, Category, Collection,
                     CollectionLine, Customer, Payment, Rate, Route, Settings)
from .scoping import scope_for

CENT = Decimal("0.01")
OFFLINE_WINDOW = timedelta(days=7)


def money(x):
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


def dec(value, field):
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError):
        raise ValidationError({field: "Enter a number."})
    if not d.is_finite():
        raise ValidationError({field: "Enter a number."})
    return d


def text(data, field, required=True, max_len=200):
    v = str(data.get(field) or "").strip()
    if required and not v:
        raise ValidationError({field: "This field is required."})
    if len(v) > max_len:
        raise ValidationError({field: f"Maximum {max_len} characters."})
    return v


def calculate_totals(lines, cgst_rate, sgst_rate):
    """Same rounding as the frontend's calculateTotals: per-line round, then tax on gross."""
    gross = money(sum((money(l["weight"] * l["rate"]) for l in lines), Decimal("0")))
    cgst = money(gross * cgst_rate / 100)
    sgst = money(gross * sgst_rate / 100)
    return {"gross": gross, "cgst": cgst, "sgst": sgst, "net": money(gross + cgst + sgst)}


# --------------------------------------------------------------------------- hierarchy
def validate_placement(panchayath_id, ward_id, route_id):
    try:
        p = Panchayath.objects.get(id=panchayath_id, is_active=True)
    except (Panchayath.DoesNotExist, ValueError, Exception):
        raise ValidationError({"panchayathId": "Select an active Panchayath."})
    try:
        w = Ward.objects.get(id=ward_id, is_active=True)
    except Exception:
        raise ValidationError({"wardId": "Select an active ward."})
    if w.panchayath_id != p.id:
        raise ValidationError({"wardId": "This ward does not belong to the selected Panchayath."})
    try:
        r = Route.objects.get(id=route_id, is_active=True)
    except Exception:
        raise ValidationError({"routeId": "Select an active route."})
    if not r.wards.filter(id=w.id).exists():
        raise ValidationError({"routeId": "This route does not cover the selected ward."})
    return p, w, r


# --------------------------------------------------------------------------- customers
def _customer_fields(data, partial=False):
    out = {}
    spec = {"name": 150, "mobile": 15, "house": 150, "address": 1000}
    for f, n in spec.items():
        if not partial or f in data:
            out[f] = text(data, f, max_len=n)
    for f, n in {"alternate": 15, "district": 80, "type": 40, "remarks": 2000}.items():
        if f in data:
            out[f] = text(data, f, required=False, max_len=n)
    if "mobile" in out and not (out["mobile"].isdigit() and len(out["mobile"]) == 10 and out["mobile"][0] in "6789"):
        raise ValidationError({"mobile": "Enter a valid 10-digit Indian mobile number."})
    if out.get("alternate") and not (out["alternate"].isdigit() and len(out["alternate"]) == 10):
        raise ValidationError({"alternate": "Enter a valid 10-digit mobile number."})
    if "frequency" in data:
        if data["frequency"] not in dict(FREQUENCY_CHOICES):
            raise ValidationError({"frequency": "Choose Weekly, Monthly or Other."})
        out["frequency"] = data["frequency"]
    if "status" in data:
        if data["status"] not in (ACTIVE, "Inactive"):
            raise ValidationError({"status": "Choose Active or Inactive."})
        out["status"] = data["status"]
    for f in ("latitude", "longitude"):
        if data.get(f) not in (None, ""):
            v = float(dec(data[f], f))
            if (f == "latitude" and not -90 <= v <= 90) or (f == "longitude" and not -180 <= v <= 180):
                raise ValidationError({f: "Out of range."})
            out[f] = v
    return out


@transaction.atomic
def create_customer(user, data):
    role = role_of(user)
    if role not in (Role.SUPER_ADMIN, Role.MANAGER, Role.AGENT):
        raise PermissionDenied("You cannot register customers.")
    fields = _customer_fields(data)
    p, w, r = validate_placement(data.get("panchayathId"), data.get("wardId"), data.get("routeId"))
    if role == Role.AGENT and r.agent_id != user.id:
        raise PermissionDenied("You can only register customers on your assigned routes.")
    if role == Role.AGENT:
        fields.pop("status", None)
    c = Customer.objects.create(panchayath=p, ward=w, route=r, created_by=user, **fields)
    AuditLog.record(user, f"Registered customer {c.id}")
    return c


@transaction.atomic
def update_customer(user, customer, data):
    if not is_admin(user):
        raise PermissionDenied("Only Super Admin or Manager can edit customers.")
    fields = _customer_fields(data, partial=True)
    if {"panchayathId", "wardId", "routeId"} & set(data):
        p, w, r = validate_placement(data.get("panchayathId", customer.panchayath_id),
                                     data.get("wardId", customer.ward_id), data.get("routeId", customer.route_id))
        customer.panchayath, customer.ward, customer.route = p, w, r
    for k, v in fields.items():
        setattr(customer, k, v)
    customer.save()
    AuditLog.record(user, f"Updated customer {customer.id}")
    return customer


def lookup_qr(user, raw):
    raw = str(raw or "").strip()
    token = raw[len("gd:household:"):] if raw.startswith("gd:household:") else raw
    if not token.startswith("GD-QR-") or len(token) > 86:
        raise ValidationError({"token": "This is not a Green Dreams household QR card."})
    c = scope_for(user).customers().filter(qr=token).first()
    if not c:
        raise NotFound("No customer found for this QR card on your assigned routes. It may have been reissued.")
    if c.status != ACTIVE:
        raise ValidationError({"token": f"{c.id} is inactive. Collections cannot be recorded."})
    return c


@transaction.atomic
def reissue_qr(user, customer):
    if not is_admin(user):
        raise PermissionDenied("Only Super Admin or Manager can reissue QR cards.")
    customer.qr = ""
    customer.save()
    AuditLog.record(user, f"Reissued QR card for {customer.id}")
    return customer


# --------------------------------------------------------------------------- collections
def _allowed_rates(settings):
    rates = {money(v) for v in Rate.objects.filter(is_active=True).values_list("value", flat=True)}
    if settings.rate:
        rates.add(money(settings.rate))
    return rates


def _collection_date(raw):
    now = timezone.now()
    if not raw:
        return now
    d = parse_datetime(str(raw))
    if d is None:
        raise ValidationError({"date": "Invalid date."})
    if timezone.is_naive(d):
        d = timezone.make_aware(d)
    if d > now + timedelta(minutes=5) or d < now - OFFLINE_WINDOW:
        raise ValidationError({"date": "Collection date must be within the last 7 days."})
    return d


def create_collection(user, data, idempotency_key=None):
    """Returns (collection, created). Replaying the same client ID returns the original record."""
    role = role_of(user)
    if role not in (Role.SUPER_ADMIN, Role.MANAGER, Role.AGENT):
        raise PermissionDenied("You cannot record collections.")
    client_id = str(idempotency_key or data.get("clientId") or "").strip()
    if not client_id or len(client_id) > 80:
        raise ValidationError({"clientId": "A client transaction ID (Idempotency-Key) is required."})
    if data.get("clientId") and idempotency_key and data["clientId"] != idempotency_key:
        raise ValidationError({"clientId": "Idempotency-Key header and clientId differ."})

    existing = Collection.objects.filter(client_id=client_id).first()
    if existing:
        if role == Role.AGENT and existing.agent_id != user.id:
            raise ValidationError({"clientId": "This transaction ID is already used."})
        return existing, False

    customer = scope_for(user).customers().filter(id=data.get("customerId")).first()
    if not customer:
        raise ValidationError({"customerId": "Customer not found on your assigned routes."})
    if customer.status != ACTIVE:
        raise ValidationError({"customerId": f"{customer.id} is inactive. Collections cannot be recorded."})

    if role == Role.AGENT:
        agent = user
    else:
        from django.contrib.auth import get_user_model
        agent_id = data.get("agentId") or customer.route.agent_id
        agent = get_user_model().objects.filter(id=agent_id, role=Role.AGENT, is_active=True).first() if agent_id else None
        if not agent:
            raise ValidationError({"agentId": "Select an active collection agent."})

    settings = Settings.load()
    allowed_rates = _allowed_rates(settings)
    if not allowed_rates:
        raise ValidationError({"rate": "No rate is configured. A Super Admin must set rates first."})
    categories = set(Category.objects.filter(is_active=True).values_list("name", flat=True))
    brands = set(Brand.objects.filter(is_active=True).values_list("name", flat=True))
    raw_lines = data.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines or len(raw_lines) > 50:
        raise ValidationError({"lines": "Add at least one waste item."})
    lines = []
    for i, l in enumerate(raw_lines):
        if not isinstance(l, dict):
            raise ValidationError({"lines": f"Item {i + 1} is invalid."})
        if l.get("category") not in categories:
            raise ValidationError({"lines": f"Item {i + 1}: unknown or inactive category."})
        if l.get("brand") not in brands:
            raise ValidationError({"lines": f"Item {i + 1}: unknown or inactive brand."})
        weight = dec(l.get("weight"), "weight").quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        if weight <= 0 or weight > 1000:
            raise ValidationError({"lines": f"Item {i + 1}: weight must be between 0.001 and 1000 kg."})
        rate = money(dec(l.get("rate"), "rate"))
        if rate not in allowed_rates:
            raise ValidationError({"lines": f"Item {i + 1}: rate ₹{rate} is not an approved rate."})
        lines.append({"category": l["category"], "brand": l["brand"], "weight": weight, "rate": rate})

    totals = calculate_totals(lines, settings.cgst, settings.sgst)
    paid = money(dec(data.get("paid") or 0, "paid"))
    if paid < 0 or paid > totals["net"]:
        raise ValidationError({"paid": "Amount received must be between 0 and the invoice total."})
    method = data.get("method") or "Pending"
    if paid > 0 and method not in PAYMENT_METHODS:
        raise ValidationError({"method": f"Choose one of: {', '.join(PAYMENT_METHODS)}."})
    reference = text(data, "reference", required=False, max_len=120)
    if paid > 0 and method != "Cash" and not reference:
        raise ValidationError({"reference": "A reference is required for non-cash payments."})
    if paid == 0:
        method = "Pending"

    try:
        with transaction.atomic():
            col = Collection.objects.create(
                client_id=client_id, customer=customer, agent=agent, agent_name=agent.display_name,
                panchayath_id_snap=str(customer.panchayath_id), panchayath_name=customer.panchayath.name,
                ward_id_snap=str(customer.ward_id), ward_name=customer.ward.label,
                route_id_snap=str(customer.route_id), route_name=customer.route.name,
                date=_collection_date(data.get("date")), cgst_rate=settings.cgst, sgst_rate=settings.sgst,
                paid_at_pickup=paid, method=method, reference=reference, **totals,
            )
            CollectionLine.objects.bulk_create([
                CollectionLine(collection=col, amount=money(l["weight"] * l["rate"]), **l) for l in lines
            ])
            AuditLog.record(user, f"Recorded collection {col.id} for {customer.id} (₹{totals['net']})")
    except IntegrityError:
        # A concurrent retry with the same client ID won the race.
        return Collection.objects.get(client_id=client_id), False
    return col, True


# --------------------------------------------------------------------------- payments
def record_payment(user, data, idempotency_key=None):
    """Manual receipt against one invoice. Returns (payment, created)."""
    role = role_of(user)
    if role not in (Role.SUPER_ADMIN, Role.MANAGER, Role.AGENT):
        raise PermissionDenied("You cannot record payments.")
    pid = str(idempotency_key or data.get("id") or "").strip()
    if not pid or len(pid) > 80:
        raise ValidationError({"id": "A client payment ID (Idempotency-Key) is required."})
    existing = Payment.objects.filter(id=pid).first()
    if existing:
        if existing.collection_id != data.get("collectionId"):
            raise ValidationError({"id": "This payment ID is already used for another invoice."})
        return existing, False

    amount = money(dec(data.get("amount"), "amount"))
    method = data.get("method")
    if method not in PAYMENT_METHODS:
        raise ValidationError({"method": f"Choose one of: {', '.join(PAYMENT_METHODS)}."})
    reference = text(data, "reference", required=False, max_len=120)
    if method != "Cash" and not reference:
        raise ValidationError({"reference": "A reference is required for non-cash payments."})
    try:
        with transaction.atomic():
            col = scope_for(user).collections().select_for_update().filter(id=data.get("collectionId")).first()
            if not col:
                raise ValidationError({"collectionId": "Invoice not found."})
            if data.get("customerId") and data["customerId"] != col.customer_id:
                raise ValidationError({"customerId": "Invoice does not belong to this customer."})
            if amount <= 0 or amount > col.balance:
                raise ValidationError({"amount": f"Amount must be between ₹0.01 and the outstanding ₹{col.balance}."})
            p = Payment.objects.create(id=pid, customer=col.customer, collection=col, amount=amount,
                                       method=method, reference=reference, recorded_by=user)
            AuditLog.record(user, f"Recorded {method} payment ₹{amount} against {col.id}")
    except IntegrityError:
        return Payment.objects.get(id=pid), False
    return p, True


# --------------------------------------------------------------------------- ledger
def customer_ledger(customer, collections):
    """Running-balance ledger: invoice = debit; pickup receipt and later payments = credits."""
    entries = []
    for c in collections:
        entries.append((c.date, 0, {"date": c.date.isoformat(), "type": "Invoice", "reference": c.id,
                                    "debit": c.net, "credit": Decimal("0")}))
        if c.paid_at_pickup > 0:
            entries.append((c.date, 1, {"date": c.date.isoformat(), "type": f"Receipt ({c.method})",
                                        "reference": c.reference or c.id, "debit": Decimal("0"), "credit": c.paid_at_pickup}))
        for p in c.payments.all():
            entries.append((p.date, 2, {"date": p.date.isoformat(), "type": f"Payment ({p.method})",
                                        "reference": p.reference or p.id, "invoice": c.id,
                                        "debit": Decimal("0"), "credit": p.amount}))
    entries.sort(key=lambda e: (e[0], e[1]))
    balance = Decimal("0")
    rows = []
    for _, _, e in entries:
        balance += e["debit"] - e["credit"]
        rows.append({**e, "debit": float(e["debit"]), "credit": float(e["credit"]), "balance": float(balance)})
    return {"customerId": customer.id, "entries": rows, "outstanding": float(max(balance, Decimal("0")))}
