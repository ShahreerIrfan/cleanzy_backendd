from django.core.management.base import BaseCommand
from django.db import transaction

from app.services.models import AddOn, ServiceCategory


class Command(BaseCommand):
    help = "Add starter service categories and optional extras without overwriting existing entries."

    @transaction.atomic
    def handle(self, *args, **options):
        categories = [
            ("Deep Cleaning", "deep-cleaning"),
            ("Office Cleaning", "office-cleaning"),
            ("Packing & Moving Support", "packing-moving-support"),
        ]
        add_ons = [
            ("Inside Fridge", "inside-fridge", "25.00", "Draft starting price from the client rate card."),
            ("Inside Oven", "inside-oven", "40.00", "Draft starting price from the client rate card."),
            ("Interior Windows", "interior-windows", "0.00", "Set approved pricing and duration before activating."),
            ("Packing Materials", "packing-materials", "0.00", "Confirm the materials charge before activating."),
        ]
        counts = {"categories": 0, "add-ons": 0}
        for name, slug in categories:
            if not ServiceCategory.objects.filter(name__iexact=name).exists():
                _, created = ServiceCategory.objects.get_or_create(slug=slug, defaults={"name": name})
                counts["categories"] += int(created)
        for name, slug, price, description in add_ons:
            if not AddOn.objects.filter(name__iexact=name).exists():
                _, created = AddOn.objects.get_or_create(slug=slug, defaults={
                    "name": name, "default_price": price, "description": description, "is_active": False,
                })
                counts["add-ons"] += int(created)
        self.stdout.write(f"Created {counts['categories']} categories and {counts['add-ons']} draft add-ons.")
