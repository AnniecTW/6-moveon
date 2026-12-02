from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0024_bundle_percentage_floor")]

    operations = [
        migrations.AddField(
            model_name="listing", name="bundle_discount_speed",
            field=models.CharField(
                max_length=12, default="MODERATE",
                choices=[("CONSERVATIVE", "Conservative"), ("MODERATE", "Moderate"),
                         ("AGGRESSIVE", "Aggressive")],
            ),
        ),
    ]
