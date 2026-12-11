import uuid

from django.conf import settings
from django.db import IntegrityError, models, transaction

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
    reference = models.SlugField(max_length=35, unique=True, editable=False)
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
    selected_add_ons = models.JSONField(default=list)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "scheduled_at"], name="booking_status_schedule")]
        constraints = [models.UniqueConstraint(fields=["customer", "request_key"], name="unique_customer_booking_request")]

    def save(self, **kwargs):
        if self.reference:
            return super().save(**kwargs)
        self.reference = f"bk-{self.id.hex[:8]}"
        using = kwargs.get("using")
        try:
            with transaction.atomic(using=using):
                return super().save(**kwargs)
        except IntegrityError:
            if not type(self).objects.using(using).filter(reference=self.reference).exists():
                raise
            self.reference = f"bk-{self.id.hex}"
            return super().save(**kwargs)


class Offer(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACCEPTED = "accepted", "Accepted"
        DECLINED = "declined", "Declined"
        CLOSED = "closed", "Closed"

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="offers")
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="offers")
    sent_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["booking", "provider"], name="unique_booking_provider_offer")]


class ProviderService(models.Model):
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="service_skills")
    service = models.ForeignKey(Service, on_delete=models.CASCADE)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["provider", "service"], name="unique_provider_service")]


class ProviderAvailability(models.Model):
    provider = models.ForeignKey(Provider, on_delete=models.CASCADE, related_name="availability_windows")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()

    class Meta:
        ordering = ["starts_at"]
        constraints = [models.CheckConstraint(
            condition=models.Q(ends_at__gt=models.F("starts_at")), name="provider_availability_valid_range",
        )]


class BookingAssignment(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="assignments")
    provider = models.ForeignKey(Provider, on_delete=models.PROTECT, related_name="assignments")
    offer = models.ForeignKey(Offer, null=True, blank=True, on_delete=models.SET_NULL)
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    assigned_at = models.DateTimeField(auto_now_add=True)
    scheduled_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    agreed_payout = models.DecimalField(max_digits=9, decimal_places=2, null=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=120, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=["booking"], condition=models.Q(ended_at__isnull=True), name="one_active_booking_assignment",
        )]


class BookingEvent(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    event_type = models.CharField(max_length=24)
    from_status = models.CharField(max_length=12, choices=Booking.Status.choices, blank=True)
    to_status = models.CharField(max_length=12, choices=Booking.Status.choices)
    reason = models.CharField(max_length=1000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]


class BookingMessage(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="messages")
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    body = models.CharField(max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        indexes = [models.Index(fields=["recipient", "read_at"], name="booking_message_inbox")]


class BookingSettlement(models.Model):
    booking = models.OneToOneField(Booking, on_delete=models.CASCADE, related_name="settlement")
    tax = models.DecimalField(max_digits=13, decimal_places=2)
    updated_at = models.DateTimeField(auto_now=True)


class BookingTransaction(models.Model):
    class Kind(models.TextChoices):
        PAYMENT = "payment", "Payment"
        REFUND = "refund", "Refund"
        PAYOUT = "payout", "Cleaner payout"

    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="transactions")
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    kind = models.CharField(max_length=7, choices=Kind.choices)
    amount = models.DecimalField(max_digits=13, decimal_places=2)
    reference = models.CharField(max_length=120)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["booking", "kind", "reference"], name="unique_booking_transaction_ref"),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="booking_transaction_positive"),
        ]
