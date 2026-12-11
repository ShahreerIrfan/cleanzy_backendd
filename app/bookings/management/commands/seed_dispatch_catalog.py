from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from app.bookings.models import Variant
from app.services.models import Service


class Command(BaseCommand):
    help = "Add GTA package drafts, or add bookable variants for seeded demo services with --demo."

    def add_arguments(self, parser):
        parser.add_argument("--demo", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        if options["demo"]:
            services = Service.objects.filter(
                slug__in=["standard-clean", "deep-clean", "move-in-out-clean", "office-clean"], is_active=True,
            )
            count = 0
            for service in services:
                _, created = Variant.objects.get_or_create(service=service, name="Standard appointment", defaults={
                    "kind": Variant.Kind.CLEANING, "price": service.base_price,
                    "duration_minutes": service.duration_minutes,
                    "payout": (service.base_price * Decimal("0.75")).quantize(Decimal("0.01")),
                    "is_active": True,
                })
                count += int(created)
            self.stdout.write(f"Created {count} bookable demo package variants.")
            return
        groups = [
            ("standard-clean", "Residential & Regular Cleaning", 120, Variant.Kind.CLEANING, [
                ("Basic maintenance (small space)", 99, 1), ("1 Bedroom + 1 Bath Condo", 149, 1),
                ("2 Bedroom Condo + 1 Bath", 179, 1), ("2 Bedroom / 2 Washrooms", 219, 1),
                ("3 Bedroom / 2–3 Washrooms", 259, 1), ("4 Bedroom / 3–4 Washrooms", 289, 1),
                ("5–6 Bedroom / 4–5 Washrooms", 329, 1),
            ]),
            ("deep-clean", "Deep Cleaning / Move-In / Move-Out", 180, Variant.Kind.CLEANING, [
                ("1 Bedroom + Den / Living / 1 Washroom", 299, 1), ("2 Bedroom / Living / 2 Washrooms", 349, 1),
                ("3 Bedroom / Living / 3 Washrooms", 399, 1), ("4 Bedroom / Living / 4 Washrooms", 449, 1),
                ("5–6 Bedroom / Living / 5–6 Washrooms", 499, 1),
            ]),
            ("moving-with-truck", "Moving Services with Truck", 240, Variant.Kind.MOVING, [
                ("Studio", 549, 2), ("1 Bedroom", 699, 3), ("2 Bedroom", 799, 3), ("3 Bedroom", 899, 3),
                ("4 Bedroom", 1099, 4), ("5 Bedroom", 1199, 4), ("6 Bedroom", 1299, 4),
            ]),
        ]
        count = 0
        for slug, title, duration, kind, packages in groups:
            service, _ = Service.objects.get_or_create(slug=slug, defaults={
                "name": title, "base_price": packages[0][1], "duration_minutes": duration, "is_active": False,
            })
            for name, price, crew in packages:
                _, created = Variant.objects.get_or_create(service=service, name=name, defaults={
                    "kind": kind, "price": price, "crew_size": crew, "duration_minutes": service.duration_minutes,
                    "is_active": False,
                })
                count += int(created)
        self.stdout.write(f"Created {count} inactive dispatch package drafts.")
