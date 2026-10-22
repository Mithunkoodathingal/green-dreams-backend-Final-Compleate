from django.contrib import admin

from .models import Panchayath, Ward


class WardInline(admin.TabularInline):
    model = Ward
    extra = 0


@admin.register(Panchayath)
class PanchayathAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "district", "is_active")
    search_fields = ("name", "code")
    inlines = [WardInline]


@admin.register(Ward)
class WardAdmin(admin.ModelAdmin):
    list_display = ("panchayath", "number", "location_name", "is_active")
    list_filter = ("panchayath", "is_active")
