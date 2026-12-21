from uuid import uuid4

from django.core.validators import MinValueValidator
from django.db import models


class CatalogItem(models.Model):
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=120, unique=True)
    description = models.TextField(blank=True, max_length=2000)
    is_active = models.BooleanField(default=True)

    class Meta:
        abstract = True
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name


class AddOn(CatalogItem):
    default_price = models.DecimalField(max_digits=9, decimal_places=2, validators=[MinValueValidator(0)])
    default_duration_minutes = models.PositiveIntegerField(default=0)


def category_image_path(_instance, _filename):
    return f"categories/{uuid4().hex}.webp"


class ServiceCategory(CatalogItem):
    image = models.ImageField(upload_to=category_image_path, blank=True)

    class Meta(CatalogItem.Meta):
        verbose_name_plural = "service categories"


def service_image_path(_instance, _filename):
    return f"services/{uuid4().hex}.webp"


class Service(CatalogItem):
    category = models.ForeignKey(
        ServiceCategory, on_delete=models.PROTECT, null=True, blank=True, related_name="services",
    )
    image = models.ImageField(upload_to=service_image_path, blank=True)
    class Category(models.TextChoices):
        RESIDENTIAL = "residential", "Residential"
        CONDO = "condo", "Condo"
        MOVE_IN_OUT = "move-in-out", "Move In/Out"
        COMMERCIAL = "commercial", "Commercial"

    image_url = models.URLField(max_length=500, blank=True)
    image_alt = models.CharField(max_length=160, blank=True)
    summary = models.CharField(max_length=240, blank=True)
    categories = models.JSONField(default=list, blank=True)
    checklist = models.JSONField(default=list, blank=True)
    duration_max_minutes = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(1)],
    )
    base_price = models.DecimalField(max_digits=9, decimal_places=2, validators=[MinValueValidator(0)])
    duration_minutes = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    add_ons = models.ManyToManyField(AddOn, through="ServiceAddOn", related_name="services")


MAX_GALLERY_IMAGES = 6


class ServiceImage(models.Model):
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="gallery_images")
    image = models.ImageField(upload_to=service_image_path)
    slot = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(slot__gte=1, slot__lte=MAX_GALLERY_IMAGES), name="service_gallery_slot_range",
            ),
            models.UniqueConstraint(fields=["service", "slot"], name="service_gallery_unique_slot"),
        ]


class ServiceAddOn(models.Model):
    service = models.ForeignKey(Service, on_delete=models.CASCADE, related_name="options")
    add_on = models.ForeignKey(AddOn, on_delete=models.PROTECT, related_name="service_options")
    price_override = models.DecimalField(
        max_digits=9, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)],
    )
    duration_override_minutes = models.PositiveIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["add_on__name", "add_on_id"]
        constraints = [
            models.UniqueConstraint(fields=["service", "add_on"], name="services_unique_service_add_on"),
        ]

    @property
    def effective_price(self):
        return self.add_on.default_price if self.price_override is None else self.price_override

    @property
    def effective_duration_minutes(self):
        return self.add_on.default_duration_minutes if self.duration_override_minutes is None else self.duration_override_minutes
