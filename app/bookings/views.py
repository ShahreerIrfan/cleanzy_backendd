from datetime import datetime, time, timedelta
import re
from uuid import UUID
from zoneinfo import ZoneInfo

from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import CharField, Q, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone
from rest_framework import exceptions, generics
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.accounts.models import CleanerProfile, User
from app.accounts.permissions import IsPortalAdmin
from app.services.models import ServiceAddOn
from app.services.views import CatalogAdminView, ManageCatalog

from .models import Booking, BookingMessage, Provider, ProviderAvailability, ProviderService, Variant
from .serializers import AdminBookingQuery, AvailabilityWindows, BookingAction, BookingReply, BookingRequest, ProviderSerializer, VariantSerializer
from .services import MANAGERS, admin_booking_history, booking_data, booking_summary, build_quote, change_booking, create_booking, total, visible_bookings


TORONTO = ZoneInfo("America/Toronto")


def service_day(day):
    start = datetime.combine(day, time.min, tzinfo=TORONTO)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=TORONTO)
    return Q(scheduled_at__gte=start, scheduled_at__lt=end)


class AdminBookingQueue(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated, IsPortalAdmin]

    def get(self, request):
        serializer = AdminBookingQuery(data=request.query_params)
        serializer.is_valid(raise_exception=True)
        fields = serializer.validated_data
        queryset = visible_bookings(request.user)
        today = service_day(timezone.localdate(timezone=TORONTO))
        attention = Q(status__in=[Booking.Status.REVIEW, Booking.Status.OFFERED]) | Q(
            help_requested_at__isnull=False,
        ) & ~Q(status__in=[Booking.Status.COMPLETE, Booking.Status.CANCELLED])
        in_progress = Q(status__in=[Booking.Status.EN_ROUTE, Booking.Status.ACTIVE, Booking.Status.IN_TRANSIT])
        counts = {
            "all": queryset.count(), "attention": queryset.filter(attention).count(),
            "today": queryset.filter(today).count(), "in_progress": queryset.filter(in_progress).count(),
        }
        queue = fields["queue"]
        if queue == "attention":
            queryset = queryset.filter(attention).order_by("scheduled_at", "id")
        if queue == "today":
            queryset = queryset.filter(today).order_by("scheduled_at", "id")
        if queue == "in_progress":
            queryset = queryset.filter(in_progress).order_by("scheduled_at", "id")
        if "date" in fields:
            queryset = queryset.filter(service_day(fields["date"]))
        for key, parameter in [("status", "status"), ("zone", "zone"), ("service", "variant__service_id"), ("provider", "provider_id")]:
            if key in fields:
                queryset = queryset.filter(**{parameter: fields[key]})
        if search := fields.get("search"):
            queryset = queryset.alias(customer_full_name=Concat("customer__first_name", Value(" "), "customer__last_name"))
            match = Q(customer_full_name__icontains=search) | Q(customer__email__icontains=search) | Q(package_name__icontains=search)
            if request.user.role in {User.Role.SUPER_ADMIN, User.Role.OPERATIONS}:
                match |= Q(address__icontains=search)
            identifier = search.removeprefix("#")
            match |= Q(reference__iexact=identifier) | Q(reference__iexact=f"bk-{identifier}")
            try:
                match |= Q(pk=UUID(identifier))
            except ValueError:
                if re.fullmatch(r"[0-9a-fA-F]{8}", identifier):
                    queryset = queryset.alias(booking_reference=Cast("pk", output_field=CharField()))
                    match |= Q(booking_reference__istartswith=identifier)
            queryset = queryset.filter(match)
        page = Paginator(queryset, fields["page_size"]).get_page(fields["page"])
        serialize = booking_summary if fields["compact"] else booking_data
        return Response({
            "items": [serialize(booking, request.user) for booking in page],
            "page": page.number, "pages": page.paginator.num_pages, "total": page.paginator.count, "counts": counts,
        })


class AdminBookingDetail(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated, IsPortalAdmin]

    def get(self, request, booking_id=None, reference=None):
        queryset = visible_bookings(request.user)
        booking = (queryset.filter(pk=booking_id) if booking_id else queryset.filter(reference=reference)).first()
        if booking is None:
            raise exceptions.NotFound()
        return Response(booking_data(booking, request.user, operations=True))


def message_payload(row):
    return {
        "id": row.pk, "booking": row.booking.reference, "body": row.body, "at": row.created_at, "read_at": row.read_at,
        "sender": (row.sender.get_full_name() or row.sender.email or "Cleenzy Admin") if row.sender else "Cleenzy",
        "recipient": {User.Role.CUSTOMER: "Customer", User.Role.CLEANER: "Cleaner"}.get(row.recipient.role, "Admin"),
        "can_reply": bool(row.sender_id and row.sender.role in MANAGERS and row.recipient.role not in MANAGERS),
    }


class BookingInbox(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        queryset = BookingMessage.objects.filter(recipient=request.user).select_related("booking", "sender", "recipient")
        return Response([message_payload(row) for row in queryset[:100]])

    def post(self, request):
        if request.data == {"read_all": True}:
            BookingMessage.objects.filter(recipient=request.user, read_at__isnull=True).update(read_at=timezone.now())
        else:
            serializer = BookingReply(data=request.data)
            serializer.is_valid(raise_exception=True)
            original = BookingMessage.objects.filter(
                pk=serializer.validated_data["reply_to"], recipient=request.user,
                sender__role__in=MANAGERS, sender__is_active=True,
            ).first()
            if original is None or request.user.role not in {User.Role.CUSTOMER, User.Role.CLEANER}:
                raise exceptions.NotFound()
            BookingMessage.objects.create(
                booking_id=original.booking_id, sender=request.user, recipient_id=original.sender_id,
                body=serializer.validated_data["body"],
            )
        return self.get(request)


class AdminBookingMessages(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated, IsPortalAdmin]

    def get(self, request, booking_id):
        if request.user.role not in MANAGERS:
            raise exceptions.PermissionDenied()
        booking = visible_bookings(request.user).filter(pk=booking_id).first()
        if booking is None:
            raise exceptions.NotFound()
        return Response([message_payload(row) for row in booking.messages.filter(sender__isnull=False)
                         .select_related("sender", "booking", "recipient")[:100]])


class AdminBookingHistory(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated, IsPortalAdmin]

    def get(self, request, booking_id):
        booking = visible_bookings(request.user).filter(pk=booking_id).first()
        if booking is None:
            raise exceptions.NotFound()
        return Response(admin_booking_history(booking))


class Catalog(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        variants = list(Variant.objects.filter(
            Q(service__category__isnull=True) | Q(service__category__is_active=True),
            is_active=True, service__is_active=True,
        ).select_related("service"))
        options = {}
        for item in ServiceAddOn.objects.filter(
            service_id__in={variant.service_id for variant in variants}, is_active=True, add_on__is_active=True,
        ).select_related("add_on"):
            options.setdefault(item.service_id, []).append({
                "id": item.add_on_id, "name": item.add_on.name, "price": str(item.effective_price),
            })
        return Response([{
            "id": variant.pk, "name": variant.name, "kind": variant.kind, "service_name": variant.service.name,
            "price": str(variant.price), "crew_size": variant.crew_size,
            "included_km": str(variant.included_km), "extra_km_rate": str(variant.extra_km_rate),
            "add_ons": options.get(variant.service_id, []),
        } for variant in variants])


class BookingList(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "head", "options"]

    def get(self, request):
        queryset = visible_bookings(request.user)
        return Response([booking_data(item, request.user) for item in queryset[:100]])

    def post(self, request):
        if request.user.role != User.Role.CUSTOMER:
            raise exceptions.PermissionDenied()
        serializer = BookingRequest(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = serializer.validated_data
        if "request_key" not in fields:
            raise exceptions.ValidationError("A unique request key is required.")
        booking, created = create_booking(request.user, fields)
        return Response(booking_data(booking, request.user), status=201 if created else 200)


class Quote(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ["post", "options"]

    def post(self, request):
        if request.user.role != User.Role.CUSTOMER:
            raise exceptions.PermissionDenied()
        serializer = BookingRequest(data=request.data)
        serializer.is_valid(raise_exception=True)
        _, lines, duration = build_quote(serializer.validated_data)
        return Response({"price_lines": lines, "subtotal": str(total(lines)), "duration_minutes": duration})


class Action(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ["post", "options"]

    def post(self, request, booking_id):
        serializer = BookingAction(data=request.data)
        serializer.is_valid(raise_exception=True)
        booking = change_booking(request.user, booking_id, serializer.validated_data)
        return Response(booking_data(booking, request.user, operations=True))


class Availability(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "head", "options"]

    def profile(self, request):
        if request.user.role != User.Role.CLEANER:
            raise exceptions.PermissionDenied()
        profile = CleanerProfile.objects.filter(user=request.user).first()
        if profile is None:
            raise exceptions.NotFound()
        return profile

    def get(self, request):
        profile = self.profile(request)
        return Response({"online": profile.is_online, "notifications": profile.nearby_job_notifications_enabled})

    def post(self, request):
        profile = self.profile(request)
        value = request.data.get("online") if isinstance(request.data, dict) else None
        if not isinstance(value, bool) or set(request.data) != {"online"}:
            raise exceptions.ValidationError()
        profile.is_online = value
        profile.save(update_fields=["is_online"])
        return Response({"online": value, "notifications": profile.nearby_job_notifications_enabled})


class AvailabilitySchedule(Availability):
    def get(self, request):
        profile = self.profile(request)
        provider = Provider.objects.filter(cleaner=profile).first()
        return Response({
            "configured": provider is not None,
            "windows": availability_window_data(provider),
        })

    @transaction.atomic
    def post(self, request):
        profile = self.profile(request)
        provider = Provider.objects.select_for_update().filter(cleaner=profile).first()
        if provider is None:
            raise exceptions.NotFound()
        serializer = AvailabilityWindows(data=request.data)
        serializer.is_valid(raise_exception=True)
        provider.availability_windows.all().delete()
        ProviderAvailability.objects.bulk_create(
            ProviderAvailability(provider=provider, **window) for window in serializer.validated_data["windows"]
        )
        return Response({"configured": True, "windows": availability_window_data(provider)})


def availability_window_data(provider):
    return list(provider.availability_windows.values("starts_at", "ends_at")) if provider else []


class VariantList(CatalogAdminView, generics.ListCreateAPIView):
    queryset = Variant.objects.select_related("service")
    serializer_class = VariantSerializer


class VariantDetail(CatalogAdminView, generics.UpdateAPIView):
    queryset = Variant.objects.select_related("service")
    serializer_class = VariantSerializer
    http_method_names = ["patch", "options"]


class Providers(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated, IsPortalAdmin]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        profiles = CleanerProfile.objects.select_related("user", "dispatch").filter(user__role=User.Role.CLEANER)
        return Response([{
            "id": profile.pk, "provider_id": profile.dispatch.pk if hasattr(profile, "dispatch") else None,
            "name": profile.user.get_full_name() or profile.user.email or f"Cleaner {profile.pk}",
            "status": profile.approval_status,
            "services": list(profile.dispatch.service_skills.values_list("service_id", flat=True)) if hasattr(profile, "dispatch") else [],
            **(ProviderSerializer(profile.dispatch).data if hasattr(profile, "dispatch")
               else {"zones": [], "cleaning": False, "truck": False, "crew_size": 1}),
        } for profile in profiles])


class ProviderDetail(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated, ManageCatalog]
    http_method_names = ["post", "options"]

    @transaction.atomic
    def post(self, request, cleaner_id):
        if not CleanerProfile.objects.filter(pk=cleaner_id, user__role=User.Role.CLEANER).exists():
            raise exceptions.NotFound()
        serializer = ProviderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = dict(serializer.validated_data)
        services = fields.pop("service_skills", None)
        provider, _ = Provider.objects.update_or_create(cleaner_id=cleaner_id, defaults=fields)
        if services is not None:
            provider.service_skills.exclude(service__in=services).delete()
            ProviderService.objects.bulk_create(
                [ProviderService(provider=provider, service=service) for service in services], ignore_conflicts=True,
            )
        return Response(ProviderSerializer(provider).data)
