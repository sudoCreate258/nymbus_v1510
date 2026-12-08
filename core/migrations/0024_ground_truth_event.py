# SPDX-License-Identifier: AGPL-3.0-or-later
# Bug 12: sit/stand ground-truth taps, a new table only. Minutes and MINUTE_VERSION are untouched.

import core.models
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0023_insole'),
    ]

    operations = [
        migrations.CreateModel(
            name='GroundTruthEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('cid', models.CharField(editable=False, max_length=128, unique=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('created_seq', models.BigIntegerField(db_default=core.models.NextCreation(), db_index=True, editable=False, help_text='Creation order across all records (not content).')),
                ('source', models.CharField(default='dtom', max_length=16)),
                ('label', models.CharField(choices=[('sit', 'Sit'), ('stand', 'Stand'), ('off', 'off (stopped labelling)')], max_length=8)),
                ('at', models.DateTimeField(help_text='Tap time (browser clock).')),
                ('contributor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='core.contributor')),
            ],
            options={
                'ordering': ['-at'],
            },
        ),
        # Append-only like the other dtom tables (core/0020): DELETE only inside an owner erasure.
        migrations.RunSQL("CREATE TRIGGER core_groundtruthevent_append_only BEFORE UPDATE OR DELETE ON "
                          "core_groundtruthevent FOR EACH ROW EXECUTE FUNCTION core_refuse_change_unless_erasure();",
                          "DROP TRIGGER IF EXISTS core_groundtruthevent_append_only ON core_groundtruthevent;"),
    ]
