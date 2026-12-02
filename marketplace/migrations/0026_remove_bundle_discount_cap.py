from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("marketplace", "0025_bundle_discount_speed")]
    operations = [migrations.RemoveField(model_name="listing", name="bundle_discount_cap")]
