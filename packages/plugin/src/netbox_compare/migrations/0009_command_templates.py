from django.db import migrations


class Migration(migrations.Migration):
    """Renames "open commands" to "command templates"; the data is kept."""

    dependencies = [("netbox_compare", "0008_open_commands")]

    operations = [
        migrations.RenameModel(old_name="OpenCommand", new_name="CommandTemplate"),
        migrations.AlterModelOptions(
            name="commandtemplate",
            options={
                "ordering": ("name",),
                "verbose_name": "command template",
                "verbose_name_plural": "command templates",
            },
        ),
        migrations.RenameField(
            model_name="commandtemplate", old_name="template", new_name="command"
        ),
        migrations.RenameField(model_name="commandrun", old_name="command", new_name="template"),
        migrations.RenameField(
            model_name="commandrun", old_name="command_name", new_name="template_name"
        ),
    ]
