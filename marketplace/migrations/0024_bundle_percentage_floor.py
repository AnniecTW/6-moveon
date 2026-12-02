from decimal import Decimal

from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import migrations, models


def snapshot_existing_prices(apps, schema_editor):
    Listing = apps.get_model("marketplace", "Listing")
    # Historical first-listing prices cannot be reconstructed reliably. Freeze
    # the current ask for existing stock; do not infer consent from legacy flags.
    Listing.objects.using(schema_editor.connection.alias).update(
        original_listing_price=models.F("listing_price")
    )


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0023_ai_search_log")]

    operations = [
        migrations.AddField(
            model_name="listing", name="original_listing_price",
            field=models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True, editable=False),
        ),
        migrations.AddField(
            model_name="listing", name="urgent_floor_percentage",
            field=models.DecimalField(
                max_digits=5, decimal_places=2, null=True, blank=True,
                validators=[MinValueValidator(Decimal("0.01")), MaxValueValidator(100)],
            ),
        ),
        migrations.RunPython(snapshot_existing_prices, migrations.RunPython.noop),
    ]
