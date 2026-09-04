# -*- coding: utf-8 -*-
"""战斗引擎测试：验证 design/002 战斗规则、design/004 技能、design/005 行动策略"""

import random

from django.test import SimpleTestCase

from battle.engine import (BattleError, Combatant, SkillDef, StrategyDef,
                           _apply_effect, _check_team, _conditions_met,
                           _execute_strategy, _extra_targets, _jitter_speed,
                           _jitter_unique, _resolve_target, _round_settlement,
                           pick_target, run_battle)


def skill(name='测试技能', effect_type='phys_damage', target_scope='enemy',
          value_multiplier=1.0, extra_targets=2, min_value=100, max_value=0,
          fail_if_target_alive=False):
    return SkillDef(name=name, effect_type=effect_type, target_scope=target_scope,
                    value_multiplier=value_multiplier, extra_targets=extra_targets,
                    min_value=min_value, max_value=max_value,
                    fail_if_target_alive=fail_if_target_alive)


def strat(priority=1, target_scope='enemy', skill_name='测试技能',
          target_picker='cur_speed_max', conditions=None):
    return StrategyDef(priority=priority, target_scope=target_scope,
                       skill_name=skill_name, target_picker=target_picker,
                       conditions=conditions or [])


def idle():
    """观望策略：条件永不满足（第99回合），角色因此不行动"""
    return strat(priority=1, skill_name='测试技能', conditions=[{'type': 'round', 'value': 99}])


def fighter(name, hp=10000, atk=1000, defense=700, speed=500, strategies=None,
            skills=None, heal=0, ctype='warrior', max_hp=None):
    """构造战士型 Combatant（默认 hp 即 max_hp，可单独指定 max_hp）"""
    if max_hp is None:
        max_hp = hp
    return Combatant(id=name, name=name, character_type=ctype, school='花果',
                     max_hp=max_hp, phys_atk=atk, mag_atk=0, phys_def=defense,
                     mag_def=400, heal=heal, speed=speed, hp=hp,
                     strategies=strategies or [], skills=skills or {})


def support(name, hp=10000, heal=500, speed=500, strategies=None, skills=None, max_hp=None):
    if max_hp is None:
        max_hp = hp
    return Combatant(id=name, name=name, character_type='support', school='化生',
                     max_hp=max_hp, phys_atk=0, mag_atk=0, phys_def=700,
                     mag_def=600, heal=heal, speed=speed, hp=hp,
                     strategies=strategies or [], skills=skills or {})


class TeamCheckTest(SimpleTestCase):
    """赛前检查"""

    def test_no_strategy_raises(self):
        a = [fighter('a1')]
        with self.assertRaises(BattleError):
            _check_team(a, '甲方')

    def test_no_warrior_or_mage_raises(self):
        # 全辅助队伍：没有战士/法师
        team = [support('s1', strategies=[strat(skill_name='治疗')],
                        skills={'治疗': skill('治疗', 'heal', 'ally')})
                for _ in range(5)]
        with self.assertRaises(BattleError):
            _check_team(team, '甲方')

    def test_valid_team_passes(self):
        team = [fighter('a1', strategies=[strat()],
                        skills={'测试技能': skill()})]
        _check_team(team, '甲方')  # 不应抛异常

    def test_team_with_mage_passes(self):
        team = [Combatant(id='m1', name='m1', character_type='mage', school='须弥海',
                          max_hp=3000, phys_atk=0, mag_atk=1000, phys_def=900,
                          mag_def=400, heal=0, speed=500,
                          strategies=[strat()],
                          skills={'测试技能': skill('测试技能', 'mag_damage')})]
        _check_team(team, '甲方')


class SpeedJitterTest(SimpleTestCase):
    """赛前速度波动 ±5%"""

    def test_jitter_within_range(self):
        rng = random.Random(42)
        c = fighter('x', speed=500)
        for _ in range(50):
            j = _jitter_speed(c, rng)
            self.assertGreaterEqual(j.speed, round(500 * 0.95))
            self.assertLessEqual(j.speed, round(500 * 1.05))

    def test_jitter_does_not_mutate_original(self):
        rng = random.Random(1)
        c = fighter('x', speed=500, hp=1000)
        _jitter_speed(c, rng)
        self.assertEqual(c.speed, 500)
        self.assertEqual(c.hp, 1000)

    def test_jitter_unique_all_different(self):
        """002：波动后所有角色速度必须全部不同（重复者再次波动）"""
        rng = random.Random(7)
        team = [fighter(f'c{i}', speed=500) for i in range(5)]
        jittered = _jitter_unique(team, rng)
        speeds = [c.speed for c in jittered]
        self.assertEqual(len(speeds), len(set(speeds)))
        for s in speeds:
            self.assertGreaterEqual(s, round(500 * 0.95) - 5)
            self.assertLessEqual(s, round(500 * 1.05) + 5)


class TargetSelectionTest(SimpleTestCase):
    """目标选择规则（005）"""

    def setUp(self):
        self.rng = random.Random(1)
        self.fast = fighter('fast', speed=600)
        self.slow = fighter('slow', speed=400)
        self.enemies = [self.slow, self.fast]
        self.me = fighter('me', speed=500)
        self.allies = [self.me]

    def test_cur_speed_max_picks_fastest_alive(self):
        t = pick_target('enemy', 'cur_speed_max', skill(), self.me, self.allies,
                        self.enemies, self.rng)
        self.assertIs(t, self.fast)

    def test_cur_speed_max_excludes_downed(self):
        self.fast.alive = False
        t = pick_target('enemy', 'cur_speed_max', skill(), self.me, self.allies,
                        self.enemies, self.rng)
        self.assertIs(t, self.slow)

    def test_speed_max_includes_downed(self):
        """无前缀（含倒地）：速度最快的单位可能是倒地单位"""
        self.fast.alive = False
        t = pick_target('enemy', 'speed_max', skill(), self.me, self.allies,
                        self.enemies, self.rng)
        self.assertIs(t, self.fast)  # fast 倒地但速度仍最高

    def test_hp_min_picks_lowest_hp_alive(self):
        low = fighter('low', hp=1000, max_hp=10000)
        high = fighter('high', hp=9000, max_hp=10000)
        side = [low, high]
        t = pick_target('ally', 'hp_min', skill('治疗', 'heal', 'ally'),
                        support('healer'), side, [], self.rng)
        self.assertIs(t, low)

    def test_revive_picks_downed(self):
        down = fighter('down', hp=0, max_hp=10000)
        up = fighter('up', hp=8000)
        down.alive = False
        side = [up, down]
        t = pick_target('ally', 'cur_speed_max',
                        skill('复活', 'revive', 'ally', fail_if_target_alive=True),
                        support('healer'), side, [], self.rng)
        self.assertIs(t, down)  # 复活固定从倒地中选取

    def test_self(self):
        t = pick_target('self', 'cur_speed_max', skill(), self.me, self.allies,
                        self.enemies, self.rng)
        self.assertIs(t, self.me)

    def test_no_target_returns_none(self):
        enemies = [fighter('a', hp=0, max_hp=10000)]
        enemies[0].alive = False
        t = pick_target('enemy', 'cur_speed_max', skill(), self.me, self.allies,
                        enemies, self.rng)
        self.assertIsNone(t)

    def test_tie_picks_randomly(self):
        """多个单位同时满足条件时随机选一个（002 第5条）"""
        e1 = fighter('e1', speed=600)
        e2 = fighter('e2', speed=600)
        enemies = [e1, e2]
        picked = {pick_target('enemy', 'cur_speed_max', skill(), self.me,
                              self.allies, enemies, random.Random(i)).id
                  for i in range(40)}
        self.assertEqual(picked, {'e1', 'e2'})  # 并列速度时两个都可能被选到

    def test_resolve_target_replaces_downed(self):
        """轮到行动时目标已倒地 → 从存活的敌方随机选一个（002 第4条）"""
        down = fighter('d', speed=600)
        down.alive = False
        alive = fighter('a', speed=400)
        enemies = [down, alive]
        t = _resolve_target('enemy', 'cur_speed_max', skill(), self.me,
                            self.allies, enemies, self.rng)
        self.assertIs(t, alive)


class ConditionsTest(SimpleTestCase):
    """策略条件判定（005 修订版，回合开始前判定；极值/门派条件针对作用对象阵营，
    我方倒地条件针对行动角色己方）"""

    def setUp(self):
        self.warrior = fighter('w', speed=600, atk=1500)
        self.mage = Combatant(id='m', name='m', character_type='mage', school='须弥海',
                              max_hp=3000, phys_atk=0, mag_atk=1200, phys_def=900,
                              mag_def=400, heal=0, speed=500, hp=0, alive=False,
                              strategies=[], skills={})
        self.support = support('s', hp=5000, speed=300)
        self.side = [self.warrior, self.mage, self.support]
        self.my_side = [fighter('me', speed=500)]

    def _met(self, conditions):
        return _conditions_met(strat(conditions=conditions), 1, self.side, self.my_side)

    def test_round_condition(self):
        self.assertTrue(_conditions_met(strat(conditions=[{'type': 'round', 'value': 1}]),
                                        1, self.side, self.my_side))
        self.assertFalse(_conditions_met(strat(conditions=[{'type': 'round', 'value': 2}]),
                                         1, self.side, self.my_side))

    def test_speed_extreme_conditions(self):
        # 速度最快（战士 600）存活
        self.assertTrue(self._met([{'type': 'speed_max_alive'}]))
        self.assertFalse(self._met([{'type': 'speed_max_down'}]))

    def test_speed_extreme_flips_when_downed(self):
        """把速度最快单位打倒地后，speed_max_down 成立"""
        self.warrior.alive = False
        self.assertTrue(self._met([{'type': 'speed_max_down'}]))
        self.assertFalse(self._met([{'type': 'speed_max_alive'}]))

    def test_atk_max_alive(self):
        # 物攻最高（战士 1500）存活
        self.assertTrue(self._met([{'type': 'atk_max_alive'}]))
        self.warrior.alive = False
        self.assertFalse(self._met([{'type': 'atk_max_alive'}]))

    def test_matk_max_down(self):
        """法伤最高的单位倒地：法师（1200）已倒地 → 成立"""
        self.assertTrue(self._met([{'type': 'matk_max_down'}]))
        self.mage.alive = True
        self.assertFalse(self._met([{'type': 'matk_max_down'}]))

    def test_class_conditions(self):
        # 法师倒地：只有战士/辅助存活
        self.assertTrue(self._met([{'type': 'has_class', 'value': 'warrior'}]))
        self.assertTrue(self._met([{'type': 'has_class', 'value': 'support'}]))
        self.assertFalse(self._met([{'type': 'has_class', 'value': 'mage'}]))
        self.assertTrue(self._met([{'type': 'no_class', 'value': 'mage'}]))
        # 法师被复活后
        self.mage.alive = True
        self.mage.hp = 1000
        self.assertTrue(self._met([{'type': 'has_class', 'value': 'mage'}]))

    def test_ally_down_conditions(self):
        """我方有/无角色倒地（针对行动角色己方）"""
        self.assertTrue(self._met([{'type': 'ally_no_down'}]))
        self.assertFalse(self._met([{'type': 'ally_down'}]))
        self.my_side[0].alive = False
        self.assertTrue(self._met([{'type': 'ally_down'}]))
        self.assertFalse(self._met([{'type': 'ally_no_down'}]))

    def test_fallback_always_true(self):
        self.assertTrue(self._met([{'type': 'fallback'}]))

    def test_empty_conditions_always_true(self):
        self.assertTrue(self._met([]))

    def test_unknown_condition_false(self):
        self.assertFalse(self._met([{'type': 'unknown'}]))

    def test_multiple_conditions_and(self):
        s = strat(conditions=[{'type': 'round', 'value': 1},
                              {'type': 'speed_max_alive'}])
        self.assertTrue(_conditions_met(s, 1, self.side, self.my_side))
        self.assertFalse(_conditions_met(s, 2, self.side, self.my_side))


class EffectTest(SimpleTestCase):
    """技能结算"""

    def test_phys_damage_formula(self):
        actor = fighter('a', atk=1300)
        target = fighter('t', hp=5000, defense=700)
        eff = _apply_effect(actor, skill(), target)[0]
        self.assertEqual(eff['value'], 600)  # 1300-700
        self.assertEqual(target.hp, 4400)

    def test_phys_damage_min_value(self):
        actor = fighter('a', atk=100)
        target = fighter('t', hp=5000, defense=1000)
        eff = _apply_effect(actor, skill(), target)[0]
        self.assertEqual(eff['value'], 100)  # 100-1000 为负，按最低100
        self.assertEqual(target.hp, 4900)

    def test_phys_damage_knock_down(self):
        actor = fighter('a', atk=1300)
        target = fighter('t', hp=500, defense=700)
        eff = _apply_effect(actor, skill(), target)[0]
        self.assertEqual(eff['down'], True)
        self.assertEqual(target.hp, 0)
        self.assertFalse(target.alive)

    def test_mag_damage_formula(self):
        actor = Combatant(id='a', name='a', character_type='mage', school='须弥海',
                          max_hp=3000, phys_atk=0, mag_atk=1000, phys_def=900,
                          mag_def=400, heal=0, speed=500, strategies=[], skills={})
        target = fighter('t', hp=5000, defense=700)
        eff = _apply_effect(actor, skill('击水三千', 'mag_damage'), target)[0]
        self.assertEqual(eff['value'], 1000 - 400)  # 法攻1000-法防400
        self.assertEqual(target.hp, 4400)

    def test_heal_multiplier_and_cap(self):
        actor = support('s', heal=200)
        target = fighter('t', hp=9000, max_hp=10000)
        eff = _apply_effect(actor, skill('推气过宫', 'heal', 'ally', value_multiplier=2), target)[0]
        self.assertEqual(eff['value'], 400)  # 200*2
        self.assertEqual(target.hp, 9400)

    def test_heal_cannot_exceed_max(self):
        actor = support('s', heal=200)
        target = fighter('t', hp=9900, max_hp=10000)
        eff = _apply_effect(actor, skill('推气过宫', 'heal', 'ally', value_multiplier=2), target)[0]
        self.assertEqual(target.hp, 10000)  # 封顶
        self.assertEqual(eff['value'], 400)

    def test_heal_min_value(self):
        actor = support('s', heal=40)
        target = fighter('t', hp=5000, max_hp=10000)
        eff = _apply_effect(actor, skill('推气过宫', 'heal', 'ally', value_multiplier=1), target)[0]
        self.assertEqual(eff['value'], 100)  # 最低100

    def test_revive_restores_hp(self):
        actor = support('s', heal=300)
        target = fighter('t', hp=0, max_hp=10000)
        target.alive = False
        eff = _apply_effect(actor, skill('我佛慈悲', 'revive', 'ally', fail_if_target_alive=True), target)[0]
        self.assertEqual(eff['type'], 'revive')
        self.assertEqual(eff['value'], 300)
        self.assertTrue(target.alive)
        self.assertEqual(target.hp, 300)

    def test_revive_min_value(self):
        actor = support('s', heal=50)
        target = fighter('t', hp=0, max_hp=10000)
        target.alive = False
        _apply_effect(actor, skill('我佛慈悲', 'revive', 'ally', fail_if_target_alive=True), target)
        self.assertEqual(target.hp, 100)  # 最低100

    def test_revive_on_alive_skill_fails(self):
        """我佛慈悲对未倒地目标：技能不生效且行动状态置为已行动"""
        actor = support('s', heal=300)
        target = fighter('t', hp=8000, max_hp=10000)
        my_side = [actor, target]
        enemy_side = [fighter('e1')]
        round_log = []
        strategy = strat(target_scope='ally', skill_name='我佛慈悲')
        actor.strategies = [strategy]
        actor.skills = {'我佛慈悲': skill('我佛慈悲', 'revive', 'ally', fail_if_target_alive=True)}
        # target 存活（非倒地），复活技能应失效
        picker_strategy = StrategyDef(priority=1, target_scope='ally', skill_name='我佛慈悲',
                                      target_picker='cur_speed_max')
        _execute_strategy(actor, picker_strategy, my_side, enemy_side, random.Random(1), round_log)
        self.assertEqual(round_log[0]['failed'], True)
        self.assertEqual(target.hp, 8000)  # 血量不变


class EquipmentEffectsTest(SimpleTestCase):
    """装备特效（010）：暴击、法术连击、防御忽视"""

    def test_crit_doubles_damage(self):
        """暴击：攻击+100 参与计算，结果×2（crit_rate=1 保证触发）"""
        actor = fighter('a', atk=1300)
        actor.crit_rate = 1.0
        target = fighter('t', hp=10000, defense=700)
        eff = _apply_effect(actor, skill(), target, rng=random.Random(1))[0]
        self.assertTrue(eff['crit'])
        self.assertEqual(eff['value'], (1300 + 100 - 700) * 2)

    def test_no_crit_when_rate_zero(self):
        actor = fighter('a', atk=1300)
        target = fighter('t', hp=10000, defense=700)
        eff = _apply_effect(actor, skill(), target, rng=random.Random(1))[0]
        self.assertFalse(eff['crit'])
        self.assertEqual(eff['value'], 600)

    def test_ignore_defense(self):
        """防御忽视：始终生效，忽视对方对应防御的百分比"""
        actor = fighter('a', atk=1300)
        actor.ignore_rate = 0.5
        target = fighter('t', hp=10000, defense=700)
        eff = _apply_effect(actor, skill(), target, rng=random.Random(1))[0]
        self.assertEqual(eff['value'], 1300 - int(round(700 * 0.5)))

    def test_combo_appends_half_damage(self):
        """法术连击：法术伤害后追加 0.5 倍伤害，目标不变，可再暴击"""
        actor = Combatant(id='a', name='a', character_type='mage', school='须弥海',
                          max_hp=3000, phys_atk=0, mag_atk=1000, phys_def=900,
                          mag_def=400, heal=0, speed=500, strategies=[], skills={})
        actor.combo_rate = 1.0
        target = fighter('t', hp=10000, defense=400)
        effects = _apply_effect(actor, skill('击水三千', 'mag_damage'), target, rng=random.Random(1))
        self.assertEqual(len(effects), 2)
        main, combo = effects
        self.assertEqual(main['value'], 1000 - 400)
        self.assertTrue(combo['combo'])
        self.assertEqual(combo['value'], 300)  # 600*0.5，crit_rate=0 不再暴击
        self.assertEqual(target.hp, 10000 - 600 - 300)

    def test_crit_heal(self):
        """暴击治疗：治疗量+100 参与计算，结果×2"""
        actor = support('s', heal=200)
        actor.crit_rate = 1.0
        target = fighter('t', hp=5000, max_hp=10000)
        eff = _apply_effect(actor, skill('推气过宫', 'heal', 'ally', value_multiplier=2),
                            target, rng=random.Random(1))[0]
        self.assertTrue(eff['crit'])
        self.assertEqual(eff['value'], (200 + 100) * 2 * 2)

    def test_heal_extra_targets_hp_asc(self):
        """004：推气过宫额外目标为我方血量最低的 2 个单位"""
        heal_skill = SkillDef(name='推气过宫', effect_type='heal', target_scope='ally',
                              value_multiplier=2, extra_targets=2, extra_rule='hp_asc')
        me = support('healer', heal=200)
        low1 = fighter('low1', hp=1000, max_hp=10000, speed=600)
        low2 = fighter('low2', hp=2000, max_hp=10000, speed=500)
        high = fighter('high', hp=9000, max_hp=10000, speed=700)
        my_side = [me, low1, low2, high]
        extras = _extra_targets(heal_skill, me, my_side, [], 'ally')
        self.assertEqual([c.name for c in extras], ['low1', 'low2'])

    def test_damage_extra_targets_still_speed_desc(self):
        """伤害技能额外目标仍按速度最高（004 未改动）"""
        dmg_skill = SkillDef(name='泼天乱棍', effect_type='phys_damage', target_scope='enemy',
                             extra_targets=2, extra_rule='speed_desc')
        me = fighter('me', atk=1300)
        e1 = fighter('e1', speed=100, hp=10000)
        e2 = fighter('e2', speed=600, hp=10000)
        e3 = fighter('e3', speed=500, hp=10000)
        enemy_side = [e1, e2, e3]
        extras = _extra_targets(dmg_skill, me, [], enemy_side, 'enemy')
        self.assertEqual([c.name for c in extras], ['e2', 'e3'])


class BattleFlowTest(SimpleTestCase):
    """完整战斗流程"""

    def _team_of_fighters(self, prefix, count=5, atk=1300, defense=700, hp=10000):
        s = skill()
        return [fighter(f'{prefix}{i}', hp=hp, atk=atk, defense=defense,
                        strategies=[strat()], skills={'测试技能': s})
                for i in range(count)]

    def _team_of_idlers(self, prefix, count=5, hp=10000):
        """观望队伍：不造成任何伤害"""
        return [fighter(f'{prefix}{i}', hp=hp, atk=1, defense=999999,
                        strategies=[idle()], skills={'测试技能': skill()})
                for i in range(count)]

    def test_warriors_vs_supports_warriors_win(self):
        """战士物攻1300 vs 辅助血3500防700：伤害600，泼天乱棍每次打3目标，应取胜"""
        a = self._team_of_fighters('a')
        # 乙方：4 辅助 + 1 战士（满足赛前检查"至少一名战士或法师"）
        heal_skill = skill('推气过宫', 'heal', 'ally', value_multiplier=2)
        b = [support(f'b{i}', hp=3500, heal=200,
                     strategies=[strat(target_scope='ally', skill_name='推气过宫',
                                       target_picker='hp_min')],
                     skills={'推气过宫': heal_skill})
             for i in range(4)]
        b.append(fighter('b4', hp=10000, atk=1300, strategies=[strat()], skills={'测试技能': skill()}))
        result = run_battle(a, b, seed=7)
        self.assertEqual(result.winner, 'a')
        self.assertLessEqual(result.rounds, 10)

    def test_full_team_required_five_vs_five(self):
        a = self._team_of_fighters('a')
        b = self._team_of_fighters('b')
        self.assertEqual(len(a), 5)
        self.assertEqual(len(b), 5)

    def test_draw_after_50_rounds(self):
        """双方都打不死对方：50回合后存活数相同 → 平局"""
        a = self._team_of_fighters('a', atk=1000, defense=999999, hp=10 ** 9)
        b = self._team_of_fighters('b', atk=1000, defense=999999, hp=10 ** 9)
        result = run_battle(a, b, seed=3)
        self.assertEqual(result.winner, 'draw')
        self.assertEqual(result.rounds, 50)

    def test_all_downed_is_draw(self):
        """回合结束时双方全倒 → 平局（直接验证结算逻辑）"""
        a = [fighter('a', hp=0, max_hp=100)]
        b = [fighter('b', hp=0, max_hp=100)]
        a[0].alive = False
        b[0].alive = False
        result = _round_settlement(a, b, 1, [], {'a': [], 'b': []})
        self.assertEqual(result.winner, 'draw')

    def test_fighters_snapshot_carries_adjusted_speed(self):
        """006：战斗结果携带速度调整后的参赛角色属性快照"""
        a = self._team_of_fighters('a')
        b = self._team_of_fighters('b')
        result = run_battle(a, b, seed=1)
        self.assertIn('a', result.fighters)
        self.assertIn('b', result.fighters)
        self.assertEqual(len(result.fighters['a']), 5)
        self.assertEqual(len(result.fighters['b']), 5)
        snap = result.fighters['a'][0]
        # 快照包含完整属性字段
        for key in ('id', 'name', 'character_type', 'school', 'hp', 'max_hp',
                    'phys_atk', 'mag_atk', 'phys_def', 'mag_def', 'heal', 'speed'):
            self.assertIn(key, snap)
        # 快照速度是调整后的（可能不同于原始 500），且同队内全部唯一
        speeds_a = [c['speed'] for c in result.fighters['a']]
        self.assertEqual(len(speeds_a), len(set(speeds_a)))

    def test_fighters_snapshot_reflects_adjusted_value(self):
        """006：快照速度应为波动调整后的值（而非原始输入速度）"""
        a = [fighter(f'a{i}', speed=500, strategies=[strat()], skills={'测试技能': skill()})
             for i in range(5)]
        b = self._team_of_idlers('b')
        result = run_battle(a, b, seed=3)
        adjusted = [c['speed'] for c in result.fighters['a']]
        # 5 个相同速度 500 波动后必须互不相同（去重规则）
        self.assertEqual(len(set(adjusted)), 5)
        for s in adjusted:
            self.assertGreaterEqual(s, 470)
            self.assertLessEqual(s, 530)

    def test_revive_brings_back_ally(self):
        """乙方辅助复活我方倒地成员：验证复活事件出现（甲方输出不足以秒杀高血辅助）"""
        heal_skill = skill('推气过宫', 'heal', 'ally', value_multiplier=2)
        revive_skill = skill('我佛慈悲', 'revive', 'ally', fail_if_target_alive=True)
        # 甲方：5 个高攻战士（速度更快）
        a = [fighter(f'a{i}', hp=100000, atk=2500, speed=600,
                     strategies=[strat()], skills={'测试技能': skill()})
             for i in range(5)]
        # 乙方：4 个低血战士 + 1 个高血辅助（治疗 + 复活）
        b = [fighter(f'b{i}', hp=2000, atk=100, defense=0, speed=100,
                     strategies=[strat()], skills={'测试技能': skill()})
             for i in range(4)]
        b.append(support('healer', hp=100000, heal=500, speed=100,
                         strategies=[
                             strat(priority=1, target_scope='ally', skill_name='我佛慈悲',
                                   target_picker='cur_speed_max'),
                         ],
                         skills={'推气过宫': heal_skill, '我佛慈悲': revive_skill}))
        result = run_battle(a, b, seed=11)
        self.assertEqual(result.winner, 'a')
        revived = any(eff.get('type') == 'revive'
                      for r in result.log for ev in r['events'] for eff in ev.get('effects', []))
        self.assertTrue(revived)

    def test_priority_round_condition(self):
        """策略优先级与回合条件：第1回合用优先级2的普攻，第2回合才用优先级1的大招"""
        skill_a = skill('普攻', 'phys_damage', 'enemy', extra_targets=0)
        skill_b = skill('大招', 'phys_damage', 'enemy', extra_targets=0)
        me = fighter('hero', hp=100000, atk=99999,
                     strategies=[
                         strat(priority=1, skill_name='大招', conditions=[{'type': 'round', 'value': 2}]),
                         strat(priority=2, skill_name='普攻'),
                     ],
                     skills={'普攻': skill_a, '大招': skill_b})
        enemies = self._team_of_idlers('e', hp=10000)
        result = run_battle([me], enemies, seed=2)
        round1_skills = [e['skill'] for e in result.log[0]['events'] if e.get('skill')]
        self.assertIn('普攻', round1_skills)
        self.assertNotIn('大招', round1_skills)
        # 第2回合应使用大招
        round2_skills = [e['skill'] for e in result.log[1]['events'] if e.get('skill')]
        self.assertIn('大招', round2_skills)

    def test_conditional_skill_activation(self):
        """条件技能：敌方物攻最高的单位存活时触发处决技能"""
        skill_a = skill('普攻', 'phys_damage', 'enemy', extra_targets=0)
        skill_b = skill('处决', 'phys_damage', 'enemy', extra_targets=0)
        me = fighter('hero', hp=100000, atk=2000,
                     strategies=[
                         strat(priority=1, skill_name='处决', conditions=[{'type': 'atk_max_alive'}]),
                         strat(priority=2, skill_name='普攻'),
                     ],
                     skills={'普攻': skill_a, '处决': skill_b})
        enemies = [fighter(f'e{i}', hp=1000, defense=0, speed=100,
                           strategies=[idle()], skills={'测试技能': skill()})
                   for i in range(3)]
        result = run_battle([me], enemies, seed=8)
        self.assertEqual(result.winner, 'a')
        executed = any(e.get('skill') == '处决' for r in result.log for e in r['events'])
        self.assertTrue(executed)

    def test_strategy_not_met_stays_inactive(self):
        """策略条件不满足时角色本回合不行动（观望）。甲方1人 vs 乙方5人，50回合后按存活数裁决乙方胜"""
        me = fighter('hero', hp=100000, atk=99999,
                     strategies=[strat(priority=1, skill_name='大招',
                                       conditions=[{'type': 'round', 'value': 99}])],
                     skills={'大招': skill('大招', 'phys_damage', 'enemy', extra_targets=0)})
        enemies = self._team_of_idlers('e')
        result = run_battle([me], enemies, seed=1)
        # 双方都未出手：50回合后乙方存活5人 > 甲方1人 → 乙方胜
        self.assertEqual(result.winner, 'b')
        self.assertEqual(result.rounds, 50)
        # 无人真正使用技能（都是观望事件）
        no_skill = all(e.get('skill') is None for r in result.log for e in r['events'])
        self.assertTrue(no_skill)

    def test_extra_targets_capped_and_dedup(self):
        """泼天乱棍目标数：主目标 + 速度最高2个，去重后不超过3"""
        s = skill('泼天乱棍', 'phys_damage', 'enemy', extra_targets=2)
        actor = fighter('hero', atk=99999, speed=1,
                        strategies=[strat(skill_name='泼天乱棍')],
                        skills={'泼天乱棍': s})
        enemies = [fighter(f'e{i}', hp=100000, speed=500 - i,
                           strategies=[idle()], skills={'测试技能': skill()})
                   for i in range(5)]
        result = run_battle([actor], enemies, seed=4)
        round1_events = [e for e in result.log[0]['events'] if e.get('skill') == '泼天乱棍']
        self.assertEqual(len(round1_events), 1)
        self.assertLessEqual(len(round1_events[0]['effects']), 3)

    def test_condition_decided_at_round_start(self):
        """005：条件在回合开始前判定一次。第1回合最快敌人未倒→普攻；第2回合已倒→处决"""
        skill_norm = skill('普攻', 'phys_damage', 'enemy', extra_targets=0)
        skill_exec = skill('处决', 'phys_damage', 'enemy', extra_targets=0)
        me = fighter('hero', hp=100000, atk=2000, speed=500,
                     strategies=[
                         strat(priority=1, skill_name='处决',
                               conditions=[{'type': 'speed_max_down'}]),
                         strat(priority=2, skill_name='普攻'),
                     ],
                     skills={'普攻': skill_norm, '处决': skill_exec})
        enemies = [
            fighter('fast', hp=1000, defense=0, speed=600,
                    strategies=[idle()], skills={'测试技能': skill()}),
            fighter('slow', hp=1000, defense=0, speed=100,
                    strategies=[idle()], skills={'测试技能': skill()}),
        ]
        result = run_battle([me], enemies, seed=8)
        # 第1回合开始：最快敌人存活 → speed_max_down 不成立 → 普攻
        round1_skills = [e['skill'] for e in result.log[0]['events'] if e.get('skill')]
        self.assertEqual(round1_skills, ['普攻'])
        # 第1回合普攻击杀最快敌人；第2回合开始：最快敌人已倒 → 处决
        round2_skills = [e['skill'] for e in result.log[1]['events'] if e.get('skill')]
        self.assertEqual(round2_skills, ['处决'])
