from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("netbox_compare", "0009_command_templates")]

    operations = [
        migrations.CreateModel(
            name="ModulePriority",
            fields=[
                (
                    "id",
                    models.BigAutoField(auto_created=True, primary_key=True, serialize=False),
                ),
                ("kind", models.CharField(max_length=20, unique=True)),
                ("names", models.JSONField(default=list)),
            ],
            options={
                "verbose_name": "module priority",
                "verbose_name_plural": "module priorities",
            },
        ),
    ]
