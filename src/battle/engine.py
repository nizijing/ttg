# -*- coding: utf-8 -*-
"""全自动回合制战斗引擎（纯逻辑，不依赖 Django ORM，便于单元测试）。

依据 design/002-游戏规则.md、design/004-技能设计.md、design/005-行动策略.md
及 docs/设计决策.md 实现：

- 赛前检查：队伍每名角色至少配置 1 条行动策略；队伍中至少 1 个战士或法师
- 赛前调整：双方所有角色速度随机上下波动 5%，波动后所有角色速度必须全部不同，
  重复者再次 ±5% 波动直至不重复
- 策略判定时机：每回合开始前按优先级（数字小者高）判定条件一次，确定该角色
  本回合的行动与目标选择规则；所有条件均不满足则本回合观望
- 回合流程：全体角色按波动后速度降序入队，遍历未行动队列 2 次，非倒地且未行动
  者执行本回合行动，行动后从未行动队列中剔除
- 目标选择：按策略的目标选择规则（005，22 种）选取；cur_* 仅存活、无前缀含倒地；
  复活技能固定从倒地中选取；多个单位同时满足时随机选一个；轮到行动时目标已倒地
  则从存活的敌方/我方中随机选一个；额外目标=按速度最高的 N 个存活单位（去重）
- 胜利条件：回合结束时对手全倒且我方存活则胜；双方全倒平局；50 回合未分出
  胜负按存活数量裁决，相同则平局
- 数值：物理伤害=物攻-物防；法术伤害=法攻-法防；治疗=治疗量×倍率；复活回血
  =治疗量×倍率；均不低于最低数值；治疗/复活不超过血量上限
"""

from dataclasses import dataclass, field
import random


class BattleError(Exception):
    """战斗规则校验失败（赛前检查不通过等）"""


@dataclass
class SkillDef:
    """技能定义"""
    name: str
    effect_type: str          # phys_damage / mag_damage / heal / revive
    target_scope: str         # enemy / ally / self
    value_multiplier: float = 1.0
    extra_targets: int = 0
    extra_rule: str = 'speed_desc'   # 额外目标规则（004）：speed_desc 速度最高 / hp_asc 血量最低
    min_value: int = 100
    max_value: int = 0        # 0 表示无上限
    fail_if_target_alive: bool = False


@dataclass
class StrategyDef:
    """行动策略定义"""
    priority: int
    target_scope: str         # enemy / ally / self（须与技能可指定对象一致）
    skill_name: str
    target_picker: str = 'cur_speed_max'   # 目标选择规则（005）
    conditions: list = field(default_factory=list)   # [{"type": ..., "value": ...}]


@dataclass
class Combatant:
    """战斗中的角色快照"""
    id: str
    name: str
    character_type: str       # warrior / mage / support
    school: str
    max_hp: int
    phys_atk: int
    mag_atk: int
    phys_def: int
    mag_def: int
    heal: int
    speed: int
    hp: int = None
    alive: bool = True
    acted: bool = False
    strategies: list = field(default_factory=list)    # [StrategyDef]
    skills: dict = field(default_factory=dict)        # {name: SkillDef}
    # 装备特效几率（010）
    crit_rate: float = 0.0    # 暴击率：属性+100 计算，结果×2
    combo_rate: float = 0.0   # 法术连击率：追加 0.5 倍伤害（可再暴击）
    ignore_rate: float = 0.0  # 防御忽视率：忽视对方对应防御的百分比

    def __post_init__(self):
        if self.hp is None:
            self.hp = self.max_hp

    @property
    def hp_ratio(self) -> float:
        """当前血量百分比"""
        return self.hp / self.max_hp if self.max_hp else 0.0


@dataclass
class BattleResult:
    """战斗结果"""
    winner: str               # 'a' / 'b' / 'draw'
    rounds: int
    log: list                 # 每回合事件列表，供页面动画展示
    fighters: dict = field(default_factory=dict)   # {'a': [...], 'b': [...]}
                                                   # 速度调整后的参赛角色属性快照（006）


def _fighter_snapshots(combatants: list) -> list:
    """导出速度调整后的角色属性快照（战斗界面左右两侧展示用，006）"""
    return [{
        'id': c.id,
        'name': c.name,
        'character_type': c.character_type,
        'school': c.school,
        'hp': c.hp,
        'max_hp': c.max_hp,
        'phys_atk': c.phys_atk,
        'mag_atk': c.mag_atk,
        'phys_def': c.phys_def,
        'mag_def': c.mag_def,
        'heal': c.heal,
        'speed': c.speed,
    } for c in combatants]


# ---------------------------------------------------------------------------
# 目标选择规则（005 修订版）：picker -> (属性名, 排序方向)  direction=-1 取最大
# ---------------------------------------------------------------------------
PICKER_KEY = {
    'speed_max': ('speed', -1), 'speed_min': ('speed', 1),
    'atk_max': ('phys_atk', -1), 'matk_max': ('mag_atk', -1),
    'pdef_min': ('phys_def', 1), 'mdef_min': ('mag_def', 1),
    'hp_min': ('hp', 1), 'hp_max': ('hp', -1),
    'cur_speed_max': ('speed', -1), 'cur_speed_min': ('speed', 1),
    'cur_atk_max': ('phys_atk', -1), 'cur_matk_max': ('mag_atk', -1),
    'cur_pdef_min': ('phys_def', 1), 'cur_mdef_min': ('mag_def', 1),
}

# 仅从存活单位中选取的 picker（"当前血量最低/最高"与 cur_* 前缀）
CUR_ONLY_PICKERS = {'hp_min', 'hp_max',
                    'cur_speed_max', 'cur_speed_min', 'cur_atk_max', 'cur_matk_max',
                    'cur_pdef_min', 'cur_mdef_min'}


def _jitter_speed(c: Combatant, rng: random.Random) -> Combatant:
    """复制角色并按 ±5% 波动速度（赛前数据调整）"""
    import copy
    cc = copy.copy(c)
    cc.speed = round(c.speed * rng.uniform(0.95, 1.05))
    cc.hp = c.hp
    cc.alive = True
    cc.acted = False
    return cc


def _jitter_unique(team: list, rng: random.Random) -> list:
    """赛前速度调整：±5% 波动后所有角色速度必须全部不同，重复者再次波动"""
    combatants = [_jitter_speed(c, rng) for c in team]
    guard = 0
    while guard < 500:
        speeds = [c.speed for c in combatants]
        dup_speeds = {s for s in speeds if speeds.count(s) > 1}
        if not dup_speeds:
            return combatants
        for c in combatants:
            if c.speed in dup_speeds:
                c.speed = round(c.speed * rng.uniform(0.95, 1.05))
        guard += 1
    # 极少数极端情况下仍重复：按索引微调保证唯一
    seen = set()
    for i, c in enumerate(combatants):
        while c.speed in seen:
            c.speed += 1
        seen.add(c.speed)
    return combatants


def _conditions_met(strategy: StrategyDef, round_no: int,
                    target_side: list, my_side: list) -> bool:
    """策略条件判定（AND 关系，每回合开始前判定一次，005 修订版）。

    - target_side：策略作用对象对应阵营（速度/属性极值、门派存活等条件针对该阵营）
    - my_side：行动角色己方阵营（"我方有/无角色倒地"条件针对该阵营）
    """
    def attr_extreme(attr, direction):
        """取指定属性极值单位（方向 -1 最大 / 1 最小）"""
        if not target_side:
            return None
        if direction == -1:
            return max(target_side, key=lambda x: getattr(x, attr))
        return min(target_side, key=lambda x: getattr(x, attr))

    for cond in strategy.conditions:
        t = cond.get('type')
        v = cond.get('value')
        if t == 'round':
            ok = round_no == v
        elif t in ('speed_max_alive', 'speed_max_down'):
            unit = attr_extreme('speed', -1)
            ok = bool(unit) and (unit.alive if t.endswith('_alive') else not unit.alive)
        elif t == 'atk_max_alive':
            unit = attr_extreme('phys_atk', -1)
            ok = bool(unit) and unit.alive
        elif t == 'matk_max_down':
            unit = attr_extreme('mag_atk', -1)
            ok = bool(unit) and not unit.alive
        elif t == 'has_class':
            ok = any(x.alive and x.character_type == v for x in target_side)
        elif t == 'no_class':
            ok = not any(x.alive and x.character_type == v for x in target_side)
        elif t == 'ally_down':
            ok = any(not x.alive for x in my_side)
        elif t == 'ally_no_down':
            ok = all(x.alive for x in my_side)
        elif t == 'fallback':
            ok = True
        else:
            ok = False
        if not ok:
            return False
    return True


def pick_target(scope: str, picker: str, skill: SkillDef, me: Combatant,
                my_side: list, enemy_side: list, rng: random.Random):
    """按目标选择规则选取主目标（005）。

    - 复活技能：固定从倒地单位中按 picker 排序选取
    - cur_*/hp_min/hp_max：仅从存活单位选取
    - 其余（含倒地）：从全部单位按属性极值选取，多个并列时随机选一个
    """
    if scope == 'self':
        return me if me.alive else None
    side = enemy_side if scope == 'enemy' else my_side

    if skill.effect_type == 'revive':
        pool = [x for x in side if not x.alive]
    elif picker in CUR_ONLY_PICKERS:
        pool = [x for x in side if x.alive]
    else:
        pool = list(side)

    if not pool:
        return None
    attr, direction = PICKER_KEY[picker]
    values = [getattr(x, attr) for x in pool]
    extreme = max(values) if direction == -1 else min(values)
    candidates = [x for x in pool if getattr(x, attr) == extreme]
    return rng.choice(candidates)


def _resolve_target(scope: str, picker: str, skill: SkillDef, me: Combatant,
                    my_side: list, enemy_side: list, rng: random.Random):
    """执行时的目标处理（002 比赛开始第 4/5 条）：

    - 伤害类技能：主目标已倒地 → 从存活的目标阵营单位中随机选一个
    - 复活类技能：主目标已被复活（不再倒地）→ 从倒地的我方单位中重新选取；
      没有倒地单位则返回 None（跳过此次行动，视为已行动）
    - 无候选目标：返回 None（跳过此次行动）
    """
    target = pick_target(scope, picker, skill, me, my_side, enemy_side, rng)
    if target is None:
        return None
    if skill.effect_type == 'revive':
        if target.alive:
            # 目标已被复活：从倒地的我方单位中重新选取
            downed = [x for x in my_side if not x.alive]
            return rng.choice(downed) if downed else None
        return target
    if not target.alive:
        side = enemy_side if scope == 'enemy' else my_side
        alive = [x for x in side if x.alive]
        return rng.choice(alive) if alive else None
    return target


def _extra_targets(skill: SkillDef, main_target, my_side: list, enemy_side: list,
                   scope: str) -> list:
    """除主目标外，额外作用的 N 个存活单位（与主目标去重）。
    按技能额外目标规则排序（004）：伤害技能取速度最高，治疗技能取血量最低。"""
    side = enemy_side if scope == 'enemy' else my_side
    alive = [x for x in side if x.alive and x is not main_target]
    if skill.extra_rule == 'hp_asc':
        alive.sort(key=lambda x: x.hp)
    else:
        alive.sort(key=lambda x: x.speed, reverse=True)
    return alive[:skill.extra_targets]


def _apply_effect(actor: Combatant, skill: SkillDef, target: Combatant,
                  side: str = '', rng: random.Random = None) -> list:
    """对单个目标结算技能效果，返回效果事件列表（可能含主伤害+连击追加伤害）。

    装备特效（010）：
    - 防御忽视：始终生效，忽视对方对应防御的 ignore_rate 百分比
    - 暴击：按 crit_rate 触发，攻击/治疗属性临时 +100 参与计算，计算结果×2
    - 法术连击：法术伤害后按 combo_rate 触发，追加主伤害 0.5 倍的伤害（可再暴击）
    """
    rng = rng or random.Random()

    def clamp_low(v):
        return max(v, skill.min_value)

    if skill.effect_type in ('phys_damage', 'mag_damage'):
        if not target.alive:
            return []
        if skill.effect_type == 'phys_damage':
            atk = actor.phys_atk
            defense = target.phys_def * (1 - actor.ignore_rate)
        else:
            atk = actor.mag_atk
            defense = target.mag_def * (1 - actor.ignore_rate)
        # 暴击：属性临时 +100 参与计算，结果×2
        crit = rng.random() < actor.crit_rate
        if crit:
            atk += 100
        value = clamp_low(int(round(atk - defense)))
        if crit:
            value *= 2
        target.hp = max(0, target.hp - value)
        if target.hp == 0:
            target.alive = False
        effects = [{'target': target.id, 'type': 'damage', 'value': value,
                    'hp': target.hp, 'down': not target.alive, 'by': side, 'crit': crit}]
        # 法术连击（010）：法术伤害后追加主伤害 0.5 倍，目标不变，可再暴击
        if skill.effect_type == 'mag_damage' and actor.combo_rate > 0 and target.alive:
            if rng.random() < actor.combo_rate:
                combo_crit = rng.random() < actor.crit_rate
                combo_value = int(round(value * 0.5 * (2 if combo_crit else 1)))
                target.hp = max(0, target.hp - combo_value)
                if target.hp == 0:
                    target.alive = False
                effects.append({'target': target.id, 'type': 'damage', 'value': combo_value,
                                'hp': target.hp, 'down': not target.alive, 'by': side,
                                'crit': combo_crit, 'combo': True})
        return effects

    if skill.effect_type == 'heal':
        if not target.alive:
            return []
        crit = rng.random() < actor.crit_rate
        heal_attr = actor.heal + (100 if crit else 0)
        value = clamp_low(int(heal_attr * skill.value_multiplier))
        if crit:
            value *= 2
        target.hp = min(target.max_hp, target.hp + value)
        return [{'target': target.id, 'type': 'heal', 'value': value,
                 'hp': target.hp, 'down': False, 'by': side, 'crit': crit}]

    if skill.effect_type == 'revive':
        # 复活只对倒地目标生效（主目标由调用方保证倒地；防御性再校验一次）
        if target.alive:
            return []
        crit = rng.random() < actor.crit_rate
        heal_attr = actor.heal + (100 if crit else 0)
        value = clamp_low(int(heal_attr * skill.value_multiplier))
        if crit:
            value *= 2
        target.hp = min(target.max_hp, value)
        target.alive = True
        return [{'target': target.id, 'type': 'revive', 'value': value,
                 'hp': target.hp, 'down': False, 'by': side, 'crit': crit}]

    return []


def _execute_strategy(actor: Combatant, strategy: StrategyDef,
                      my_side: list, enemy_side: list, rng: random.Random,
                      round_log: list, side: str = '') -> None:
    """执行角色本回合已判定的策略行动，并写入回合日志（side 为施法方 a/b）"""
    skill = actor.skills.get(strategy.skill_name)
    if skill is None:
        return
    event = {'actor': actor.id, 'skill': skill.name, 'effects': []}

    main_target = _resolve_target(strategy.target_scope, strategy.target_picker,
                                  skill, actor, my_side, enemy_side, rng)

    # 复活技能：指定目标未倒地则技能不生效（特殊机制）
    if skill.effect_type == 'revive' and main_target is not None and main_target.alive:
        event['failed'] = True
        event['action'] = f'对 {main_target.name} 使用 {skill.name}，目标未倒地，技能失效'
        round_log.append(event)
        return

    if main_target is None:
        event['failed'] = True
        event['action'] = f'使用 {skill.name}，但无可用目标'
        round_log.append(event)
        return

    targets = [main_target] + _extra_targets(skill, main_target, my_side, enemy_side,
                                             strategy.target_scope)
    event['action'] = f'使用 {skill.name}'
    for t in targets:
        event['effects'].extend(_apply_effect(actor, skill, t, side, rng))
    round_log.append(event)


def _resolve_strategy(actor: Combatant, round_no: int,
                      my_side: list, enemy_side: list):
    """回合开始前按优先级判定该角色本回合的策略（第一个条件全部满足的策略）"""
    for strategy in sorted(actor.strategies, key=lambda s: s.priority):
        target_side = enemy_side if strategy.target_scope == 'enemy' else my_side
        if _conditions_met(strategy, round_no, target_side, my_side):
            return strategy
    return None


def _check_team(team: list, side: str) -> None:
    """赛前检查：每名角色至少 1 条策略；队伍至少 1 个战士或法师"""
    for c in team:
        if not c.strategies:
            raise BattleError(f'{side} 队伍角色「{c.name}」未配置行动策略')
    if not any(c.character_type in ('warrior', 'mage') for c in team):
        raise BattleError(f'{side} 队伍至少需要 1 名战士或法师角色')


def _round_settlement(team_a: list, team_b: list, round_no: int, log: list,
                      fighters: dict) -> BattleResult:
    """回合结束结算：判断胜负；超过 50 回合按存活数裁决"""
    a_alive = [x for x in team_a if x.alive]
    b_alive = [x for x in team_b if x.alive]

    if not a_alive and not b_alive:
        return BattleResult(winner='draw', rounds=round_no, log=log, fighters=fighters)
    if not a_alive:
        return BattleResult(winner='b', rounds=round_no, log=log, fighters=fighters)
    if not b_alive:
        return BattleResult(winner='a', rounds=round_no, log=log, fighters=fighters)
    return None


def run_battle(team_a: list, team_b: list, seed=None) -> BattleResult:
    """运行一场完整战斗。

    参数：team_a / team_b 为 Combatant 列表（各 5 人）。
    返回 BattleResult。若赛前检查不通过抛出 BattleError。
    """
    _check_team(team_a, '甲方')
    _check_team(team_b, '乙方')

    rng = random.Random(seed)
    a = _jitter_unique(team_a, rng)
    b = _jitter_unique(team_b, rng)
    # 006：速度调整后的角色属性快照（界面展示用）
    fighters = {'a': _fighter_snapshots(a), 'b': _fighter_snapshots(b)}
    log = []

    for round_no in range(1, 51):
        # 回合开始：重置行动状态；按策略设置判定本回合行动（条件在回合开始前判定一次）
        for c in a + b:
            c.acted = False
        actions = {}
        for c in a + b:
            my_side = a if c in a else b
            enemy_side = b if c in a else a
            if c.alive:
                actions[c.id] = _resolve_strategy(c, round_no, my_side, enemy_side)
            else:
                actions[c.id] = None

        # 全体角色按波动后速度降序入队
        queue = sorted(a + b, key=lambda x: x.speed, reverse=True)
        round_log = []
        # 遍历未行动队列 2 次：非倒地且未行动者执行本回合行动，行动后从未行动队列中剔除
        for _ in range(2):
            remaining = []
            for c in queue:
                if not c.alive or c.acted:
                    remaining.append(c)
                    continue
                my_side = a if c in a else b
                enemy_side = b if c in a else a
                strategy = actions.get(c.id)
                if strategy is None:
                    round_log.append({'actor': c.id, 'skill': None, 'action': '观望，未行动',
                                      'effects': []})
                else:
                    side = 'a' if c in a else 'b'
                    _execute_strategy(c, strategy, my_side, enemy_side, rng, round_log, side)
                c.acted = True
                # 行动后剔除（不加入 remaining）
            queue = remaining
        log.append({'round': round_no, 'events': round_log})

        # 回合结束结算
        result = _round_settlement(a, b, round_no, log, fighters)
        if result:
            return result

    # 50 回合后按存活数裁决
    a_alive = sum(1 for x in a if x.alive)
    b_alive = sum(1 for x in b if x.alive)
    if a_alive > b_alive:
        winner = 'a'
    elif b_alive > a_alive:
        winner = 'b'
    else:
        winner = 'draw'
    return BattleResult(winner=winner, rounds=50, log=log, fighters=fighters)


def battle_worker(pair):
    """单场对战工作函数（模块顶层定义，供多进程池 pickling；引擎为纯逻辑，
    子进程导入本模块不触发 Django 应用加载）"""
    snap_a, snap_b = pair
    return run_battle(snap_a, snap_b)


# ---------------------------------------------------------------------------
# 模型到引擎快照的转换（供视图层调用）
# ---------------------------------------------------------------------------

def combatant_from_model(character, slot=0) -> Combatant:
    """将 characters.Character 模型实例转换为战斗引擎快照（id 含槽位，保证同角色多次上场时唯一）"""
    attrs = character.attributes()
    skills = {}
    for skill in character.school.skills.all():
        skills[skill.name] = SkillDef(
            name=skill.name,
            effect_type=skill.effect_type,
            target_scope=skill.target_scope,
            value_multiplier=float(skill.value_multiplier),
            extra_targets=skill.extra_targets,
            extra_rule=skill.extra_rule,
            min_value=skill.min_value,
            max_value=skill.max_value,
            fail_if_target_alive=skill.fail_if_target_alive,
        )
    strategies = [
        StrategyDef(
            priority=s.priority,
            target_scope=s.target_scope,
            skill_name=s.skill.name,
            target_picker=s.target_picker,
            conditions=list(s.conditions or []),
        )
        for s in character.strategies.select_related('skill').all()
    ]
    return Combatant(
        id=f'{character.id}-{slot}',
        name=character.name,
        character_type=character.character_type,
        school=character.school.name,
        max_hp=attrs.max_hp,
        phys_atk=attrs.phys_atk,
        mag_atk=attrs.mag_atk,
        phys_def=attrs.phys_def,
        mag_def=attrs.mag_def,
        heal=attrs.heal,
        speed=attrs.speed,
        strategies=strategies,
        skills=skills,
        crit_rate=attrs.crit_rate,
        combo_rate=attrs.combo_rate,
        ignore_rate=attrs.ignore_rate,
    )


def team_snapshots(team) -> list:
    """将 characters.Team 模型实例转换为 Combatant 列表（按槽位顺序）"""
    return [combatant_from_model(ch, slot=i) for i, ch in enumerate(team.members)]
