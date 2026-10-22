from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ("email",)
    list_display = ("email", "full_name", "role", "panchayath", "is_active")
    list_filter = ("role", "is_active")
    search_fields = ("email", "full_name", "username", "mobile")
    fieldsets = BaseUserAdmin.fieldsets + (
        ("Green Dreams", {"fields": ("full_name", "mobile", "role", "panchayath", "detail")}),
    )
    add_fieldsets = (
        (None, {"fields": ("email", "username", "full_name", "role", "panchayath", "password1", "password2")}),
    )
