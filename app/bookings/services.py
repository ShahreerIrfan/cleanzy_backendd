from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError

from app.accounts.models import CleanerProfile, CleanerVerification, User

from .models import Booking, Offer, Provider, Variant


class BookingConflict(APIException):
    status_code = 409
    default_detail = "The booking changed or is no longer available."


def eligible_providers(booking):
    providers = Provider.objects.filter(
        cleaner__user__is_active=True, cleaner__user__role=User.Role.CLEANER,
        cleaner__approval_status=CleanerProfile.Status.APPROVED,
        cleaner__verifications__check_type=CleanerVerification.Check.BACKGROUND_CHECK,
        cleaner__verifications__status=CleanerVerification.Status.VERIFIED,
    ).select_related("cleaner__user")
    if booking.emergency:
        providers = providers.filter(cleaner__is_online=True)
    if booking.kind == Variant.Kind.MOVING:
        providers = providers.filter(truck=True, crew_size__gte=booking.crew_size)
    else:
        providers = providers.filter(cleaning=True)
    busy = Booking.objects.filter(
        scheduled_at__lt=booking.ends_at, ends_at__gt=booking.scheduled_at, provider__isnull=False,
        status__in=[Booking.Status.ASSIGNED, Booking.Status.EN_ROUTE, Booking.Status.ACTIVE, Booking.Status.IN_TRANSIT],
    ).exclude(pk=booking.pk).values("provider_id")
    return [
        provider for provider in providers.exclude(pk__in=busy)
        if booking.zone in provider.zones and (not booking.destination_zone or booking.destination_zone in provider.zones)
    ]


def dispatch(booking):
    Offer.objects.bulk_create(
        [Offer(booking=booking, provider=provider) for provider in eligible_providers(booking)],
        ignore_conflicts=True,
    )


def line(label, amount):
    return {"label": label, "amount": str(amount.quantize(Decimal(".01"), rounding=ROUND_HALF_UP))}


def build_quote(fields):
    variant = Variant.objects.select_related("service").filter(
        Q(service__category__isnull=True) | Q(service__category__is_active=True),
        pk=fields["variant"], is_active=True, service__is_active=True,
    ).first()
    if not variant:
        raise ValidationError("Select an available package.")
    moving = variant.kind == Variant.Kind.MOVING
    distance = fields.get("distance_km")
    destination = fields.get("destination", "")
    destination_zone = fields.get("destination_zone", "")
    if moving and not (destination and destination_zone and distance is not None):
        raise ValidationError("Moving needs destination, region and estimated route distance.")
    if not moving and (destination or destination_zone or distance is not None):
        raise ValidationError("Destination and distance apply only to moving.")
    add_on_ids = set(fields["add_ons"])
    options = list(variant.service.options.filter(
        add_on_id__in=add_on_ids, is_active=True, add_on__is_active=True,
    ).select_related("add_on"))
    if len(options) != len(add_on_ids):
        raise ValidationError("An add-on is no longer available.")
    lines = [line(variant.name, variant.price)]
    lines.extend(line(option.add_on.name, option.effective_price) for option in options)
    if moving:
        extra_km = max(Decimal(0), distance - variant.included_km)
        if extra_km:
            lines.append(line(f"Estimated distance surcharge ({extra_km:g} km)", extra_km * variant.extra_km_rate))
    duration = variant.duration_minutes + sum(option.effective_duration_minutes for option in options)
    if duration > 7 * 24 * 60:
        raise ValidationError("The duration requires a custom quote.")
    return variant, lines, duration


def total(lines):
    return sum((Decimal(item["amount"]) for item in lines), Decimal("0.00"))


@transaction.atomic
def create_booking(customer, fields):
    key = fields["request_key"]
    previous = Booking.objects.filter(customer=customer, request_key=key).first()
    if previous:
        return previous, False
    variant, lines, duration = build_quote(fields)
    if "expected_subtotal" in fields and fields["expected_subtotal"] != total(lines):
        raise BookingConflict()
    scheduled = fields["scheduled_at"]
    now = timezone.now()
    if scheduled <= now or (not fields["emergency"] and scheduled < now + timedelta(days=7)):
        raise ValidationError("Choose a future time at least seven days ahead, or request emergency review.")
    review = fields["needs_review"] or fields["emergency"] or variant.kind == Variant.Kind.MOVING or variant.payout is None
    booking, created = Booking.objects.get_or_create(customer=customer, request_key=key, defaults={
        "variant": variant, "package_name": f"{variant.service.name} · {variant.name}", "kind": variant.kind,
        "crew_size": variant.crew_size, "zone": fields["zone"], "address": fields["address"],
        "destination_zone": fields.get("destination_zone", ""), "destination": fields.get("destination", ""),
        "distance_km": fields.get("distance_km"), "scheduled_at": scheduled,
        "ends_at": scheduled + timedelta(minutes=duration), "emergency": fields["emergency"], "notes": fields.get("notes", ""),
        "status": Booking.Status.REVIEW if review else Booking.Status.OFFERED,
        "subtotal": total(lines), "payout": variant.payout, "price_lines": lines,
        "checklist": variant.service.checklist if variant.kind == Variant.Kind.CLEANING else [],
    })
    if created and not review:
        dispatch(booking)
    return booking, created


def assign(booking, provider_id):
    # Lock both the booking and provider so one crew cannot accept overlapping slots.
    provider = Provider.objects.select_for_update().filter(pk=provider_id).first()
    if not provider or provider.pk not in {item.pk for item in eligible_providers(booking)}:
        raise BookingConflict()
    updated = Booking.objects.filter(pk=booking.pk, status=booking.status, provider_id=booking.provider_id).update(
        provider=provider, status=Booking.Status.ASSIGNED,
    )
    if not updated:
        raise BookingConflict()


def visible_bookings(user):
    bookings = Booking.objects.select_related("customer", "provider__cleaner__user")
    if user.role == User.Role.CUSTOMER:
        return bookings.filter(customer=user)
    if user.role == User.Role.CLEANER:
        return bookings.filter(
            Q(provider__cleaner__user=user) | Q(status=Booking.Status.OFFERED, offers__provider__cleaner__user=user)
        ).distinct()
    return bookings


def booking_data(booking, user):
    customer = user.role == User.Role.CUSTOMER
    provider = user.role == User.Role.CLEANER
    assigned = booking.provider_id is not None and booking.provider.cleaner.user_id == user.pk
    data = {
        "id": booking.pk, "package_name": booking.package_name, "kind": booking.kind, "zone": booking.zone,
        "scheduled_at": booking.scheduled_at, "status": booking.status, "status_label": booking.get_status_display(),
        "emergency": booking.emergency, "crew_size": booking.crew_size,
    }
    if not customer:
        data["payout"] = None if booking.payout is None else str(booking.payout)
    if not provider:
        data.update(subtotal=str(booking.subtotal), price_lines=booking.price_lines)
    if customer or assigned or user.role in {User.Role.SUPER_ADMIN, User.Role.OPERATIONS}:
        data.update(
            address=booking.address, destination=booking.destination, notes=booking.notes,
            customer_name=booking.customer.get_full_name() or "Customer", checklist=booking.checklist,
            help_requested_at=booking.help_requested_at,
        )
    if not provider and not customer:
        data.update(
            candidate_ids=[provider.pk for provider in eligible_providers(booking)]
            if booking.status in {Booking.Status.OFFERED, Booking.Status.ASSIGNED} else [],
            assigned_provider=booking.provider_id,
            provider_name=(
                booking.provider.cleaner.user.get_full_name() or booking.provider.cleaner.user.email
            ) if booking.provider_id else None,
        )
    return data


@transaction.atomic
def change_booking(user, booking_id, fields):
    # Scope the lookup first, then lock the single booking row.
    if not visible_bookings(user).filter(pk=booking_id).exists():
        raise NotFound()
    booking = Booking.objects.select_for_update().get(pk=booking_id)
    action = fields["action"]
    state = Booking.Status
    admin = user.role in {User.Role.SUPER_ADMIN, User.Role.OPERATIONS}
    customer = booking.customer_id == user.pk
    assigned = booking.provider_id is not None and booking.provider.cleaner.user_id == user.pk

    if action in {"release", "dispatch", "assign"} and not admin:
        raise PermissionDenied()
    if action in {"advance", "help"} and not assigned:
        raise PermissionDenied()
    if action == "approve" and not customer:
        raise PermissionDenied()

    if action == "release" and booking.status == state.REVIEW and booking.scheduled_at > timezone.now():
        payout = fields.get("payout", booking.payout)
        adjustment = fields.get("adjustment", Decimal("0.00"))
        if adjustment and not fields.get("reason"):
            raise ValidationError("Enter a reason for the extra charge.")
        if adjustment:
            booking.price_lines.append(line(fields["reason"], adjustment))
        booking.subtotal = total(booking.price_lines)
        if payout is None or payout > booking.subtotal:
            raise ValidationError("Enter a valid provider payout.")
        booking.payout = payout
        booking.status = state.APPROVAL
    elif action == "approve" and booking.status == state.APPROVAL and booking.scheduled_at > timezone.now():
        booking.status = state.OFFERED
        dispatch(booking)
    elif action == "dispatch" and booking.status == state.OFFERED and booking.scheduled_at > timezone.now():
        dispatch(booking)
        return booking
    elif action == "assign" and booking.status in {state.OFFERED, state.ASSIGNED} and booking.scheduled_at > timezone.now():
        assign(booking, fields.get("provider"))
        booking.refresh_from_db()
        return booking
    elif action == "accept" and user.role == User.Role.CLEANER and booking.status == state.OFFERED and booking.scheduled_at > timezone.now():
        offer = booking.offers.filter(provider__cleaner__user=user).first()
        if not offer:
            raise NotFound()
        assign(booking, offer.provider_id)
        booking.refresh_from_db()
        return booking
    elif action == "cancel" and (customer or admin) and booking.status in {state.REVIEW, state.APPROVAL, state.OFFERED, state.ASSIGNED}:
        booking.status = state.CANCELLED
        booking.provider = None
    elif action == "help" and booking.status in {state.EN_ROUTE, state.ACTIVE, state.IN_TRANSIT}:
        booking.help_requested_at = booking.help_requested_at or timezone.now()
    elif action == "advance":
        transitions = {state.ASSIGNED: state.EN_ROUTE, state.EN_ROUTE: state.ACTIVE}
        if booking.kind == Variant.Kind.MOVING:
            transitions.update({state.ACTIVE: state.IN_TRANSIT, state.IN_TRANSIT: state.COMPLETE})
        else:
            transitions[state.ACTIVE] = state.COMPLETE
        status = transitions.get(booking.status)
        if status is None:
            raise BookingConflict()
        if status == state.COMPLETE and booking.kind == Variant.Kind.CLEANING:
            count = sum(len(group["items"]) for group in booking.checklist)
            if set(fields.get("completed", [])) != set(range(count)):
                raise ValidationError("Complete every checklist item before finishing.")
        booking.status = status
    else:
        raise BookingConflict()
    booking.save(update_fields=["status", "provider", "subtotal", "payout", "price_lines", "help_requested_at"])
    return booking
