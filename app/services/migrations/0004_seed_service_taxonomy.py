from django.db import migrations


def seed_taxonomy(apps, schema_editor):
    category_model = apps.get_model("services", "ServiceCategory")
    service_model = apps.get_model("services", "Service")
    alias = schema_editor.connection.alias
    labels = {
        "residential": "Residential", "condo": "Condo", "move-in-out": "Move In / Move Out",
        "commercial": "Commercial", "moving": "Moving",
    }
    categories = {
        slug: category_model.objects.using(alias).get_or_create(slug=slug, defaults={"name": label})[0].pk
        for slug, label in labels.items()
    }
    for service in service_model.objects.using(alias).filter(category__isnull=True).iterator():
        legacy = service.categories or []
        category = "moving" if service.slug == "moving-with-truck" else next(
            (slug for slug in legacy if slug in categories), None,
        )
        if category:
            service_model.objects.using(alias).filter(pk=service.pk).update(category_id=categories[category])


class Migration(migrations.Migration):
    dependencies = [("services", "0003_servicecategory_service_image_service_category")]
    operations = [migrations.RunPython(seed_taxonomy, migrations.RunPython.noop)]
