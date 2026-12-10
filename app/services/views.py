from django.db import IntegrityError, connection
from django.db.models import Prefetch, Q
from rest_framework import exceptions, generics
from rest_framework.permissions import SAFE_METHODS, AllowAny, IsAuthenticated

from app.accounts.models import User
from app.accounts.permissions import IsPortalAdmin
from app.accounts.security import MAX_JSON_BYTES, PayloadTooLarge, validate_browser_origin

from .models import AddOn, Service, ServiceAddOn
from .serializers import AddOnSerializer, CatalogServiceSerializer, ServiceSerializer


class ManageCatalog(IsPortalAdmin):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and (
            request.method in SAFE_METHODS or request.user.role == User.Role.SUPER_ADMIN
        )


class CatalogAdminView:
    permission_classes = [IsAuthenticated, ManageCatalog]

    def initial(self, request, *args, **kwargs):
        if request.method not in SAFE_METHODS and request.method in self.allowed_methods:
            validate_browser_origin(request, required=True)
            if request.content_type.partition(";")[0].strip().lower() != "application/json":
                raise exceptions.UnsupportedMediaType(request.content_type)
            length = request.META.get("CONTENT_LENGTH", "")
            if length and (not length.isascii() or not length.isdecimal()):
                raise exceptions.ParseError()
            if length and (len(length) > 10 or int(length) > MAX_JSON_BYTES):
                raise PayloadTooLarge()
        super().initial(request, *args, **kwargs)

    def perform_create(self, serializer):
        self._save(serializer)

    def perform_update(self, serializer):
        self._save(serializer)

    @staticmethod
    def _save(serializer):
        try:
            serializer.save()
        except IntegrityError:
            raise exceptions.ValidationError("The catalog changed. Reload and try again.") from None

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response


class ServiceList(CatalogAdminView, generics.ListCreateAPIView):
    queryset = Service.objects.prefetch_related(Prefetch("options", queryset=ServiceAddOn.objects.select_related("add_on")))
    serializer_class = ServiceSerializer


class ServiceDetail(CatalogAdminView, generics.UpdateAPIView):
    http_method_names = ["patch", "options"]
    queryset = Service.objects.all()
    serializer_class = ServiceSerializer


class AddOnList(CatalogAdminView, generics.ListCreateAPIView):
    queryset = AddOn.objects.all()
    serializer_class = AddOnSerializer


class AddOnDetail(CatalogAdminView, generics.UpdateAPIView):
    http_method_names = ["patch", "options"]
    queryset = AddOn.objects.all()
    serializer_class = AddOnSerializer


class PublicCatalog(generics.ListAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = CatalogServiceSerializer
    queryset = Service.objects.filter(is_active=True).prefetch_related(Prefetch(
        "options", queryset=ServiceAddOn.objects.filter(is_active=True, add_on__is_active=True).select_related("add_on"),
    ))

    def get_queryset(self):
        queryset = super().get_queryset()
        search = self.request.query_params.get("search", "").strip()
        if len(search) > 120:
            raise exceptions.ValidationError("Search is too long.")
        if search:
            queryset = queryset.filter(Q(name__icontains=search) | Q(summary__icontains=search))
        category = self.request.query_params.get("category")
        if not category:
            return queryset
        if category not in Service.Category.values:
            raise exceptions.ValidationError("Unknown service category.")
        if connection.vendor == "postgresql":
            return queryset.filter(categories__contains=[category])
        return [service for service in queryset if category in service.categories]


class PublicServiceDetail(generics.RetrieveAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = CatalogServiceSerializer
    queryset = PublicCatalog.queryset
    lookup_field = "slug"
