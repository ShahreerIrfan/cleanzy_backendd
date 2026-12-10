from django.core.management.base import BaseCommand
from django.db import transaction

from app.services.models import Service


class Command(BaseCommand):
    help = "Add inactive starter drafts for the four Cleenzy SRS cleaning packages."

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

        created_count = 0
        for slug, name, price, (minimum, maximum), categories, summary, sections, exclusions in packages:
            if Service.objects.filter(name__iexact=name).exists():
                continue
            _, created = Service.objects.get_or_create(slug=slug, defaults={
                "name": name, "base_price": price, "duration_minutes": minimum, "duration_max_minutes": maximum,
                "summary": summary, "description": summary, "categories": categories,
                "checklist": [{"title": title, "items": items} for title, items in sections],
                "exclusions": exclusions, "is_active": False,
            })
            created_count += int(created)
        self.stdout.write(f"Created {created_count} inactive catalog drafts.")
