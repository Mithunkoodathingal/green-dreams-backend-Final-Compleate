from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import Role, User
from geography.models import Panchayath, Ward
from operations.models import Brand, Category, Collection, Rate, Route, Settings


class Base(TestCase):
    def setUp(self):
        self.p1 = Panchayath.objects.create(name="Local Body A", code="LBA")
        self.p2 = Panchayath.objects.create(name="Local Body B", code="LBB")
        self.w1 = Ward.objects.create(panchayath=self.p1, number=1)
        self.w2 = Ward.objects.create(panchayath=self.p2, number=1)
        self.sa = self.user("sa@gd.test", Role.SUPER_ADMIN)
        self.mgr = self.user("m@gd.test", Role.MANAGER)
        self.a1 = self.user("a1@gd.test", Role.AGENT)
        self.a2 = self.user("a2@gd.test", Role.AGENT)
        self.pu = self.user("p@gd.test", Role.PANCHAYATH_USER, panchayath=self.p1)
        self.r1 = Route.objects.create(name="R1", agent=self.a1); self.r1.wards.set([self.w1])
        self.r2 = Route.objects.create(name="R2", agent=self.a2); self.r2.wards.set([self.w2])
        Category.objects.create(name="Baby Diapers"); Brand.objects.create(name="Others")
        Rate.objects.create(name="Residential", value=Decimal("45"))
        Settings.objects.create(cgst=Decimal("9"), sgst=Decimal("9"))

    def user(self, email, role, **kw):
        return User.objects.create_user(username=email, email=email, password="Str0ng-pass!", role=role, full_name=email.split("@")[0], **kw)

    def client_for(self, user):
        c = APIClient(); c.force_authenticate(user); return c

    def customer(self, by, ward, route, **kw):
        data = {"name": "Anjali", "mobile": "9876543210", "house": "H1", "address": "Street 1",
                "panchayathId": str(ward.panchayath_id), "wardId": str(ward.id), "routeId": str(route.id), **kw}
        return self.client_for(by).post("/api/customers/", data, format="json")

    def collect(self, by, cust_id, key="k1", weight=2, rate=45, paid=0, method="Pending"):
        return self.client_for(by).post("/api/collections/", {"customerId": cust_id, "lines": [
            {"category": "Baby Diapers", "brand": "Others", "weight": weight, "rate": rate}],
            "paid": paid, "method": method}, format="json", HTTP_IDEMPOTENCY_KEY=key)


class AuthTests(Base):
    def test_login_me_logout_with_csrf(self):
        c = APIClient(enforce_csrf_checks=True)
        token = c.get("/api/auth/csrf/").cookies["csrftoken"].value
        r = c.post("/api/auth/login/", {"email": "a1@gd.test", "password": "Str0ng-pass!"}, format="json", HTTP_X_CSRFTOKEN=token)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["role"], "A")
        self.assertEqual(r.json()["agentId"], str(self.a1.id))
        self.assertEqual(c.get("/api/auth/me/").status_code, 200)
        token = c.cookies["csrftoken"].value
        self.assertEqual(c.post("/api/auth/logout/", HTTP_X_CSRFTOKEN=token).status_code, 204)
        self.assertIn(c.get("/api/auth/me/").status_code, (401, 403))

    def test_login_rejected_without_csrf(self):
        c = APIClient(enforce_csrf_checks=True)
        r = c.post("/api/auth/login/", {"email": "a1@gd.test", "password": "Str0ng-pass!"}, format="json")
        self.assertEqual(r.status_code, 403)

    def test_bad_password(self):
        r = APIClient().post("/api/auth/login/", {"email": "a1@gd.test", "password": "wrong-pass"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_unauthenticated_workspace_denied(self):
        self.assertIn(APIClient().get("/api/workspace/").status_code, (401, 403))


class HierarchyTests(Base):
    def test_ward_must_belong_to_panchayath(self):
        r = self.client_for(self.sa).post("/api/customers/", {"name": "X Y", "mobile": "9876543210", "house": "H", "address": "Addr",
              "panchayathId": str(self.p1.id), "wardId": str(self.w2.id), "routeId": str(self.r1.id)}, format="json")
        self.assertEqual(r.status_code, 400); self.assertIn("wardId", r.json())

    def test_route_must_cover_ward(self):
        r = self.customer(self.sa, self.w1, self.r2)
        self.assertEqual(r.status_code, 400); self.assertIn("routeId", r.json())

    def test_agent_registers_only_on_own_route(self):
        self.assertEqual(self.customer(self.a1, self.w1, self.r1).status_code, 201)
        self.assertEqual(self.customer(self.a1, self.w2, self.r2).status_code, 403)

    def test_panchayath_user_cannot_register(self):
        self.assertEqual(self.customer(self.pu, self.w1, self.r1).status_code, 403)

    def test_customer_codes_and_qr(self):
        c = self.customer(self.sa, self.w1, self.r1).json()
        self.assertEqual(c["id"], "GD-1001"); self.assertTrue(c["qr"].startswith("GD-QR-"))


class ScopingTests(Base):
    def setUp(self):
        super().setUp()
        self.c1 = self.customer(self.sa, self.w1, self.r1).json()["id"]
        self.c2 = self.customer(self.sa, self.w2, self.r2).json()["id"]
        self.collect(self.a1, self.c1, "a1-1"); self.collect(self.a2, self.c2, "a2-1")

    def test_agent_sees_only_assigned(self):
        ws = self.client_for(self.a1).get("/api/workspace/").json()
        self.assertEqual([c["id"] for c in ws["customers"]], [self.c1])
        self.assertEqual(len(ws["collections"]), 1)
        self.assertEqual(ws["panchayathUsers"], []); self.assertEqual(ws["audit"], [])
        self.assertEqual([a["id"] for a in ws["masters"]["agents"]], [str(self.a1.id)])

    def test_panchayath_user_sees_only_own_panchayath(self):
        ws = self.client_for(self.pu).get("/api/workspace/").json()
        self.assertEqual([c["id"] for c in ws["customers"]], [self.c1])
        self.assertEqual([p["id"] for p in ws["masters"]["panchayaths"]], [str(self.p1.id)])

    def test_unassigned_panchayath_user_sees_nothing(self):
        u = self.user("p2@gd.test", Role.PANCHAYATH_USER)
        ws = self.client_for(u).get("/api/workspace/").json()
        self.assertEqual(ws["customers"], []); self.assertIn("blocked", ws)

    def test_admin_sees_all(self):
        ws = self.client_for(self.mgr).get("/api/workspace/").json()
        self.assertEqual(len(ws["customers"]), 2); self.assertEqual(len(ws["collections"]), 2)

    def test_agent_cannot_open_other_customer_or_invoice(self):
        c = self.client_for(self.a1)
        self.assertEqual(c.get(f"/api/customers/{self.c2}/").status_code, 404)
        inv = Collection.objects.get(client_id="a2-1").id
        self.assertEqual(c.get(f"/api/invoices/{inv}/").status_code, 404)

    def test_unknown_role_denied(self):
        u = self.user("x@gd.test", Role.AGENT); User.objects.filter(pk=u.pk).update(role="ZZ"); u.refresh_from_db()
        self.assertEqual(self.client_for(u).get("/api/workspace/").status_code, 403)

    def test_geography_scoped_for_agent(self):
        ids = [p["id"] for p in self.client_for(self.a1).get("/api/panchayaths/").json()]
        self.assertEqual(ids, [str(self.p1.id)])


class CollectionTests(Base):
    def setUp(self):
        super().setUp()
        self.c1 = self.customer(self.sa, self.w1, self.r1).json()["id"]

    def test_totals_computed_by_server(self):
        r = self.collect(self.a1, self.c1, weight=2.5)
        self.assertEqual(r.status_code, 201)
        b = r.json()
        self.assertEqual((b["gross"], b["cgst"], b["sgst"], b["net"]), (112.5, 10.13, 10.13, 132.76))
        self.assertTrue(b["id"].startswith("GD-INV-"))

    def test_idempotent_retry(self):
        first = self.collect(self.a1, self.c1, key="same")
        again = self.collect(self.a1, self.c1, key="same")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(first.json()["id"], again.json()["id"])
        self.assertEqual(Collection.objects.count(), 1)

    def test_unapproved_rate_rejected(self):
        self.assertEqual(self.collect(self.a1, self.c1, rate=1).status_code, 400)

    def test_inactive_customer_rejected(self):
        self.client_for(self.sa).patch(f"/api/customers/{self.c1}/", {"status": "Inactive"}, format="json")
        self.assertEqual(self.collect(self.a1, self.c1).status_code, 400)

    def test_overpayment_at_pickup_rejected(self):
        self.assertEqual(self.collect(self.a1, self.c1, paid=1000, method="Cash").status_code, 400)

    def test_payment_flow_and_ledger(self):
        inv = self.collect(self.a1, self.c1, weight=2, paid=50, method="Cash").json()  # net 106.20
        c = self.client_for(self.mgr)
        r = c.post("/api/payments/", {"customerId": self.c1, "collectionId": inv["id"], "amount": 60, "method": "UPI"}, format="json", HTTP_IDEMPOTENCY_KEY="p1")
        self.assertEqual(r.status_code, 400)  # UPI needs a reference
        r = c.post("/api/payments/", {"customerId": self.c1, "collectionId": inv["id"], "amount": 60, "method": "UPI", "reference": "UTR1"}, format="json", HTTP_IDEMPOTENCY_KEY="p1")
        self.assertEqual(r.status_code, 400)  # more than outstanding 56.20
        r = c.post("/api/payments/", {"customerId": self.c1, "collectionId": inv["id"], "amount": 56.2, "method": "UPI", "reference": "UTR1"}, format="json", HTTP_IDEMPOTENCY_KEY="p1")
        self.assertEqual(r.status_code, 201)
        dup = c.post("/api/payments/", {"customerId": self.c1, "collectionId": inv["id"], "amount": 56.2, "method": "UPI", "reference": "UTR1"}, format="json", HTTP_IDEMPOTENCY_KEY="p1")
        self.assertEqual(dup.status_code, 200)
        self.assertEqual(c.get(f"/api/invoices/{inv['id']}/").json()["invoice"], "Paid")
        led = c.get(f"/api/customers/{self.c1}/ledger/").json()
        self.assertEqual([e["balance"] for e in led["entries"]], [106.2, 56.2, 0.0])

    def test_panchayath_user_cannot_collect_or_pay(self):
        self.assertEqual(self.collect(self.pu, self.c1).status_code, 403)

    def test_sync_reports_each_record(self):
        body = {"collections": [
            {"clientId": "s1", "customerId": self.c1, "lines": [{"category": "Baby Diapers", "brand": "Others", "weight": 1, "rate": 45}]},
            {"clientId": "s1", "customerId": self.c1, "lines": [{"category": "Baby Diapers", "brand": "Others", "weight": 1, "rate": 45}]},
            {"clientId": "s2", "customerId": "GD-9999", "lines": []}]}
        res = self.client_for(self.a1).post("/api/sync/", body, format="json").json()["collections"]
        self.assertEqual([x["status"] for x in res], ["created", "duplicate", "error"])

    def test_qr_lookup_scoped(self):
        qr = self.client_for(self.sa).get(f"/api/customers/{self.c1}/").json()["qr"]
        self.assertEqual(self.client_for(self.a1).get(f"/api/customers/qr-lookup/?token=gd:household:{qr}").status_code, 200)
        self.assertEqual(self.client_for(self.a2).get(f"/api/customers/qr-lookup/?token=gd:household:{qr}").status_code, 404)


class AdminTests(Base):
    def test_only_super_admin_manages_panchayath_users(self):
        data = {"name": "PU", "username": "pu.b", "email": "pub@gd.test", "password": "Another-str0ng!", "panchayathId": str(self.p2.id)}
        self.assertEqual(self.client_for(self.mgr).post("/api/panchayath-users/", data, format="json").status_code, 403)
        r = self.client_for(self.sa).post("/api/panchayath-users/", {**data, "role": "SA"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(User.objects.get(username="pu.b").role, Role.PANCHAYATH_USER)  # role in body ignored
        self.assertEqual(self.client_for(self.mgr).get("/api/panchayath-users/").status_code, 200)
        self.assertEqual(self.client_for(self.a1).get("/api/panchayath-users/").status_code, 403)

    def test_settings_super_admin_only(self):
        self.assertEqual(self.client_for(self.mgr).patch("/api/settings/", {"cgst": 6}, format="json").status_code, 403)
        self.assertEqual(self.client_for(self.sa).patch("/api/settings/", {"cgst": 6}, format="json").json()["cgst"], 6.0)

    def test_agent_cannot_write_masters(self):
        self.assertEqual(self.client_for(self.a1).post("/api/routes/", {"name": "X", "wardIds": [str(self.w1.id)]}, format="json").status_code, 403)

    def test_exports(self):
        self.assertEqual(self.client_for(self.a1).get("/api/exports/customers.csv").status_code, 403)
        self.assertEqual(self.client_for(self.mgr).get("/api/exports/customers.csv").status_code, 200)
        self.assertEqual(self.client_for(self.a1).get("/api/exports/collections.csv").status_code, 200)
        self.assertEqual(self.client_for(self.pu).get("/api/exports/collections.csv").status_code, 403)

    def test_public_enquiry(self):
        body = {"name": "Ravi", "mobile": "9876543210", "email": "", "address": "Kozhikode town", "panchayath": "Olavanna",
                "ward": "", "category": "Adult Diapers", "remarks": "", "consent": True}
        self.assertEqual(APIClient().post("/api/public/collection-requests/", body, format="json").status_code, 201)
        self.assertEqual(APIClient().post("/api/public/enquiries/", {**body, "consent": False}, format="json").status_code, 400)
