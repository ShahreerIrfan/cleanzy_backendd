from uuid import uuid4

import nh3
from django.db import IntegrityError, transaction
from django.utils.text import slugify
from rest_framework import serializers

from app.accounts.serializers import StrictSerializer

from .images import prepare_cover
from .models import MAX_GALLERY_IMAGES, AddOn, Service, ServiceAddOn, ServiceCategory, ServiceImage


class CategorySerializer(StrictSerializer, serializers.ModelSerializer):
    slug = serializers.SlugField(read_only=True)
    image = serializers.ImageField(required=False, allow_null=True, write_only=True)
    image_url = serializers.SerializerMethodField()
    services_count = serializers.SerializerMethodField()

    class Meta:
        model = ServiceCategory
        fields = ("id", "name", "slug", "description", "is_active", "image", "image_url", "services_count")
        read_only_fields = ("slug",)

    def get_services_count(self, category):
        return category.services.count()

    def get_image_url(self, category):
        if not category.image:
            return None
        request = self.context.get("request")
        return request.build_absolute_uri(category.image.url) if request else category.image.url

    def create(self, validated_data):
        base = slugify(validated_data["name"])[:107].rstrip("-") or "category"
        slug = base if not ServiceCategory.objects.filter(slug=base).exists() else f"{base}-{uuid4().hex[:12]}"
        return super().create({**validated_data, "slug": slug})


DESCRIPTION_HTML = nh3.Cleaner(
    tags={"b", "strong", "i", "em", "u", "h2", "h3", "p", "div", "br", "ul", "ol", "li"},
    attributes={},
)


class CoverFields(serializers.Serializer):
    image_url = serializers.SerializerMethodField()
    image_alt = serializers.SerializerMethodField()
    gallery = serializers.SerializerMethodField()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["description"] = DESCRIPTION_HTML.clean(data["description"])
        return data

    def get_gallery(self, service):
        request = self.context.get("request")
        return [{
            "id": item.pk,
            "url": request.build_absolute_uri(item.image.url) if request else item.image.url,
        } for item in service.gallery_images.all()]

    def get_image_url(self, service):
        if not service.image:
            return service.image_url
        request = self.context.get("request")
        return request.build_absolute_uri(service.image.url) if request else service.image.url

    def get_image_alt(self, service):
        return service.name if service.image else service.image_alt or service.name


class AddOnSerializer(StrictSerializer, serializers.ModelSerializer):
    class Meta:
        model = AddOn
        fields = ("id", "name", "slug", "description", "is_active", "default_price", "default_duration_minutes")


class ServiceAddOnSerializer(StrictSerializer, serializers.ModelSerializer):
    name = serializers.CharField(source="add_on.name", read_only=True)
    add_on_active = serializers.BooleanField(source="add_on.is_active", read_only=True)
    effective_price = serializers.DecimalField(max_digits=9, decimal_places=2, read_only=True)
    effective_duration_minutes = serializers.IntegerField(read_only=True)

    class Meta:
        model = ServiceAddOn
        fields = (
            "add_on", "name", "add_on_active", "price_override", "duration_override_minutes",
            "is_active", "effective_price", "effective_duration_minutes",
        )


class ChecklistSectionSerializer(StrictSerializer):
    title = serializers.CharField(max_length=80)
    items = serializers.ListField(child=serializers.CharField(max_length=180), min_length=1, max_length=20)


SERVICE_DETAILS = ("category", "image_url", "image_alt", "gallery", "summary", "categories", "checklist", "duration_max_minutes")


class ServiceSerializer(CoverFields, StrictSerializer, serializers.ModelSerializer):
    image = serializers.FileField(required=False, write_only=True)
    remove_image = serializers.BooleanField(required=False, write_only=True)
    gallery_uploads = serializers.ListField(
        child=serializers.FileField(), max_length=MAX_GALLERY_IMAGES, required=False, write_only=True,
    )
    remove_gallery = serializers.ListField(
        child=serializers.IntegerField(min_value=1), max_length=MAX_GALLERY_IMAGES, required=False, write_only=True,
    )
    category = serializers.PrimaryKeyRelatedField(queryset=ServiceCategory.objects.all(), allow_null=True, required=False)
    categories = serializers.ListField(
        child=serializers.ChoiceField(choices=Service.Category.choices), required=False, max_length=4,
    )
    checklist = ChecklistSectionSerializer(many=True, required=False, max_length=12)
    options = ServiceAddOnSerializer(many=True, required=False, max_length=40)

    class Meta:
        model = Service
        fields = ("id", "name", "slug", "description", "is_active", "base_price", "duration_minutes", "options", "image", "remove_image", "gallery_uploads", "remove_gallery") + SERVICE_DETAILS
        read_only_fields = ("slug",)

    def validate(self, attrs):
        current = self.instance
        minimum = attrs.get("duration_minutes", getattr(current, "duration_minutes", None))
        maximum = attrs.get("duration_max_minutes", getattr(current, "duration_max_minutes", None))
        if attrs.get("image") and attrs.get("remove_image"):
            raise serializers.ValidationError("Upload or remove an image in one operation.")
        if minimum is not None and maximum is not None and maximum < minimum:
            raise serializers.ValidationError({"duration_max_minutes": "Maximum duration cannot be below minimum duration."})
        return attrs

    def validate_categories(self, categories):
        return list(dict.fromkeys(categories))

    def validate_image(self, value):
        return prepare_cover(value)

    def validate_gallery_uploads(self, uploads):
        return [prepare_cover(upload) for upload in uploads]

    def validate_options(self, options):
        if len({option["add_on"].pk for option in options}) != len(options):
            raise serializers.ValidationError("Attach each add-on only once.")
        return options

    @transaction.atomic
    def create(self, validated_data):
        validated_data.pop("remove_image", None)
        uploads = validated_data.pop("gallery_uploads", [])
        if validated_data.pop("remove_gallery", []):
            raise serializers.ValidationError("A new service has no images to remove.")
        options = validated_data.pop("options", [])
        base = slugify(validated_data["name"])[:120].rstrip("-") or "service"
        slug = base
        while True:
            try:
                with transaction.atomic():
                    service = super().create({**validated_data, "slug": slug})
                break
            except IntegrityError:
                if not Service.objects.filter(slug=slug).exists():
                    raise
                slug = f"{base[:107].rstrip('-')}-{uuid4().hex[:12]}"
        self._save_options(service, options)
        self._save_gallery(service, uploads, set())
        return service

    @transaction.atomic
    def update(self, instance, validated_data):
        options = validated_data.pop("options", None)
        instance = Service.objects.select_for_update().get(pk=instance.pk)
        uploads = validated_data.pop("gallery_uploads", [])
        removals = set(validated_data.pop("remove_gallery", []))
        if uploads or removals:
            gallery = {item.pk: item for item in instance.gallery_images.all()}
            if not removals.issubset(gallery):
                raise serializers.ValidationError("The gallery changed. Reload and try again.")
            if len(gallery) - len(removals) + len(uploads) > MAX_GALLERY_IMAGES:
                raise serializers.ValidationError("A gallery can contain at most six images.")
        previous = instance.image
        if validated_data.pop("remove_image", False):
            validated_data.update(image="", image_url="", image_alt="")
        elif "image" in validated_data:
            validated_data.update(image_url="", image_alt="")
        # Apply only submitted fields to the locked record.
        service = super().update(instance, validated_data)
        if options is not None:
            service.options.all().delete()
            self._save_options(service, options)
        self._save_gallery(service, uploads, removals)
        if previous and previous.name != service.image.name:
            transaction.on_commit(lambda: previous.storage.delete(previous.name), robust=True)
        return service

    @staticmethod
    def _save_gallery(service, uploads, removals):
        if not uploads and not removals:
            return
        existing = {item.pk: item for item in service.gallery_images.all()}
        slots = {item.slot for pk, item in existing.items() if pk not in removals}
        service.gallery_images.filter(pk__in=removals).delete()
        for pk in removals:
            file = existing[pk].image
            transaction.on_commit(lambda image=file: image.storage.delete(image.name), robust=True)
        free_slots = (slot for slot in range(1, MAX_GALLERY_IMAGES + 1) if slot not in slots)
        for slot, image in zip(free_slots, uploads):
            ServiceImage.objects.create(service=service, image=image, slot=slot)

    @staticmethod
    def _save_options(service, options):
        ServiceAddOn.objects.bulk_create([ServiceAddOn(service=service, **option) for option in options])


class CatalogOptionSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(source="add_on_id")
    name = serializers.CharField(source="add_on.name")
    description = serializers.CharField(source="add_on.description")
    price = serializers.DecimalField(source="effective_price", max_digits=9, decimal_places=2)
    duration_minutes = serializers.IntegerField(source="effective_duration_minutes")

    class Meta:
        model = ServiceAddOn
        fields = ("id", "name", "description", "price", "duration_minutes")


class CatalogServiceSerializer(CoverFields, serializers.ModelSerializer):
    category = CategorySerializer(read_only=True)
    options = CatalogOptionSerializer(many=True)

    class Meta:
        model = Service
        fields = ("id", "name", "slug", "description", "base_price", "duration_minutes", "options") + SERVICE_DETAILS
