from django.db import migrations, models


def assign_references(apps, schema_editor):
    Booking = apps.get_model("bookings", "Booking")
    rows = Booking.objects.using(schema_editor.connection.alias)
    used = set()
    for booking_id in rows.order_by("created_at", "id").values_list("id", flat=True).iterator():
        short = f"bk-{booking_id.hex[:8]}"
        reference = short if short not in used else f"bk-{booking_id.hex}"
        used.add(reference)
        rows.filter(pk=booking_id).update(reference=reference)


class Migration(migrations.Migration):
    dependencies = [("bookings", "0002_bookingassignment_bookingevent_provideravailability_and_more")]
    operations = [
        migrations.AddField(
            model_name="booking", name="reference",
            field=models.CharField(editable=False, max_length=35, null=True),
        ),
        migrations.RunPython(assign_references, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="booking", name="reference",
            field=models.SlugField(editable=False, max_length=35, unique=True),
        ),
        migrations.AlterField(
            model_name="bookingevent", name="reason",
            field=models.CharField(blank=True, max_length=1000),
        ),
    ]
