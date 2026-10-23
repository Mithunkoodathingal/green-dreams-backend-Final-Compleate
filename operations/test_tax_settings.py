from decimal import Decimal

from django.contrib import admin
from django.test import RequestFactory, TestCase
from rest_framework.exceptions import ValidationError

from operations.models import Collection, Rate, Settings
from operations.tests import Base


class SettingsLoadTests(TestCase):
    def test_sole_ten_percent_record_is_used_even_when_id_is_not_one(self):
        row = Settings.objects.create(pk=7, cgst=10, sgst=10)
        self.assertEqual(Settings.load().pk, row.pk)
        self.assertEqual(Settings.load().cgst, Decimal("10"))
        self.assertEqual(Settings.objects.count(), 1)
        self.assertFalse(Settings.objects.filter(pk=1).exists())

    def test_missing_settings_never_recreate_nine_percent(self):
        with self.assertRaises(ValidationError):
            Settings.load()
        self.assertEqual(Settings.objects.count(), 0)

    def test_duplicate_settings_are_rejected_not_arbitrarily_selected(self):
        Settings.objects.create(pk=1, cgst=9, sgst=9)
        Settings.objects.create(pk=7, cgst=10, sgst=10)
        with self.assertRaises(ValidationError):
            Settings.load()
        self.assertEqual(Settings.objects.count(), 2)

    def test_tax_fields_have_no_implicit_defaults(self):
        self.assertFalse(Settings._meta.get_field("cgst").has_default())
        self.assertFalse(Settings._meta.get_field("sgst").has_default())


class TaxWorkflowTests(Base):
    def setUp(self):
        super().setUp()
        self.c1 = self.customer(self.sa, self.w1, self.r1).json()["id"]
        Settings.objects.all().delete()
        self.settings = Settings.objects.create(pk=7, cgst=10, sgst=10)

    def test_workspace_and_collection_use_ten_percent_without_creating_row_one(self):
        client = self.client_for(self.a1)
        for path in ("/api/workspace/", "/api/settings/"):
            response = client.get(path)
            self.assertEqual(response.status_code, 200)
            body = response.json()
            taxes = body["settings"] if path == "/api/workspace/" else body
            self.assertEqual((taxes["cgst"], taxes["sgst"]), (10, 10))
        Rate.objects.create(name="Screenshot rate", value=60)
        response = self.collect(self.a1, self.c1, weight=10, rate=60)
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual((body["gross"], body["cgst"], body["sgst"], body["net"]), (600, 60, 60, 720))
        saved = Collection.objects.get(pk=body["id"])
        self.assertEqual((saved.cgst_rate, saved.sgst_rate), (Decimal("10"), Decimal("10")))
        self.assertEqual(Settings.objects.count(), 1)
        self.assertFalse(Settings.objects.filter(pk=1).exists())

    def test_missing_settings_blocks_all_read_and_collection_paths_without_inserts(self):
        Settings.objects.all().delete()
        client = self.client_for(self.a1)
        for path in ("/api/workspace/", "/api/settings/"):
            response = client.get(path)
            self.assertEqual(response.status_code, 400)
            self.assertIn("settings", response.json())
        response = self.collect(self.a1, self.c1)
        self.assertEqual(response.status_code, 400)
        self.assertIn("settings", response.json())
        self.assertEqual(Settings.objects.count(), 0)
        self.assertEqual(Collection.objects.count(), 0)

    def test_settings_patch_updates_existing_ten_percent_record_not_row_one(self):
        response = self.client_for(self.sa).patch("/api/settings/", {"distance": 200}, format="json")
        self.assertEqual(response.status_code, 200)
        self.settings.refresh_from_db()
        self.assertEqual((self.settings.cgst, self.settings.sgst, self.settings.distance), (Decimal("10"), Decimal("10"), 200))
        self.assertEqual(Settings.objects.count(), 1)
        self.assertFalse(Settings.objects.filter(pk=1).exists())

    def test_zero_percent_is_valid_and_never_replaced_by_nine(self):
        self.settings.cgst = self.settings.sgst = 0
        self.settings.save()
        response = self.collect(self.a1, self.c1)
        self.assertEqual(response.status_code, 201)
        self.assertEqual((response.json()["cgst"], response.json()["sgst"], response.json()["net"]), (0, 0, 90))

    def test_settings_change_does_not_rewrite_existing_invoice_or_idempotent_retry(self):
        first = self.collect(self.a1, self.c1, key="stable-tax")
        self.assertEqual(first.status_code, 201)
        self.settings.cgst = self.settings.sgst = 12
        self.settings.save()
        again = self.collect(self.a1, self.c1, key="stable-tax")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(first.json()["id"], again.json()["id"])
        self.assertEqual((again.json()["cgst"], again.json()["sgst"], again.json()["net"]), (9, 9, 108))
        self.assertEqual(Collection.objects.count(), 1)

    def test_admin_prevents_adding_second_settings_record(self):
        request = RequestFactory().get("/admin/operations/settings/add/")
        self.sa.is_staff = self.sa.is_superuser = True
        request.user = self.sa
        model_admin = admin.site._registry[Settings]
        self.assertFalse(model_admin.has_add_permission(request))
        Settings.objects.all().delete()
        self.assertTrue(model_admin.has_add_permission(request))
