from django.contrib import admin

from .models import AuditLog, Brand, Category, Collection, CollectionLine, Customer, Enquiry, Payment, Rate, Route, Settings

for m in (Category, Brand, Rate):
    admin.site.register(m, list_display=("name", "is_active"))


@admin.register(Route)
class RouteAdmin(admin.ModelAdmin):
    list_display = ("name", "agent", "is_active")
    filter_horizontal = ("wards",)


@admin.register(Settings)
class SettingsAdmin(admin.ModelAdmin):
    list_display = ("cgst", "sgst", "rate", "distance")

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not Settings.objects.exists()


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "mobile", "panchayath", "ward", "route", "status")
    list_filter = ("status", "frequency", "panchayath")
    search_fields = ("id", "name", "mobile", "qr")
    readonly_fields = ("id", "qr", "registered")


class LineInline(admin.TabularInline):
    model = CollectionLine
    extra = 0
    can_delete = False
    readonly_fields = ("category", "brand", "weight", "rate", "amount")


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0
    can_delete = False
    readonly_fields = ("id", "amount", "method", "reference", "date", "recorded_by")


@admin.register(Collection)
class CollectionAdmin(admin.ModelAdmin):
    """Financial records are read-only in admin; corrections need an agreed cancellation workflow."""
    list_display = ("id", "customer", "agent_name", "date", "net", "paid_at_pickup")
    search_fields = ("id", "customer__id", "customer__name", "client_id")
    inlines = [LineInline, PaymentInline]

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AuditLog)
class AuditAdmin(admin.ModelAdmin):
    list_display = ("date", "actor", "action")

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Enquiry)
class EnquiryAdmin(admin.ModelAdmin):
    list_display = ("created_at", "kind", "name", "mobile", "panchayath", "status")
    list_filter = ("kind", "status")
