from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone
from rest_framework.exceptions import APIException, NotFound, PermissionDenied, ValidationError

from app.accounts.models import CleanerProfile, CleanerVerification, User

from .models import Booking, BookingAssignment, BookingEvent, Offer, Provider, ProviderAvailability, ProviderService, Variant


class BookingConflict(APIException):
    status_code = 409
    default_detail = "The booking changed or is no longer available."


def eligible_providers(booking):
    skills = ProviderService.objects.filter(provider_id=OuterRef("pk"))
    windows = ProviderAvailability.objects.filter(provider_id=OuterRef("pk"))
    providers = Provider.objects.filter(
        cleaner__user__is_active=True, cleaner__user__role=User.Role.CLEANER,
        cleaner__approval_status=CleanerProfile.Status.APPROVED,
        cleaner__verifications__check_type=CleanerVerification.Check.BACKGROUND_CHECK,
        cleaner__verifications__status=CleanerVerification.Status.VERIFIED,
    ).filter(
        ~Exists(skills) | Exists(skills.filter(service_id=booking.variant.service_id)),
        ~Exists(windows) | Exists(windows.filter(starts_at__lte=booking.scheduled_at, ends_at__gte=booking.ends_at)),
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
    providers = eligible_providers(booking)
    Offer.objects.bulk_create(
        [Offer(booking=booking, provider=provider) for provider in providers],
        ignore_conflicts=True,
    )
    booking.offers.filter(
        provider_id__in=[provider.pk for provider in providers], status=Offer.Status.CLOSED,
        responded_at__isnull=True,
    ).update(status=Offer.Status.PENDING)


def record_event(booking, actor, event_type, previous="", reason=""):
    BookingEvent.objects.create(
        booking=booking, actor=actor, event_type=event_type, from_status=previous,
        to_status=booking.status, reason=reason,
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
    if created:
        if not review:
            dispatch(booking)
        record_event(booking, customer, "created")
    return booking, created


def close_assignment(booking, reason):
    booking.assignments.filter(ended_at__isnull=True).update(ended_at=timezone.now(), end_reason=reason)


def assign(booking, provider_id, actor, reason):
    if booking.provider_id is not None and booking.provider_id == provider_id:
        return
    provider = Provider.objects.select_for_update().filter(pk=provider_id).first()
    offer = booking.offers.filter(provider=provider, status=Offer.Status.ACCEPTED).first() if provider else None
    if not offer or provider.pk not in {item.pk for item in eligible_providers(booking)}:
        raise BookingConflict()
    previous = booking.status
    close_assignment(booking, reason or "Reassigned")
    booking.provider = provider
    booking.status = Booking.Status.ASSIGNED
    booking.save(update_fields=["provider", "status"])
    BookingAssignment.objects.create(
        booking=booking, provider=provider, offer=offer, assigned_by=actor,
        scheduled_at=booking.scheduled_at, ends_at=booking.ends_at, agreed_payout=booking.payout,
    )
    booking.offers.filter(status=Offer.Status.PENDING).update(status=Offer.Status.CLOSED)
    record_event(booking, actor, "reassigned" if previous == Booking.Status.ASSIGNED else "assigned", previous, reason)


def visible_bookings(user):
    bookings = Booking.objects.select_related("customer", "provider__cleaner__user", "variant")
    if user.role == User.Role.CUSTOMER:
        return bookings.filter(customer=user)
    if user.role == User.Role.CLEANER:
        return bookings.filter(
            Q(provider__cleaner__user=user) | Q(
                status=Booking.Status.OFFERED, scheduled_at__gt=timezone.now(), offers__provider__cleaner__user=user,
                offers__status__in=[Offer.Status.PENDING, Offer.Status.ACCEPTED],
            )
        ).distinct()
    return bookings if user.role in {User.Role.SUPER_ADMIN, User.Role.OPERATIONS, User.Role.SUPPORT} else bookings.none()


def booking_fields(booking):
    return {
        "id": booking.pk, "reference": booking.reference, "package_name": booking.package_name, "kind": booking.kind, "zone": booking.zone,
        "scheduled_at": booking.scheduled_at, "ends_at": booking.ends_at,
        "status": booking.status, "status_label": booking.get_status_display(),
        "emergency": booking.emergency, "crew_size": booking.crew_size,
    }


def booking_summary(booking, user):
    data = booking_fields(booking)
    if booking.provider_id:
        cleaner = booking.provider.cleaner.user
        data["provider_name"] = cleaner.get_full_name() or cleaner.email
    if user.role in {User.Role.SUPER_ADMIN, User.Role.OPERATIONS}:
        data.update(
            customer_name=booking.customer.get_full_name() or booking.customer.email or "Customer",
            customer_email=booking.customer.email,
            help_requested_at=booking.help_requested_at,
        )
    return data


def booking_data(booking, user):
    customer = user.role == User.Role.CUSTOMER
    provider = user.role == User.Role.CLEANER
    assigned = booking.provider_id is not None and booking.provider.cleaner.user_id == user.pk
    data = booking_fields(booking)
    if not customer:
        data["payout"] = None if booking.payout is None else str(booking.payout)
    if provider and booking.status == Booking.Status.OFFERED:
        data["offer_status"] = booking.offers.filter(provider__cleaner__user=user).values_list("status", flat=True).first()
    if not provider:
        data.update(subtotal=str(booking.subtotal), price_lines=booking.price_lines)
    if customer or assigned or user.role in {User.Role.SUPER_ADMIN, User.Role.OPERATIONS}:
        data.update(
            address=booking.address, destination=booking.destination, notes=booking.notes,
            customer_name=booking.customer.get_full_name() or "Customer", checklist=booking.checklist,
            help_requested_at=booking.help_requested_at,
        )
    if not provider and not customer:
        offers = list(booking.offers.select_related("provider__cleaner__user").order_by("sent_at", "pk"))
        eligible = {item.pk for item in eligible_providers(booking)} if (
            offers and booking.status in {Booking.Status.OFFERED, Booking.Status.ASSIGNED}
            and booking.scheduled_at > timezone.now()
        ) else set()
        data.update(
            candidate_ids=[offer.provider_id for offer in offers
                           if offer.status == Offer.Status.ACCEPTED and offer.provider_id in eligible],
            service_id=booking.variant.service_id,
            offers=[{
                "provider_id": offer.provider_id, "name": (
                    offer.provider.cleaner.user.get_full_name() or offer.provider.cleaner.user.email or f"Cleaner {offer.provider_id}"
                ), "status": offer.status, "responded_at": offer.responded_at,
                "eligible": offer.provider_id in eligible,
            } for offer in offers],
            assigned_provider=booking.provider_id,
            created_at=booking.created_at,
            provider_name=(
                booking.provider.cleaner.user.get_full_name() or booking.provider.cleaner.user.email
            ) if booking.provider_id else None,
        )
        if user.role in {User.Role.SUPER_ADMIN, User.Role.OPERATIONS}:
            data.update(
                customer_name=booking.customer.get_full_name() or booking.customer.email or "Customer",
                customer_email=booking.customer.email, customer_phone=booking.customer.phone_number,
            )
            if booking.provider_id:
                cleaner = booking.provider.cleaner
                data.update(
                    provider_email=cleaner.user.email, provider_phone=(
                        cleaner.user.phone_number or getattr(getattr(cleaner, "application", None), "contact_phone", None)
                    ),
                    provider_photo=cleaner.profile_photo,
                )
    return data


def admin_booking_history(booking):
    return {
        "events": [{
            "id": event.pk, "type": event.event_type, "status": event.get_to_status_display(),
            "actor": event.actor.get_full_name() or event.actor.email or event.actor.get_role_display() if event.actor else None,
            "reason": event.reason, "at": event.created_at,
        } for event in booking.events.select_related("actor")[:100]],
        "assignments": [{
            "id": item.pk,
            "name": item.provider.cleaner.user.get_full_name() or item.provider.cleaner.user.email or f"Cleaner {item.provider_id}",
            "payout": str(item.agreed_payout) if item.agreed_payout is not None else None,
            "at": item.assigned_at, "ended_at": item.ended_at, "reason": item.end_reason,
        } for item in booking.assignments.select_related("provider__cleaner__user").order_by("-pk")[:100]],
    }


@transaction.atomic
def change_booking(user, booking_id, fields):
    # Scope the lookup first, then lock the single booking row.
    if not visible_bookings(user).filter(pk=booking_id).exists():
        raise NotFound()
    booking = Booking.objects.select_for_update().get(pk=booking_id)
    action = fields["action"]
    previous = booking.status
    state = Booking.Status
    admin = user.role in {User.Role.SUPER_ADMIN, User.Role.OPERATIONS}
    customer = booking.customer_id == user.pk
    assigned = booking.provider_id is not None and booking.provider.cleaner.user_id == user.pk

    if action in {"release", "dispatch", "assign", "reschedule", "unassign", "edit_details", "add_note"} and not admin:
        raise PermissionDenied()
    if action in {"advance", "help"} and not assigned:
        raise PermissionDenied()
    if action == "approve" and not customer:
        raise PermissionDenied()

    if action == "add_note":
        record_event(booking, user, "note", previous, fields["note"])
        return booking
    if action == "edit_details" and booking.status in {state.REVIEW, state.APPROVAL, state.OFFERED, state.ASSIGNED}:
        if "destination" in fields and booking.kind != Variant.Kind.MOVING:
            raise ValidationError("Only moving bookings have a destination.")
        fields_to_save = {key: fields[key] for key in ("address", "destination", "notes") if key in fields}
        if any(getattr(booking, key) != value for key, value in fields_to_save.items()):
            for key, value in fields_to_save.items():
                setattr(booking, key, value)
            booking.save(update_fields=list(fields_to_save))
            record_event(booking, user, "edited", previous, "Service address or booking instructions updated.")
        return booking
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
    elif action == "assign" and booking.status in {state.OFFERED, state.ASSIGNED} and booking.scheduled_at > timezone.now():
        assign(booking, fields["provider"], user, fields.get("reason", ""))
        return booking
    elif action in {"accept", "decline"} and user.role == User.Role.CLEANER and booking.status == state.OFFERED and booking.scheduled_at > timezone.now():
        offer = booking.offers.filter(provider__cleaner__user=user).first()
        if not offer or offer.status not in {Offer.Status.PENDING, Offer.Status.ACCEPTED}:
            raise NotFound()
        target_status = Offer.Status.ACCEPTED if action == "accept" else Offer.Status.DECLINED
        if offer.status != target_status:
            if action == "accept" and offer.provider_id not in {item.pk for item in eligible_providers(booking)}:
                raise BookingConflict()
            offer.status = target_status
            offer.responded_at = timezone.now()
            offer.save(update_fields=["status", "responded_at"])
            record_event(booking, user, action, previous)
        return booking
    elif action in {"unassign", "withdraw"} and booking.status == state.ASSIGNED and (admin or assigned):
        close_assignment(booking, fields.get("reason") or "Cleaner released")
        booking.offers.filter(provider_id=booking.provider_id).update(status=Offer.Status.DECLINED, responded_at=timezone.now())
        booking.status = state.OFFERED
        booking.provider = None
        if booking.scheduled_at > timezone.now():
            dispatch(booking)
    elif action == "reschedule" and booking.status in {state.REVIEW, state.APPROVAL, state.OFFERED, state.ASSIGNED}:
        scheduled_at = fields["scheduled_at"]
        if scheduled_at <= timezone.now():
            raise ValidationError("Choose a future appointment.")
        if scheduled_at == booking.scheduled_at:
            return booking
        duration = booking.ends_at - booking.scheduled_at
        booking.scheduled_at = scheduled_at
        booking.ends_at = scheduled_at + duration
        if booking.status in {state.OFFERED, state.ASSIGNED}:
            close_assignment(booking, "Rescheduled")
            booking.provider = None
            booking.status = state.OFFERED
            booking.offers.filter(status__in=[Offer.Status.ACCEPTED, Offer.Status.PENDING]).update(
                status=Offer.Status.CLOSED, responded_at=None,
            )
            dispatch(booking)
        booking.save(update_fields=["scheduled_at", "ends_at"])
    elif action == "cancel" and (customer or admin) and booking.status in {state.REVIEW, state.APPROVAL, state.OFFERED, state.ASSIGNED}:
        close_assignment(booking, fields.get("reason") or "Cancelled")
        booking.offers.filter(status__in=[Offer.Status.ACCEPTED, Offer.Status.PENDING]).update(status=Offer.Status.CLOSED)
        booking.status = state.CANCELLED
        booking.provider = None
    elif action == "help" and booking.status in {state.EN_ROUTE, state.ACTIVE, state.IN_TRANSIT}:
        if booking.help_requested_at:
            return booking
        booking.help_requested_at = timezone.now()
    elif action == "resolve_help" and admin and booking.help_requested_at:
        booking.help_requested_at = None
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
        if status == state.COMPLETE:
            close_assignment(booking, "Completed")
    else:
        raise BookingConflict()
    booking.save(update_fields=["status", "provider", "subtotal", "payout", "price_lines", "help_requested_at"])
    record_event(booking, user, action, previous, fields.get("reason", ""))
    return booking
