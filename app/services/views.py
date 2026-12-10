from django.db import IntegrityError, connection
from django.db.models import Prefetch, Q
from rest_framework import exceptions, generics
from rest_framework.permissions import SAFE_METHODS, AllowAny, IsAuthenticated

from app.accounts.models import User
from app.accounts.permissions import IsPortalAdmin
from app.accounts.security import BoundedJSONParser, MAX_JSON_BYTES, PayloadTooLarge, validate_browser_origin

from .images import MAX_IMAGE_BYTES
from .parsers import ServiceMultipartParser

from .models import AddOn, Service, ServiceAddOn, ServiceCategory
from .serializers import AddOnSerializer, CatalogServiceSerializer, CategorySerializer, ServiceSerializer


class ManageCatalog(IsPortalAdmin):
    def has_permission(self, request, view):
        return super().has_permission(request, view) and (
            request.method in SAFE_METHODS or request.user.role == User.Role.SUPER_ADMIN
        )


class CatalogAdminView:
    permission_classes = [IsAuthenticated, ManageCatalog]
    allowed_media = {"application/json": MAX_JSON_BYTES}

    def initial(self, request, *args, **kwargs):
        if request.method not in SAFE_METHODS and request.method in self.allowed_methods:
            validate_browser_origin(request, required=True)
            media_type = request.content_type.partition(";")[0].strip().lower()
            limit = self.allowed_media.get(media_type)
            if limit is None:
                raise exceptions.UnsupportedMediaType(request.content_type)
            length = request.META.get("CONTENT_LENGTH", "")
            if length and (not length.isascii() or not length.isdecimal()):
                raise exceptions.ParseError()
            if length and (len(length) > 10 or int(length) > limit):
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


class ServiceUploadView(CatalogAdminView):
    parser_classes = [BoundedJSONParser, ServiceMultipartParser]
    allowed_media = {**CatalogAdminView.allowed_media, "multipart/form-data": MAX_IMAGE_BYTES + 65_536}


class ServiceList(ServiceUploadView, generics.ListCreateAPIView):
    queryset = Service.objects.prefetch_related("gallery_images", Prefetch("options", queryset=ServiceAddOn.objects.select_related("add_on")))
    serializer_class = ServiceSerializer


class ServiceDetail(ServiceUploadView, generics.UpdateAPIView):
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


class CategoryList(CatalogAdminView, generics.ListCreateAPIView):
    queryset = ServiceCategory.objects.all()
    serializer_class = CategorySerializer


class CategoryDetail(CatalogAdminView, generics.UpdateAPIView):
    http_method_names = ["patch", "options"]
    queryset = ServiceCategory.objects.all()
    serializer_class = CategorySerializer


class PublicCategories(generics.ListAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    queryset = ServiceCategory.objects.filter(is_active=True)
    serializer_class = CategorySerializer


class PublicCatalog(generics.ListAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = CatalogServiceSerializer
    queryset = Service.objects.filter(Q(category__isnull=True) | Q(category__is_active=True), is_active=True).select_related("category").prefetch_related("gallery_images", Prefetch(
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
        if not ServiceCategory.objects.filter(slug=category, is_active=True).exists():
            raise exceptions.ValidationError("Unknown service category.")
        matches = queryset.filter(category__slug=category)
        # Legacy unclassified records may still have category tags.
        legacy = queryset.filter(category__isnull=True)
        if connection.vendor == "postgresql":
            return queryset.filter(Q(category__slug=category) | Q(category__isnull=True, categories__contains=[category]))
        return sorted([*matches, *(service for service in legacy if category in service.categories)], key=lambda service: (service.name, service.pk))


class PublicServiceDetail(generics.RetrieveAPIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    serializer_class = CatalogServiceSerializer
    queryset = PublicCatalog.queryset
    lookup_field = "slug"
