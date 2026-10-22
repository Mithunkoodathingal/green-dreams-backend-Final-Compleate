import uuid

from django.core.validators import MinValueValidator
from django.db import models


class Panchayath(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=30, unique=True)
    district = models.CharField(max_length=80, default="Kozhikode")
    state = models.CharField(max_length=80, default="Kerala")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Ward(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    panchayath = models.ForeignKey(Panchayath, on_delete=models.PROTECT, related_name="wards")
    number = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    location_name = models.CharField(max_length=120, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["panchayath__name", "number"]
        constraints = [models.UniqueConstraint(fields=["panchayath", "number"], name="unique_ward_number_per_panchayath")]

    @property
    def label(self):
        return f"Ward {self.number:02d}"

    def __str__(self):
        return f"{self.panchayath.name} · {self.label}"
