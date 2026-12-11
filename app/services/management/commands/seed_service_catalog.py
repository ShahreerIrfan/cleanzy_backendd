from pathlib import Path

from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from app.services.models import MAX_GALLERY_IMAGES, AddOn, Service, ServiceAddOn, ServiceCategory, ServiceImage


ASSETS = Path(__file__).resolve().parents[2] / "seed_assets"
DEMO_CATEGORIES = {
    "deep-cleaning": ("Deep Cleaning", "Detailed cleaning for homes that need extra attention."),
    "office-cleaning": ("Office Cleaning", "Cleaning for offices, meeting rooms and staff areas."),
}
DEMO_ADD_ONS = {
    "inside-fridge": ("Inside Fridge", "Wipe shelves, drawers and interior surfaces.", "25.00", 20),
    "inside-oven": ("Inside Oven", "Clean the oven cavity and accessible racks.", "40.00", 35),
    "interior-windows": ("Interior Windows", "Clean accessible interior glass and window sills.", "30.00", 25),
    "extra-washroom": ("Extra Washroom", "Clean an additional washroom and its fixtures.", "25.00", 20),
}
DEMO_OPTIONS = {
    "standard-clean": ("residential", ("inside-fridge", "inside-oven", "interior-windows")),
    "deep-clean": ("deep-cleaning", ("inside-fridge", "inside-oven", "interior-windows")),
    "move-in-out-clean": ("move-in-out", ("inside-fridge", "inside-oven", "interior-windows")),
    "office-clean": ("office-cleaning", ("interior-windows", "extra-washroom")),
}


class Command(BaseCommand):
    help = "Add starter drafts, or seed the active sample catalog and its photos with --demo."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true", help="Seed active sample services, extras and photos.")

    @transaction.atomic
    def handle(self, *args, **options):
        packages = [
            ("standard-clean", "Standard Clean", "80.00", (90, 150), ["residential", "condo"],
             "Routine upkeep for kitchens, bathrooms and shared living areas.",
             [("Living Areas", ["Dust accessible surfaces", "Vacuum and mop floors"]),
              ("Kitchen", ["Wipe counters and sink", "Wipe appliance exteriors"]),
              ("Bathrooms", ["Clean toilet, sink and mirror", "Clean shower and mop floor"])],
             ["Interior oven and fridge cleaning", "Interior window cleaning"]),
            ("deep-clean", "Deep Clean", "120.00", (150, 240), ["residential", "condo"],
             "Detailed cleaning for rooms that need extra attention.",
             [("Living Areas", ["Dust baseboards and trim", "Vacuum and mop floors"]),
              ("Kitchen", ["Scrub backsplash and sinks", "Wipe cabinet fronts"]),
              ("Bathrooms", ["Scrub shower surfaces", "Clean fixtures and mirrors"])],
             ["Mould remediation", "Moving heavy furniture"]),
            ("move-in-out-clean", "Move In/Out Clean", "150.00", (180, 300), ["move-in-out", "residential", "condo"],
             "Cleaning for an empty or nearly empty home between occupants.",
             [("Living Areas", ["Wipe accessible baseboards", "Vacuum and mop floors"]),
              ("Kitchen", ["Wipe accessible empty cabinets", "Clean counters and sink"]),
              ("Bathrooms", ["Clean fixtures and shower", "Wipe mirrors and floors"])],
             ["Furniture moving", "Disposal of large items"]),
            ("office-clean", "Office Clean", "100.00", (90, 180), ["commercial"],
             "Cleaning for office workspaces, shared areas and washrooms.",
             [("Work Areas", ["Dust accessible desks and surfaces", "Vacuum and mop floors"]),
              ("Shared Areas", ["Wipe kitchen counters", "Empty waste bins"]),
              ("Washrooms", ["Clean fixtures and mirrors", "Mop floors"])],
             ["Handling confidential papers", "Specialised equipment cleaning"]),
        ]

        demo = options["demo"]
        if demo:
            for slug, *_ in packages:
                for slot in range(MAX_GALLERY_IMAGES + 1):
                    if not asset_path(slug, slot).is_file():
                        raise CommandError(f"Missing catalog image: {asset_path(slug, slot)}")
            add_ons = self.seed_demo_taxonomy()

        created_count = 0
        for slug, name, price, (minimum, maximum), categories, summary, sections, exclusions in packages:
            if Service.objects.filter(name__iexact=name).exclude(slug=slug).exists():
                continue
            defaults = {
                "name": name, "base_price": price, "duration_minutes": minimum, "duration_max_minutes": maximum,
                "summary": summary, "description": summary, "categories": categories,
                "checklist": [{"title": title, "items": items} for title, items in sections],
                "exclusions": exclusions, "is_active": demo,
            }
            if demo:
                category_slug, option_slugs = DEMO_OPTIONS[slug]
                defaults["category"] = ServiceCategory.objects.get(slug=category_slug)
            service, created = Service.objects.get_or_create(slug=slug, defaults=defaults)
            created_count += int(created)
            if demo:
                self.attach_demo_content(service, defaults["category"], [add_ons[key] for key in option_slugs])
        self.stdout.write(f"Created {created_count} {'sample services' if demo else 'inactive catalog drafts'}.")

    def seed_demo_taxonomy(self):
        categories = {
            "residential": ("Residential", "Routine and detailed cleaning for homes."),
            "move-in-out": ("Move In / Move Out", "Cleaning between occupants."),
            **DEMO_CATEGORIES,
        }
        for slug, (name, description) in categories.items():
            ServiceCategory.objects.get_or_create(slug=slug, defaults={"name": name, "description": description})
        return {
            slug: AddOn.objects.get_or_create(slug=slug, defaults={
                "name": name, "description": description, "default_price": price,
                "default_duration_minutes": duration,
            })[0]
            for slug, (name, description, price, duration) in DEMO_ADD_ONS.items()
        }

    def attach_demo_content(self, service, category, add_ons):
        changes = []
        if not service.category_id:
            service.category = category
            changes.append("category")
        if not service.image and not service.image_url:
            service.image = store_photo(service.image.storage, service.slug, 0)
            changes.append("image")
        if changes:
            service.save(update_fields=changes)
        for add_on in add_ons:
            ServiceAddOn.objects.get_or_create(service=service, add_on=add_on)
        gallery = set(service.gallery_images.values_list("slot", flat=True))
        for slot in range(1, MAX_GALLERY_IMAGES + 1):
            if slot not in gallery:
                image = ServiceImage(service=service, slot=slot)
                image.image = store_photo(image.image.storage, service.slug, slot)
                image.save()


def asset_path(slug, slot):
    name = "primary" if slot == 0 else f"gallery-{slot}"
    return ASSETS / slug / f"{name}.webp"


def store_photo(storage, slug, slot):
    source = asset_path(slug, slot)
    name = f"services/demo/{slug}/{source.name}"
    if storage.exists(name):
        return name
    with source.open("rb") as image:
        return storage.save(name, File(image))
