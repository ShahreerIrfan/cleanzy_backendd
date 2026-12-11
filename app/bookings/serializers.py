from datetime import date, timedelta

from rest_framework import serializers

from app.accounts.serializers import StrictSerializer

from app.services.models import Service

from .models import Booking, Provider, Variant, Zone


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
    services = serializers.PrimaryKeyRelatedField(
        source="service_skills", queryset=Service.objects.all(), many=True, required=False, write_only=True,
    )

    class Meta:
        model = Provider
        fields = ("zones", "cleaning", "truck", "crew_size", "services")


class AvailabilityWindow(StrictSerializer):
    starts_at = serializers.DateTimeField()
    ends_at = serializers.DateTimeField()

    def validate(self, attrs):
        if attrs["ends_at"] <= attrs["starts_at"]:
            raise serializers.ValidationError("The end must be after the start.")
        return attrs


class AvailabilityWindows(StrictSerializer):
    windows = AvailabilityWindow(many=True, max_length=50)

    def validate_windows(self, windows):
        ordered = sorted(windows, key=lambda window: window["starts_at"])
        if any(before["ends_at"] > after["starts_at"] for before, after in zip(ordered, ordered[1:])):
            raise serializers.ValidationError("Availability windows must not overlap.")
        return ordered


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
    action = serializers.ChoiceField(choices=(
        "release", "approve", "dispatch", "assign", "accept", "decline", "advance", "cancel",
        "help", "resolve_help", "reschedule", "unassign", "withdraw", "edit_details", "add_note",
    ))
    provider = serializers.IntegerField(required=False, min_value=1)
    payout = serializers.DecimalField(max_digits=9, decimal_places=2, min_value=0, required=False)
    adjustment = serializers.DecimalField(max_digits=9, decimal_places=2, min_value=0, required=False)
    reason = serializers.CharField(max_length=120, required=False, allow_blank=True)
    completed = serializers.ListField(child=serializers.IntegerField(min_value=0), required=False, max_length=240)
    scheduled_at = serializers.DateTimeField(required=False)
    address = serializers.CharField(max_length=240, required=False)
    destination = serializers.CharField(max_length=240, required=False)
    notes = serializers.CharField(max_length=500, allow_blank=True, required=False)
    note = serializers.CharField(max_length=1000, required=False)

    def validate(self, attrs):
        required = {"assign": "provider", "reschedule": "scheduled_at", "edit_details": "address", "add_note": "note"}.get(attrs["action"])
        if required and required not in attrs:
            raise serializers.ValidationError({required: "This field is required."})
        return attrs


class AdminBookingQuery(StrictSerializer):
    queue = serializers.ChoiceField(choices=("attention", "all", "today", "in_progress"), default="all")
    status = serializers.ChoiceField(choices=Booking.Status.choices, required=False)
    zone = serializers.ChoiceField(choices=Zone.choices, required=False)
    search = serializers.CharField(max_length=120, required=False, allow_blank=True)
    service = serializers.IntegerField(min_value=1, required=False)
    provider = serializers.IntegerField(min_value=1, required=False)
    date = serializers.DateField(required=False)
    page = serializers.IntegerField(min_value=1, default=1)
    page_size = serializers.IntegerField(min_value=1, max_value=20, default=20)
    compact = serializers.BooleanField(default=False)

    def validate_date(self, value):
        if value <= date.min or value >= date.max - timedelta(days=1):
            raise serializers.ValidationError("Choose a valid service date.")
        return value
