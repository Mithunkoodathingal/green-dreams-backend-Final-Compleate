import uuid

from django.contrib.auth.models import AbstractUser, UserManager
from django.db import models


class Role(models.TextChoices):
    SUPER_ADMIN = "SA", "Super Admin"
    MANAGER = "M", "Manager"
    AGENT = "A", "Collection Agent"
    PANCHAYATH_USER = "P", "Panchayath User"


class GreenDreamsUserManager(UserManager):
    def create_superuser(self, username=None, email=None, password=None, **extra):
        extra.setdefault("role", Role.SUPER_ADMIN)
        return super().create_superuser(username, email, password, **extra)


class User(AbstractUser):
    """Staff account. Signs in with email. Role is set by administrators only."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=150, blank=True)
    mobile = models.CharField(max_length=15, blank=True)
    role = models.CharField(max_length=2, choices=Role.choices, default=Role.AGENT)
    # Only for Panchayath Users: the single Panchayath they may view.
    panchayath = models.ForeignKey(
        "geography.Panchayath", null=True, blank=True, on_delete=models.PROTECT, related_name="users"
    )
    detail = models.CharField(max_length=200, blank=True)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["username"]
    objects = GreenDreamsUserManager()

    @property
    def display_name(self):
        return self.full_name or self.get_full_name() or self.username

    def __str__(self):
        return f"{self.display_name} ({self.get_role_display()})"
