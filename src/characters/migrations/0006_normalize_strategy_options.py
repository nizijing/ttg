# -*- coding: utf-8 -*-
"""数据清理：005 修订版删除了部分目标选择规则与条件，将存量策略规约到合法集合"""

from django.db import migrations

VALID_PICKERS = {
    'speed_max', 'speed_min', 'atk_max', 'matk_max', 'pdef_min', 'mdef_min',
    'hp_min', 'hp_max', 'cur_speed_max', 'cur_speed_min', 'cur_atk_max',
    'cur_matk_max', 'cur_pdef_min', 'cur_mdef_min',
}

VALID_CONDITION_TYPES = {
    'round', 'speed_max_alive', 'speed_max_down', 'atk_max_alive', 'matk_max_down',
    'has_class', 'no_class', 'ally_down', 'ally_no_down', 'fallback',
}

DEFAULT_PICKER = 'cur_speed_max'


def normalize(apps, schema_editor):
    ActionStrategy = apps.get_model('characters', 'ActionStrategy')
    for strategy in ActionStrategy.objects.all():
        changed = False
        if strategy.target_picker not in VALID_PICKERS:
            strategy.target_picker = DEFAULT_PICKER
            changed = True
        conditions = strategy.conditions or []
        kept = [c for c in conditions if c.get('type') in VALID_CONDITION_TYPES]
        if len(kept) != len(conditions):
            strategy.conditions = kept
            changed = True
        if changed:
            strategy.save()


class Migration(migrations.Migration):

    dependencies = [
        ('characters', '0005_alter_actionstrategy_target_picker'),
    ]

    operations = [
        migrations.RunPython(normalize, migrations.RunPython.noop),
    ]
