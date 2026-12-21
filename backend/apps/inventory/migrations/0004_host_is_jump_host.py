from django.db import migrations, models


def mark_used(apps, schema_editor):
    """The hosts others are already reached through are jump hosts."""
    Host = apps.get_model("inventory", "Host")
    used = Host.objects.filter(jump_host__isnull=False).values_list("jump_host_id", flat=True)
    Host.objects.filter(pk__in=list(used)).update(is_jump_host=True)


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0003_preferences"),
    ]

    operations = [
        migrations.AddField(
            model_name="host",
            name="is_jump_host",
            field=models.BooleanField(
                default=False,
                help_text="Offered in other hosts' forms as the host to connect through.",
            ),
        ),
        migrations.RunPython(mark_used, migrations.RunPython.noop),
    ]
