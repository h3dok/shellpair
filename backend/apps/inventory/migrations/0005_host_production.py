from django.db import migrations, models


class Migration(migrations.Migration):
    """"Confirm every command" became "Production": the hosts marked before stay marked."""

    dependencies = [
        ("inventory", "0004_host_is_jump_host"),
    ]

    operations = [
        migrations.RenameField(model_name="host", old_name="approve_all", new_name="production"),
        migrations.AlterField(
            model_name="host",
            name="production",
            field=models.BooleanField(
                default=False,
                help_text="The agent is told so, and asks in plain words before it changes anything here.",
            ),
        ),
    ]
