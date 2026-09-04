# -*- coding: utf-8 -*-
"""角色、门派、技能、行动策略、队伍的数据模型。

依据 design/001-角色设计.md 与 design/002-游戏规则.md。
"""

from django.conf import settings
from django.db import models

from .attributes import TOTAL_POINTS, Attributes, compute_attributes


class CharacterType(models.TextChoices):
    """角色类型"""
    WARRIOR = 'warrior', '战士'
    MAGE = 'mage', '法师'
    SUPPORT = 'support', '辅助'


class TargetScope(models.TextChoices):
    """策略/技能的作用对象"""
    ENEMY = 'enemy', '敌方'
    ALLY = 'ally', '我方'
    SELF = 'self', '自己'


class School(models.Model):
    """门派：战士-花果，法师-须弥海，辅助-化生"""
    name = models.CharField('门派名称', max_length=20, unique=True)
    character_type = models.CharField('角色类型', max_length=20, choices=CharacterType.choices)
    description = models.TextField('描述', blank=True, default='')

    class Meta:
        verbose_name = '门派'
        verbose_name_plural = verbose_name

    def __str__(self):
        return f'{self.name}（{self.get_character_type_display()}）'


class Skill(models.Model):
    """门派技能"""
    class EffectType(models.TextChoices):
        PHYS_DAMAGE = 'phys_damage', '物理伤害'
        MAG_DAMAGE = 'mag_damage', '法术伤害'
        HEAL = 'heal', '治疗'
        REVIVE = 'revive', '复活'

    class ExtraRule(models.TextChoices):
        SPEED_DESC = 'speed_desc', '速度最高'
        HP_ASC = 'hp_asc', '血量最低'

    name = models.CharField('技能名称', max_length=50, unique=True)
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name='skills', verbose_name='所属门派')
    description = models.TextField('描述', blank=True, default='')
    target_scope = models.CharField('可指定对象', max_length=10, choices=TargetScope.choices)
    effect_type = models.CharField('效果类型', max_length=20, choices=EffectType.choices)
    value_multiplier = models.DecimalField('数值倍率', max_digits=4, decimal_places=2, default=1,
                                           help_text='伤害/治疗/复活数值按此倍率计算，如推气过宫治疗量×2')
    extra_targets = models.PositiveSmallIntegerField('额外目标数', default=0,
                                                     help_text='除主目标外额外作用的目标数')
    extra_rule = models.CharField('额外目标规则', max_length=12, choices=ExtraRule.choices,
                                  default=ExtraRule.SPEED_DESC,
                                  help_text='额外目标的选取方式：速度最高（伤害技能）或血量最低（治疗技能，004）')
    min_value = models.PositiveIntegerField('最低数值', default=100)
    max_value = models.PositiveIntegerField('最高数值', default=0,
                                            help_text='0 表示无上限（如血量上限）')
    fail_if_target_alive = models.BooleanField('目标存活时失效', default=False,
                                               help_text='仅复活类技能使用：指定目标未倒地时技能不生效')

    class Meta:
        verbose_name = '技能'
        verbose_name_plural = verbose_name

    def __str__(self):
        return f'{self.name}（{self.get_effect_type_display()}）'


class Character(models.Model):
    """玩家角色。属性点分配后通过 attributes.compute_attributes 计算最终属性。"""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='characters', verbose_name='所属用户')
    name = models.CharField('角色名称', max_length=30)
    school = models.ForeignKey(School, on_delete=models.PROTECT, related_name='characters', verbose_name='门派')
    # 属性点分配（体魔力耐敏）
    ti = models.PositiveIntegerField('体', default=0)
    mo = models.PositiveIntegerField('魔', default=0)
    li = models.PositiveIntegerField('力', default=0)
    nai = models.PositiveIntegerField('耐', default=0)
    minjie = models.PositiveIntegerField('敏', default=0)
    # 装备配置（010）：{槽位: {'gems': [宝石键, ...], 'enhance': 'attribute'/'effect', 'effect': 特效键}}
    equipment = models.JSONField('装备', default=dict, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '角色'
        verbose_name_plural = verbose_name

    def __str__(self):
        return f'{self.name}（{self.school.name}）'

    @property
    def character_type(self) -> str:
        """角色类型（战士/法师/辅助），由门派决定"""
        return self.school.character_type

    @property
    def allocated_points(self) -> int:
        """已分配属性点"""
        return self.ti + self.mo + self.li + self.nai + self.minjie

    @property
    def remaining_points(self) -> int:
        """剩余可分配属性点"""
        return TOTAL_POINTS - self.allocated_points

    def attributes(self):
        """最终属性（Attributes 对象）：基础属性 + 属性点 + 装备宝石加成与特效（010）"""
        from .equipment import equipment_bonuses
        base = compute_attributes(self.character_type, self.ti, self.mo, self.li,
                                  self.nai, self.minjie)
        bonuses, effects = equipment_bonuses(self.equipment, self.character_type)
        return Attributes(
            hp=base.max_hp + bonuses['hp'],
            max_hp=base.max_hp + bonuses['hp'],
            phys_atk=base.phys_atk + bonuses['phys_atk'],
            mag_atk=base.mag_atk + bonuses['mag_atk'],
            phys_def=base.phys_def + bonuses['phys_def'],
            mag_def=base.mag_def + bonuses['mag_def'],
            heal=base.heal + bonuses['heal'],
            speed=base.speed + bonuses['speed'],
            crit_rate=effects['crit'],
            combo_rate=effects['combo'],
            ignore_rate=effects['ignore'],
        )

    def attributes_dict(self) -> dict:
        """最终属性字典，供模板展示"""
        data = self.attributes().to_dict()
        data['character_type'] = self.character_type
        data['school_name'] = self.school.name
        return data

    def has_strategy(self) -> bool:
        """是否已配置行动策略（赛前检查用）"""
        return self.strategies.exists()


class TargetPicker(models.TextChoices):
    """策略目标选择规则（design/005-行动策略 修订版）：
    cur_* 表示仅从存活的敌方/我方中选取；无前缀的表示包含倒地单位中的属性极值；
    hp_min/hp_max 即"当前血量最低/最高"（仅存活）。"""
    SPEED_MAX = 'speed_max', '速度最快'
    SPEED_MIN = 'speed_min', '速度最慢'
    ATK_MAX = 'atk_max', '物攻最高'
    MATK_MAX = 'matk_max', '法伤最高'
    PDEF_MIN = 'pdef_min', '物防最低'
    MDEF_MIN = 'mdef_min', '法防最低'
    HP_MIN = 'hp_min', '当前血量最低'
    HP_MAX = 'hp_max', '当前血量最高'
    CUR_SPEED_MAX = 'cur_speed_max', '当前速度最快'
    CUR_SPEED_MIN = 'cur_speed_min', '当前速度最慢'
    CUR_ATK_MAX = 'cur_atk_max', '当前物攻最高'
    CUR_MATK_MAX = 'cur_matk_max', '当前法攻最高'
    CUR_PDEF_MIN = 'cur_pdef_min', '当前物防最低'
    CUR_MDEF_MIN = 'cur_mdef_min', '当前法防最低'


class ActionStrategy(models.Model):
    """行动策略：角色最多 5 条，优先级 1-10 且不重复。

    - target_scope：技能的可指定对象（敌方/我方），由技能决定
    - target_picker：目标选择规则（005 修订版），cur_* 仅存活、无前缀含倒地；复活技能固定从倒地中选取
    - conditions 为条件列表（全部满足才执行，AND 关系；在每回合开始前判定一次），每项形如：
      {"type": "round", "value": 1}           第一/第二回合
      {"type": "speed_max_alive"}             速度最快的单位存活（针对作用对象阵营）
      {"type": "speed_max_down"}              速度最快的单位倒地
      {"type": "atk_max_alive"}               物攻最高的单位存活
      {"type": "matk_max_down"}               法伤最高的单位倒地
      {"type": "has_class", "value": "warrior"}    有存活的战士门派单位（mage/support 同理）
      {"type": "no_class", "value": "warrior"}     没有存活的战士门派单位
      {"type": "ally_down"}                   我方有角色倒地（针对行动角色己方）
      {"type": "ally_no_down"}                我方无角色倒地
      {"type": "fallback"}                   保底（无条件成立）
    条件为空表示无条件，永远成立。
    """
    character = models.ForeignKey(Character, on_delete=models.CASCADE,
                                  related_name='strategies', verbose_name='角色')
    priority = models.PositiveSmallIntegerField('优先级', help_text='1-10，数字越小优先级越高，同一角色内不允许重复')
    target_scope = models.CharField('作用对象', max_length=10, choices=TargetScope.choices)
    target_picker = models.CharField('目标选择', max_length=20, choices=TargetPicker.choices,
                                     default=TargetPicker.CUR_SPEED_MAX)
    skill = models.ForeignKey(Skill, on_delete=models.PROTECT, related_name='strategies', verbose_name='使用技能')
    conditions = models.JSONField('条件列表', default=list, blank=True)

    class Meta:
        verbose_name = '行动策略'
        verbose_name_plural = verbose_name
        constraints = [
            models.CheckConstraint(condition=models.Q(priority__gte=1) & models.Q(priority__lte=10),
                                   name='strategy_priority_range'),
        ]
        unique_together = ('character', 'priority')

    def __str__(self):
        return f'{self.character.name} 优先级{self.priority}：{self.skill.name}'


class Team(models.Model):
    """队伍：5 个角色（允许重复），通过 TeamMember 记录槽位"""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='teams', verbose_name='所属用户')
    name = models.CharField('队伍名称', max_length=30, unique=True)
    # 队伍标签（009）：如"冠军ai"、"精英ai"、"最强ai组合"，海选/赛事授予
    labels = models.JSONField('标签', default=list, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '队伍'
        verbose_name_plural = verbose_name

    def __str__(self):
        return f'{self.name}（{self.user.username}）'

    @property
    def members(self):
        """按槽位排序的角色列表"""
        return [m.character for m in self.slots.select_related('character__school').order_by('slot')]

    @property
    def is_full(self) -> bool:
        return self.slots.count() >= 5


class TeamMember(models.Model):
    """队伍成员（按槽位记录，允许同一角色多次上场）"""
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='slots', verbose_name='队伍')
    character = models.ForeignKey(Character, on_delete=models.CASCADE, related_name='team_slots', verbose_name='角色')
    slot = models.PositiveSmallIntegerField('槽位', help_text='0-4')

    class Meta:
        verbose_name = '队伍成员'
        verbose_name_plural = verbose_name
        unique_together = ('team', 'slot')

    def __str__(self):
        return f'{self.team.name} #{self.slot}: {self.character.name}'
