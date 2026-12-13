from hashlib import sha256

from django.core.files.base import File
from django.core.management.base import BaseCommand
from django.db import transaction

from app.services.management.commands.seed_service_catalog import asset_path
from app.services.models import MAX_GALLERY_IMAGES, Service, ServiceCategory, ServiceImage


CATEGORIES = [
    ("Residential", "residential", "Routine and deep cleaning for houses and townhomes."),
    ("Condo", "condo", "Tailored cleaning packages for condos and apartments."),
    ("Move In/Out", "move-in-out", "Thorough turnover cleaning for moving days."),
    ("Commercial", "commercial", "Reliable cleaning for offices and commercial spaces."),
]

SERVICES = [
    ("Regular Home Cleaning", "regular-home-cleaning", "residential", "129.00", 120, 180,
     "Keep your home fresh and tidy with reliable routine cleaning.",
     "Dusting, vacuuming, mopping, kitchen surfaces, and bathroom sanitizing."),
    ("Deep Cleaning", "deep-cleaning", "residential", "229.00", 180, 270,
     "Give kitchens, bathrooms, and overlooked spots extra attention.",
     "Detailed baseboard, grout, vent, and appliance exterior cleaning."),
    ("Move-In & Move-Out Cleaning", "move-in-out-cleaning", "move-in-out", "279.00", 210, 300,
     "Get your space spotless and ready for the next chapter.",
     "Empty-home top-to-bottom clean including inside cabinets and closets."),
    ("Office & Commercial Cleaning", "office-commercial-cleaning", "commercial", "199.00", 150, 240,
     "Maintain a spotless, welcoming workspace for your team.",
     "Desks, conference rooms, breakrooms, and restroom sanitization."),
    ("Condo Express Cleaning", "condo-express-cleaning", "condo", "109.00", 90, 135,
     "Fast, thorough upkeep designed for modern condos and studios.",
     "Living area, kitchen, bathroom, and floor care for compact layouts."),
    ("Post-Renovation Cleaning", "post-renovation-cleaning", "residential", "349.00", 240, 360,
     "Remove fine construction dust and debris safely after remodeling.",
     "HEPA vacuuming, surface wipe-downs, window tracks, and fixture polishing."),
    ("Kitchen & Appliance Deep Clean", "kitchen-appliance-deep-clean", "residential", "159.00", 120, 180,
     "Restore shine to ovens, fridges, range hoods, and countertops.",
     "Degreasing, interior oven/fridge cleaning, and cabinet front detailing."),
    ("Bathroom Sanitization", "bathroom-sanitization", "residential", "119.00", 90, 120,
     "Hospital-grade disinfection for tiles, glass, tubs, and fixtures.",
     "Soap scum removal, grout scrubbing, mirror polishing, and disinfecting."),
    ("Airbnb & Short-Term Rental Turnover", "airbnb-rental-turnover", "condo", "139.00", 90, 150,
     "Hotel-ready resets between guest stays with linen staging.",
     "Bed making, bathroom reset, kitchen check, and trash removal."),
    ("Spring Seasonal Refresh", "spring-seasonal-refresh", "residential", "259.00", 210, 300,
     "Annual top-to-bottom refresh for windows, blinds, and living spaces.",
     "Interior window sills, blinds, ceiling fans, and deep floor care."),
    ("Eco-Friendly Green Cleaning", "eco-friendly-green-cleaning", "residential", "149.00", 120, 180,
     "100% plant-based, non-toxic cleaning safe for kids and pets.",
     "Full home clean using biodegradable, fragrance-free solutions."),
    ("Retail & Studio Cleaning", "retail-studio-cleaning", "commercial", "189.00", 120, 180,
     "Keep storefronts, salons, and studios spotless for every client.",
     "Glass entryways, display surfaces, floors, and customer restrooms."),
]


PHOTO_SETS = {
    "regular-home-cleaning": "standard-clean",
    "deep-cleaning": "deep-clean",
    "move-in-out-cleaning": "move-in-out-clean",
    "office-commercial-cleaning": "office-clean",
    "condo-express-cleaning": "standard-clean",
    "post-renovation-cleaning": "move-in-out-clean",
    "kitchen-appliance-deep-clean": "deep-clean",
    "bathroom-sanitization": "deep-clean",
    "airbnb-rental-turnover": "move-in-out-clean",
    "spring-seasonal-refresh": "standard-clean",
    "eco-friendly-green-cleaning": "standard-clean",
    "retail-studio-cleaning": "office-clean",
}

# The original seed command generated these four placeholder files.
PLACEHOLDER_HASHES = {
    "12fbd720ae846d0ca5e85ced96591dade53759f521026e602dd0b63e971c8bd3",
    "58aa4980270ab45ca734187d131d9fa7c62548666a42fc2ff9165a6132630f01",
    "a917bcffbb48ffdd280e44f9c6e069eb3965b73b03500d8732c409c8d5dd79b8",
    "b07b2ca43d7cf4e6c25a39919a2cdbabf5d010c9097738c9f9daf5ab704ff5dc",
}


def update_seed_photo(field, photo_set, slot):
    if field:
        if field.size > 8192:
            return False
        with field.storage.open(field.name, "rb") as current:
            if sha256(current.read()).hexdigest() not in PLACEHOLDER_HASHES:
                return False

    source = asset_path(photo_set, slot)
    with source.open("rb") as photo:
        field.save(source.name, File(photo), save=True)
    return True


class Command(BaseCommand):
    help = "Seed 12 Cleenzy services, each with 1 primary image and 6 gallery images."

    @transaction.atomic
    def handle(self, *args, **options):
        cat_map = {}
        for name, slug, desc in CATEGORIES:
            cat, _ = ServiceCategory.objects.get_or_create(
                slug=slug,
                defaults={"name": name, "description": desc, "is_active": True},
            )
            cat_map[slug] = cat

        created_count = 0
        updated_photos = 0
        for name, slug, cat_slug, price, d_min, d_max, summary, desc in SERVICES:
            service, created = Service.objects.get_or_create(
                slug=slug,
                defaults={
                    "name": name,
                    "category": cat_map[cat_slug],
                    "summary": summary,
                    "description": desc,
                    "base_price": price,
                    "duration_minutes": d_min,
                    "duration_max_minutes": d_max,
                    "is_active": True,
                    "checklist": [
                        {"title": "Included", "items": ["Vetted cleaning professionals", "All eco-friendly supplies included", "Final quality walkthrough"]},
                    ],
                },
            )
            if created:
                created_count += 1

            photo_set = PHOTO_SETS[slug]
            updated_photos += update_seed_photo(service.image, photo_set, 0)

            gallery = {image.slot: image for image in service.gallery_images.all()}
            for slot in range(1, MAX_GALLERY_IMAGES + 1):
                image = gallery.get(slot) or ServiceImage(service=service, slot=slot)
                updated_photos += update_seed_photo(image.image, photo_set, slot)

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {Service.objects.count()} total services ({created_count} newly created), "
                f"and set {updated_photos} service photos."
            )
        )
