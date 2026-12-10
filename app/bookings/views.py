from django.db.models import Q
from rest_framework import exceptions, generics
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.accounts.models import CleanerProfile, User
from app.accounts.permissions import IsPortalAdmin
from app.services.models import ServiceAddOn
from app.services.views import CatalogAdminView, ManageCatalog

from .models import Booking, Provider, Variant
from .serializers import BookingAction, BookingRequest, ProviderSerializer, VariantSerializer
from .services import booking_data, build_quote, change_booking, create_booking, total, visible_bookings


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
        return Response(booking_data(booking, request.user))


class Availability(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "head", "options"]

    def profile(self, request):
        if request.user.role != User.Role.CLEANER:
            raise exceptions.PermissionDenied()
        return request.user.cleaner_profile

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
            **(ProviderSerializer(profile.dispatch).data if hasattr(profile, "dispatch")
               else {"zones": [], "cleaning": False, "truck": False, "crew_size": 1}),
        } for profile in profiles])


class ProviderDetail(CatalogAdminView, APIView):
    permission_classes = [IsAuthenticated, ManageCatalog]
    http_method_names = ["post", "options"]

    def post(self, request, cleaner_id):
        if not CleanerProfile.objects.filter(pk=cleaner_id, user__role=User.Role.CLEANER).exists():
            raise exceptions.NotFound()
        serializer = ProviderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        provider, _ = Provider.objects.update_or_create(cleaner_id=cleaner_id, defaults=serializer.validated_data)
        return Response(ProviderSerializer(provider).data)
