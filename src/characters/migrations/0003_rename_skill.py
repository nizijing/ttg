# -*- coding: utf-8 -*-
"""技能更名：须弥海「呼啦呼啦」→「击水三千」（幂等）"""

from django.db import migrations


def rename_skill(apps, schema_editor):
    Skill = apps.get_model('characters', 'Skill')
    Skill.objects.filter(name='呼啦呼啦').update(name='击水三千')


class Migration(migrations.Migration):

    dependencies = [
        ('characters', '0002_seed_data'),
    ]

    operations = [
        migrations.RunPython(rename_skill, migrations.RunPython.noop),
    ]
