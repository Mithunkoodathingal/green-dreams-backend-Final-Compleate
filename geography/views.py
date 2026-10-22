from rest_framework import serializers, viewsets
from rest_framework.exceptions import MethodNotAllowed

from accounts.permissions import AdminOrReadOnly
from operations.scoping import scope_for

from .models import Panchayath, Ward


class WardSerializer(serializers.ModelSerializer):
    class Meta:
        model = Ward
        fields = ["id", "panchayath", "number", "location_name", "is_active"]


class PanchayathSerializer(serializers.ModelSerializer):
    wards = serializers.SerializerMethodField()

    class Meta:
        model = Panchayath
        fields = ["id", "name", "code", "district", "state", "is_active", "wards"]

    def get_wards(self, obj):
        allowed = self.context.get("ward_ids")
        wards = [w for w in obj.wards.all() if allowed is None or w.id in allowed]
        return WardSerializer(wards, many=True).data


class NoDelete:
    def destroy(self, request, *args, **kwargs):
        raise MethodNotAllowed("DELETE", detail="Deactivate instead of deleting (set is_active=false).")


class PanchayathViewSet(NoDelete, viewsets.ModelViewSet):
    serializer_class = PanchayathSerializer
    permission_classes = [AdminOrReadOnly]

    def get_queryset(self):
        return scope_for(self.request.user).panchayaths().prefetch_related("wards")

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["ward_ids"] = scope_for(self.request.user).ward_id_set()
        return ctx


class WardViewSet(NoDelete, viewsets.ModelViewSet):
    serializer_class = WardSerializer
    permission_classes = [AdminOrReadOnly]

    def get_queryset(self):
        qs = scope_for(self.request.user).wards()
        pid = self.request.query_params.get("panchayath")
        return qs.filter(panchayath_id=pid) if pid else qs
