from django.db import transaction
from rest_framework import serializers

from app.accounts.serializers import StrictSerializer

from .models import AddOn, Service, ServiceAddOn


class AddOnSerializer(StrictSerializer, serializers.ModelSerializer):
    class Meta:
        model = AddOn
        fields = ("id", "name", "slug", "description", "is_active", "default_price", "default_duration_minutes")


class ServiceAddOnSerializer(StrictSerializer, serializers.ModelSerializer):
    name = serializers.CharField(source="add_on.name", read_only=True)
    add_on_active = serializers.BooleanField(source="add_on.is_active", read_only=True)
    effective_price = serializers.DecimalField(max_digits=9, decimal_places=2, read_only=True)
    effective_duration_minutes = serializers.IntegerField(read_only=True)

    class Meta:
        model = ServiceAddOn
        fields = (
            "add_on", "name", "add_on_active", "price_override", "duration_override_minutes",
            "is_active", "effective_price", "effective_duration_minutes",
        )


class ServiceSerializer(StrictSerializer, serializers.ModelSerializer):
    options = ServiceAddOnSerializer(many=True, required=False, max_length=40)

    class Meta:
        model = Service
        fields = ("id", "name", "slug", "description", "is_active", "base_price", "duration_minutes", "options")

    def validate_options(self, options):
        if len({option["add_on"].pk for option in options}) != len(options):
            raise serializers.ValidationError("Attach each add-on only once.")
        return options

    @transaction.atomic
    def create(self, validated_data):
        options = validated_data.pop("options", [])
        service = super().create(validated_data)
        self._save_options(service, options)
        return service

    @transaction.atomic
    def update(self, instance, validated_data):
        options = validated_data.pop("options", None)
        instance = Service.objects.select_for_update().get(pk=instance.pk)
        # Apply only submitted fields to the locked record.
        service = super().update(instance, validated_data)
        if options is not None:
            service.options.all().delete()
            self._save_options(service, options)
        return service

    @staticmethod
    def _save_options(service, options):
        ServiceAddOn.objects.bulk_create([ServiceAddOn(service=service, **option) for option in options])


class CatalogOptionSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(source="add_on_id")
    name = serializers.CharField(source="add_on.name")
    description = serializers.CharField(source="add_on.description")
    price = serializers.DecimalField(source="effective_price", max_digits=9, decimal_places=2)
    duration_minutes = serializers.IntegerField(source="effective_duration_minutes")

    class Meta:
        model = ServiceAddOn
        fields = ("id", "name", "description", "price", "duration_minutes")


class CatalogServiceSerializer(serializers.ModelSerializer):
    options = CatalogOptionSerializer(many=True)

    class Meta:
        model = Service
        fields = ("id", "name", "slug", "description", "base_price", "duration_minutes", "options")
