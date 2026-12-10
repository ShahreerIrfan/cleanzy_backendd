from rest_framework import serializers

from app.accounts.serializers import StrictSerializer

from .models import Provider, Variant, Zone


class VariantSerializer(StrictSerializer, serializers.ModelSerializer):
    service_name = serializers.CharField(source="service.name", read_only=True)
    price = serializers.DecimalField(max_digits=9, decimal_places=2, min_value=0)
    payout = serializers.DecimalField(max_digits=9, decimal_places=2, min_value=0, allow_null=True, required=False)
    duration_minutes = serializers.IntegerField(min_value=1, max_value=1440)
    crew_size = serializers.IntegerField(min_value=1, max_value=20)
    included_km = serializers.DecimalField(max_digits=7, decimal_places=2, min_value=0, required=False)
    extra_km_rate = serializers.DecimalField(max_digits=8, decimal_places=2, min_value=0, required=False)

    class Meta:
        model = Variant
        fields = ("id", "service", "service_name", "name", "kind", "price", "payout", "duration_minutes",
                  "crew_size", "included_km", "extra_km_rate", "is_active")

    def validate(self, attrs):
        price = attrs.get("price", getattr(self.instance, "price", None))
        payout = attrs.get("payout", getattr(self.instance, "payout", None))
        if payout is not None and price is not None and payout > price:
            raise serializers.ValidationError("Payout cannot exceed the package price.")
        return attrs


class ProviderSerializer(StrictSerializer, serializers.ModelSerializer):
    zones = serializers.ListField(child=serializers.ChoiceField(choices=Zone.choices), max_length=5)
    crew_size = serializers.IntegerField(min_value=1, max_value=20)

    class Meta:
        model = Provider
        fields = ("zones", "cleaning", "truck", "crew_size")


class BookingRequest(StrictSerializer):
    request_key = serializers.UUIDField(required=False)
    expected_subtotal = serializers.DecimalField(max_digits=13, decimal_places=2, min_value=0, required=False)
    variant = serializers.IntegerField(min_value=1)
    zone = serializers.ChoiceField(choices=Zone.choices)
    address = serializers.CharField(max_length=240)
    destination_zone = serializers.ChoiceField(choices=Zone.choices, required=False, allow_blank=True)
    destination = serializers.CharField(max_length=240, required=False, allow_blank=True)
    distance_km = serializers.DecimalField(max_digits=7, decimal_places=2, min_value=0, required=False, allow_null=True)
    scheduled_at = serializers.DateTimeField()
    emergency = serializers.BooleanField(default=False)
    needs_review = serializers.BooleanField(default=False)
    notes = serializers.CharField(max_length=500, required=False, allow_blank=True)
    add_ons = serializers.ListField(child=serializers.IntegerField(min_value=1), max_length=40, default=list)


class BookingAction(StrictSerializer):
    action = serializers.ChoiceField(choices=("release", "approve", "dispatch", "assign", "accept", "advance", "cancel", "help"))
    provider = serializers.IntegerField(required=False, min_value=1)
    payout = serializers.DecimalField(max_digits=9, decimal_places=2, min_value=0, required=False)
    adjustment = serializers.DecimalField(max_digits=9, decimal_places=2, min_value=0, required=False)
    reason = serializers.CharField(max_length=120, required=False, allow_blank=True)
    completed = serializers.ListField(child=serializers.IntegerField(min_value=0), required=False, max_length=240)
