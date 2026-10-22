"""Converts models to the exact JSON shapes the Green Dreams frontend uses (camelCase, string IDs, numeric money)."""
from accounts.models import Role


def num(d):
    return float(d) if d is not None else None


def status(active):
    return "Active" if active else "Inactive"


def customer_out(c):
    out = {
        "id": c.id, "name": c.name, "mobile": c.mobile, "house": c.house, "address": c.address,
        "district": c.district, "panchayathId": str(c.panchayath_id), "wardId": str(c.ward_id),
        "routeId": str(c.route_id), "panchayath": c.panchayath.name, "ward": c.ward.label,
        "route": c.route.name, "type": c.type, "frequency": c.frequency, "status": c.status,
        "registered": c.registered.isoformat(), "qr": c.qr,
    }
    if c.alternate:
        out["alternate"] = c.alternate
    if c.latitude is not None and c.longitude is not None:
        out["latitude"], out["longitude"] = c.latitude, c.longitude
    if c.remarks:
        out["remarks"] = c.remarks
    return out


def collection_out(c):
    paid = c.paid
    out = {
        "id": c.id, "clientId": c.client_id, "customerId": c.customer_id,
        "customerName": c.customer.name, "agent": c.agent_name, "agentId": str(c.agent_id),
        "panchayathId": c.panchayath_id_snap, "wardId": c.ward_id_snap, "routeId": c.route_id_snap,
        "panchayath": c.panchayath_name, "ward": c.ward_name, "route": c.route_name,
        "date": c.date.isoformat(),
        "lines": [{"category": l.category, "brand": l.brand, "weight": num(l.weight), "rate": num(l.rate)} for l in c.lines.all()],
        "gross": num(c.gross), "cgst": num(c.cgst), "sgst": num(c.sgst), "net": num(c.net),
        "paid": num(paid), "method": c.method,
        "verification": "Not required (deferred)", "sync": "Synced",
        "invoice": "Paid" if paid >= c.net else "Partially Paid" if paid > 0 else "Pending",
    }
    if c.reference:
        out["reference"] = c.reference
    return out


def payment_out(p):
    return {"id": p.id, "customerId": p.customer_id, "collectionId": p.collection_id, "amount": num(p.amount),
            "method": p.method, "reference": p.reference, "date": p.date.isoformat()}


def master_out(m, **extra):
    out = {"id": str(m.id), "name": m.name, "status": status(m.is_active)}
    if getattr(m, "detail", ""):
        out["detail"] = m.detail
    out.update(extra)
    return out


def rate_out(r):
    return master_out(r, value=num(r.value))


def panchayath_master(p):
    return {"id": str(p.id), "name": p.name, "status": status(p.is_active), "detail": f"{p.district}, {p.state} · Code {p.code}"}


def ward_master(w):
    return {"id": str(w.id), "name": w.label, "wardNo": f"{w.number:02d}", "location": w.location_name,
            "panchayathId": str(w.panchayath_id), "status": status(w.is_active)}


def route_out(r, allowed_ward_ids=None):
    wards = [w for w in r.wards.all() if allowed_ward_ids is None or w.id in allowed_ward_ids]
    out = master_out(r, wardIds=[str(w.id) for w in wards],
                     panchayathIds=sorted({str(w.panchayath_id) for w in wards}))
    if r.agent_id:
        out["agentId"] = str(r.agent_id)
    return out


def agent_out(u):
    out = {"id": str(u.id), "name": u.display_name, "status": status(u.is_active)}
    if u.detail:
        out["detail"] = u.detail
    return out


def panchayath_user_out(u):
    out = {"id": str(u.id), "name": u.display_name, "mobile": u.mobile, "username": u.username,
           "status": status(u.is_active), "panchayathId": str(u.panchayath_id or ""),
           "created": u.date_joined.date().isoformat()}
    if u.email:
        out["email"] = u.email
    return out


def audit_out(a):
    return {"id": str(a.id), "date": a.date.isoformat(), "action": a.action, "actor": a.actor}


def settings_out(s):
    return {"cgst": num(s.cgst), "sgst": num(s.sgst), "rate": num(s.rate), "distance": s.distance}


def enquiry_out(e):
    return {"id": str(e.id), "kind": e.kind, "name": e.name, "mobile": e.mobile, "email": e.email,
            "address": e.address, "panchayath": e.panchayath, "ward": e.ward, "category": e.category,
            "remarks": e.remarks, "status": e.status, "created": e.created_at.isoformat()}


__all__ = ["Role"]
