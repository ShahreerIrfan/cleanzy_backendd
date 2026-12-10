import uuid

from django.conf import settings
from django.db import models

from app.services.models import Service


class Zone(models.TextChoices):
    TORONTO = "toronto", "Toronto"
    PEEL = "peel", "Peel"
    YORK = "york", "York"
    DURHAM = "durham", "Durham"
    HALTON = "halton", "Halton"


class Variant(models.Model):
    class Kind(models.TextChoices):
        CLEANING = "cleaning", "Cleaning"
        MOVING = "moving", "Moving"

    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="variants")
    name = models.CharField(max_length=140)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    price = models.DecimalField(max_digits=9, decimal_places=2)
    duration_minutes = models.PositiveIntegerField()
    payout = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True)
    crew_size = models.PositiveSmallIntegerField(default=1)
    included_km = models.DecimalField(max_digits=7, decimal_places=2, default=10)
    extra_km_rate = models.DecimalField(max_digits=8, decimal_places=2, default=1)
    is_active = models.BooleanField(default=False)

    class Meta:
        ordering = ["service__name", "price", "pk"]
        constraints = [models.UniqueConstraint(fields=["service", "name"], name="unique_variant_per_service")]


class Provider(models.Model):
    cleaner = models.OneToOneField("accounts.CleanerProfile", on_delete=models.CASCADE, related_name="dispatch")
    zones = models.JSONField(default=list)
    cleaning = models.BooleanField(default=False)
    truck = models.BooleanField(default=False)
    crew_size = models.PositiveSmallIntegerField(default=1)


class Booking(models.Model):
    class Status(models.TextChoices):
        REVIEW = "review", "Quote review"
        APPROVAL = "approval", "Awaiting customer approval"
        OFFERED = "offered", "Dispatching"
        ASSIGNED = "assigned", "Assigned"
        EN_ROUTE = "en_route", "On the way"
        ACTIVE = "active", "In progress"
        IN_TRANSIT = "in_transit", "In transit"
        COMPLETE = "complete", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="orders")
    provider = models.ForeignKey(Provider, on_delete=models.PROTECT, null=True, blank=True, related_name="bookings")
    variant = models.ForeignKey(Variant, on_delete=models.PROTECT)
    request_key = models.UUIDField()
    package_name = models.CharField(max_length=265)
    kind = models.CharField(max_length=8, choices=Variant.Kind.choices)
    crew_size = models.PositiveSmallIntegerField(default=1)
    zone = models.CharField(max_length=12, choices=Zone.choices)
    destination_zone = models.CharField(max_length=12, choices=Zone.choices, blank=True)
    address = models.CharField(max_length=240)
    destination = models.CharField(max_length=240, blank=True)
    distance_km = models.DecimalField(max_digits=7, decimal_places=2, null=True)
    scheduled_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    emergency = models.BooleanField(default=False)
    notes = models.TextField(max_length=500, blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.REVIEW)
    subtotal = models.DecimalField(max_digits=13, decimal_places=2)
    payout = models.DecimalField(max_digits=9, decimal_places=2, null=True)
    price_lines = models.JSONField(default=list)
    checklist = models.JSONField(default=list)
    help_requested_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [models.UniqueConstraint(fields=["customer", "request_key"], name="unique_customer_booking_request")]


class Offer(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="offers")
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="offers")
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["booking", "provider"], name="unique_booking_provider_offer")]
