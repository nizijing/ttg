# -*- coding: utf-8 -*-
"""基础数据：门派、技能、AI 挑战队伍（幂等，可重复执行）"""

from django.db import migrations

# 属性点上限（迁移内硬编码为当时值，避免依赖应用代码；变更请新建迁移）
TOTAL_POINTS = 40

SCHOOLS = [
    ('花果', 'warrior', '战士门派，擅长群体物理伤害（泼天乱棍）'),
    ('须弥海', 'mage', '法师门派，擅长群体法术伤害（击水三千）'),
    ('化生', 'support', '辅助门派，擅长治疗（推气过宫）与复活（我佛慈悲）'),
]

SKILLS = [
    # 花果 - 泼天乱棍：物理伤害，主目标+速度最高2个敌方，最低100
    ('泼天乱棍', '花果', 'enemy', 'phys_damage', 1.0, 2, 100, 0, False,
     '群体物理伤害：对被指定的敌方单体及敌方速度最高的两个单位造成物理伤害'),
    # 须弥海 - 击水三千：法术伤害，主目标+速度最高3个敌方，最低100
    ('击水三千', '须弥海', 'enemy', 'mag_damage', 1.0, 3, 100, 0, False,
     '群体法术伤害：对被指定的敌方单体及敌方速度最高的三个单位造成法术伤害'),
    # 化生 - 推气过宫：治疗，主目标+我方速度最高2个非倒地单位，治疗量×2，最低100，不超过血量上限
    ('推气过宫', '化生', 'ally', 'heal', 2.0, 2, 100, 0, False,
     '回复血量：为被指定的我方单体及我方速度最高的2个非倒地单位回复治疗量×2的血量'),
    # 化生 - 我佛慈悲：复活主目标，回血=治疗量，最低100，不超过血量上限；目标未倒地则失效
    ('我佛慈悲', '化生', 'ally', 'revive', 1.0, 0, 100, 0, True,
     '复活我方单体成员并回复其治疗量的血量；目标未倒地时技能失效'),
]

# AI 挑战队伍：5 名 NPC（2战士+2法师+1辅助），属性点合计 40
AI_TEAM_NAME = '系统挑战队'
NPC_CHARACTERS = [
    ('挑战·刀客', '花果', {'ti': 10, 'mo': 0, 'li': 15, 'nai': 10, 'minjie': 5}, '泼天乱棍', 'enemy', []),
    ('挑战·武僧', '花果', {'ti': 10, 'mo': 0, 'li': 12, 'nai': 12, 'minjie': 6}, '泼天乱棍', 'enemy', []),
    ('挑战·术士', '须弥海', {'ti': 10, 'mo': 20, 'li': 0, 'nai': 5, 'minjie': 5}, '击水三千', 'enemy', []),
    ('挑战·灵师', '须弥海', {'ti': 11, 'mo': 18, 'li': 0, 'nai': 5, 'minjie': 6}, '击水三千', 'enemy', []),
    ('挑战·医师', '化生', {'ti': 15, 'mo': 5, 'li': 0, 'nai': 15, 'minjie': 5}, '推气过宫', 'ally', []),
]

NPC_USERNAME = 'npc_ai'


def seed(apps, schema_editor):
    School = apps.get_model('characters', 'School')
    Skill = apps.get_model('characters', 'Skill')
    User = apps.get_model('auth', 'User')
    Character = apps.get_model('characters', 'Character')
    ActionStrategy = apps.get_model('characters', 'ActionStrategy')
    Team = apps.get_model('characters', 'Team')
    TeamMember = apps.get_model('characters', 'TeamMember')

    # 门派
    school_map = {}
    for name, ctype, desc in SCHOOLS:
        school, _ = School.objects.get_or_create(name=name, defaults={
            'character_type': ctype, 'description': desc})
        school_map[name] = school

    # 技能
    skill_map = {}
    for (name, school_name, scope, etype, mult, extra, minv, maxv, fail, desc) in SKILLS:
        skill, _ = Skill.objects.get_or_create(
            name=name,
            defaults={
                'school': school_map[school_name],
                'target_scope': scope,
                'effect_type': etype,
                'value_multiplier': mult,
                'extra_targets': extra,
                'min_value': minv,
                'max_value': maxv,
                'fail_if_target_alive': fail,
                'description': desc,
            })
        skill_map[name] = skill

    # AI 用户与挑战队伍（幂等）
    npc_user, _ = User.objects.get_or_create(
        username=NPC_USERNAME, defaults={'is_staff': False})

    team, _ = Team.objects.get_or_create(user=npc_user, name=AI_TEAM_NAME)
    for slot, (cname, school_name, points, skill_name, scope, conditions) in enumerate(NPC_CHARACTERS):
        character, _ = Character.objects.get_or_create(
            user=npc_user, name=cname,
            defaults={
                'school': school_map[school_name],
                'ti': points['ti'], 'mo': points['mo'],
                'li': points['li'], 'nai': points['nai'], 'minjie': points['minjie'],
            })
        # 兼容旧版 400 点体系：属性点超出当前上限时等比缩小 10 倍（效果等价）
        allocated = character.ti + character.mo + character.li + character.nai + character.minjie
        if allocated > TOTAL_POINTS:
            character.ti = character.ti // 10
            character.mo = character.mo // 10
            character.li = character.li // 10
            character.nai = character.nai // 10
            character.minjie = character.minjie // 10
            character.save()
        # 策略：无条件使用主技能
        ActionStrategy.objects.get_or_create(
            character=character, priority=1,
            defaults={'target_scope': scope, 'skill': skill_map[skill_name], 'conditions': conditions})
        # 队伍槽位
        TeamMember.objects.get_or_create(team=team, slot=slot, defaults={'character': character})


class Migration(migrations.Migration):

    dependencies = [
        ('characters', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
