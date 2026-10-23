import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models, transaction
from django.db.models import Sum

ACTIVE = "Active"
STATUS_CHOICES = [(ACTIVE, ACTIVE), ("Inactive", "Inactive")]
FREQUENCY_CHOICES = [("Weekly", "Weekly"), ("Monthly", "Monthly"), ("Other", "Other")]
PAYMENT_METHODS = ["Cash", "UPI", "Bank Transfer", "Cheque"]


class Sequence(models.Model):
    """Gap-tolerant counters for human-readable IDs (customer codes, invoice numbers)."""
    name = models.CharField(max_length=40, primary_key=True)
    value = models.PositiveIntegerField(default=0)

    @classmethod
    def next(cls, name, start=0):
        with transaction.atomic():
            seq, _ = cls.objects.select_for_update().get_or_create(name=name, defaults={"value": start})
            seq.value += 1
            seq.save(update_fields=["value"])
            return seq.value


class MasterBase(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120, unique=True)
    detail = models.CharField(max_length=200, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        abstract = True
        ordering = ["name"]

    def __str__(self):
        return self.name


class Category(MasterBase):
    class Meta(MasterBase.Meta):
        verbose_name_plural = "categories"


class Brand(MasterBase):
    pass


class Rate(MasterBase):
    """Taxable rate per kg. Values are set by the company; nothing is pre-filled."""
    value = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])


class Route(MasterBase):
    wards = models.ManyToManyField("geography.Ward", related_name="routes", blank=True)
    agent = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="routes", limit_choices_to={"role": "A"},
    )


class Settings(models.Model):
    """One explicitly configured company record; reads never create defaults."""
    cgst = models.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(50)])
    sgst = models.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(50)])
    rate = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, help_text="Default taxable rate per kg")
    distance = models.PositiveIntegerField(default=100, help_text="Allowed GPS distance in metres (used once photo/GPS verification is enabled)")

    class Meta:
        verbose_name_plural = "settings"

    @classmethod
    def load(cls):
        from rest_framework.exceptions import ValidationError

        rows = list(cls.objects.order_by("pk")[:2])
        if not rows:
            raise ValidationError({"settings": "Company tax settings are missing. A Super Admin must configure CGST and SGST in Django admin before collections."})
        if len(rows) != 1:
            raise ValidationError({"settings": "Multiple company settings records exist. A Super Admin must retain the intended record in Django admin before collections."})
        return rows[0]


class Customer(models.Model):
    id = models.CharField(max_length=20, primary_key=True, editable=False)
    name = models.CharField(max_length=150)
    mobile = models.CharField(max_length=15)
    alternate = models.CharField(max_length=15, blank=True)
    house = models.CharField(max_length=150)
    address = models.TextField()
    district = models.CharField(max_length=80, default="Kozhikode")
    panchayath = models.ForeignKey("geography.Panchayath", on_delete=models.PROTECT, related_name="customers")
    ward = models.ForeignKey("geography.Ward", on_delete=models.PROTECT, related_name="customers")
    route = models.ForeignKey(Route, on_delete=models.PROTECT, related_name="customers")
    type = models.CharField(max_length=40, default="Residential")
    frequency = models.CharField(max_length=10, choices=FREQUENCY_CHOICES, default="Weekly")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=ACTIVE)
    registered = models.DateField(auto_now_add=True)
    qr = models.CharField(max_length=80, unique=True, editable=False)
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)
    remarks = models.TextField(blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-registered", "id"]

    def save(self, *args, **kwargs):
        if not self.id:
            self.id = f"GD-{Sequence.next('customer', start=1000)}"
        if not self.qr:
            self.qr = f"GD-QR-{uuid.uuid4().hex[:16].upper()}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.id} {self.name}"


class Collection(models.Model):
    """One pickup = one invoice. Placement is snapshotted so history survives reassignment."""
    id = models.CharField(max_length=30, primary_key=True, editable=False)
    client_id = models.CharField(max_length=80, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="collections")
    agent = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="collections")
    agent_name = models.CharField(max_length=150)
    panchayath_id_snap = models.CharField(max_length=40)
    panchayath_name = models.CharField(max_length=120)
    ward_id_snap = models.CharField(max_length=40)
    ward_name = models.CharField(max_length=60)
    route_id_snap = models.CharField(max_length=40)
    route_name = models.CharField(max_length=120)
    date = models.DateTimeField()
    gross = models.DecimalField(max_digits=12, decimal_places=2)
    cgst = models.DecimalField(max_digits=12, decimal_places=2)
    sgst = models.DecimalField(max_digits=12, decimal_places=2)
    net = models.DecimalField(max_digits=12, decimal_places=2)
    cgst_rate = models.DecimalField(max_digits=5, decimal_places=2)
    sgst_rate = models.DecimalField(max_digits=5, decimal_places=2)
    paid_at_pickup = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    method = models.CharField(max_length=20, default="Pending")
    reference = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date"]

    def save(self, *args, **kwargs):
        if not self.id:
            self.id = f"GD-INV-{self.date.year}-{Sequence.next(f'invoice-{self.date.year}'):05d}"
        super().save(*args, **kwargs)

    @property
    def paid(self):
        later = self.payments.aggregate(s=Sum("amount"))["s"] or Decimal("0")
        return self.paid_at_pickup + later

    @property
    def balance(self):
        return max(Decimal("0"), self.net - self.paid)


class CollectionLine(models.Model):
    collection = models.ForeignKey(Collection, on_delete=models.CASCADE, related_name="lines")
    category = models.CharField(max_length=120)
    brand = models.CharField(max_length=120)
    weight = models.DecimalField(max_digits=10, decimal_places=3, validators=[MinValueValidator(Decimal("0.001"))])
    rate = models.DecimalField(max_digits=10, decimal_places=2)
    amount = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["id"]


class Payment(models.Model):
    """Subsequent manual receipt. id is the client-generated idempotency key."""
    id = models.CharField(max_length=80, primary_key=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="payments")
    collection = models.ForeignKey(Collection, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    method = models.CharField(max_length=20)
    reference = models.CharField(max_length=120, blank=True)
    date = models.DateTimeField(auto_now_add=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["-date"]


class AuditLog(models.Model):
    date = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=300)
    actor = models.CharField(max_length=150)

    class Meta:
        ordering = ["-date"]

    @classmethod
    def record(cls, user, action):
        cls.objects.create(actor=getattr(user, "display_name", "system"), action=action[:300])


class Enquiry(models.Model):
    """Public website enquiry or collection request. Submission does not confirm a pickup."""
    KINDS = [("enquiry", "Enquiry"), ("collection", "Collection request")]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=12, choices=KINDS)
    name = models.CharField(max_length=100)
    mobile = models.CharField(max_length=10)
    email = models.EmailField(blank=True)
    address = models.CharField(max_length=500)
    panchayath = models.CharField(max_length=100)
    ward = models.CharField(max_length=100, blank=True)
    category = models.CharField(max_length=100)
    remarks = models.TextField(max_length=1000, blank=True)
    status = models.CharField(max_length=20, default="New", choices=[("New", "New"), ("Contacted", "Contacted"), ("Closed", "Closed")])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = "enquiries"
