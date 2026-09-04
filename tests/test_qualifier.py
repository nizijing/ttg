# -*- coding: utf-8 -*-
"""最强队伍海选（009）测试：组合枚举、队伍生成约束、海选流程、权限"""

import random

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from tournaments import services
from tournaments.models import QualifierSearch, QualifierTeam


class ComboTest(TestCase):
    def test_all_combos_valid(self):
        combos = services.all_combos()
        self.assertEqual(len(combos), 20)  # C(7,2)-1 = 20
        for combo in combos:
            self.assertEqual(sum(combo), 5)
            self.assertGreaterEqual(combo[0] + combo[1], 1)  # 非 5 辅助
        self.assertNotIn((0, 0, 5), combos)

    def test_random_combo_valid(self):
        rng = random.Random(1)
        for _ in range(30):
            combo = services.random_combo(rng)
            self.assertEqual(sum(combo), 5)
            self.assertGreaterEqual(combo[0] + combo[1], 1)


class GenerateTeamTest(TestCase):
    """009 队伍生成约束：属性步长 5、物理不分魔、法术不分力、辅助固定策略"""

    def test_warrior_team_no_magic_points(self):
        rng = random.Random(1)
        team = services.generate_team(rng, combo=(5, 0, 0))
        members = team.members
        self.assertEqual(len(members), 5)
        for m in members:
            self.assertEqual(m.character_type, 'warrior')
            self.assertEqual(m.mo, 0)  # 物理门派不分配魔
            total = m.ti + m.mo + m.li + m.nai + m.minjie
            self.assertEqual(total, 40)
            for p in (m.ti, m.li, m.nai, m.minjie):
                self.assertEqual(p % 5, 0)  # 步长为 5

    def test_mage_team_no_power_points(self):
        rng = random.Random(2)
        team = services.generate_team(rng, combo=(0, 5, 0))
        for m in team.members:
            self.assertEqual(m.character_type, 'mage')
            self.assertEqual(m.li, 0)  # 法术门派不分配力
            self.assertEqual(m.ti + m.mo + m.nai + m.minjie, 40)

    def test_support_fixed_strategies(self):
        rng = random.Random(3)
        team = services.generate_team(rng, combo=(1, 1, 3))
        supports = [m for m in team.members if m.character_type == 'support']
        self.assertEqual(len(supports), 3)
        for s in supports:
            strategies = list(s.strategies.select_related('skill'))
            self.assertEqual(len(strategies), 2)
            cond_sets = [tuple(sorted(c.items())) for st in strategies for c in st.conditions]
            # 一条带"我方有角色倒地"，一条带"我方无角色倒地"
            self.assertIn((('type', 'ally_down'),), cond_sets)
            self.assertIn((('type', 'ally_no_down'),), cond_sets)
            # 复活策略对应复活技能
            revive_st = [st for st in strategies if st.skill.effect_type == 'revive']
            self.assertEqual(len(revive_st), 1)

    def test_not_five_supports(self):
        rng = random.Random(4)
        for _ in range(20):
            combo = services.random_combo(rng)
            self.assertLess(combo[2], 5)

    def test_support_team_no_power_points(self):
        """辅助门派不分配力（009 新增）"""
        rng = random.Random(5)
        team = services.generate_team(rng, combo=(1, 1, 3))
        supports = [m for m in team.members if m.character_type == 'support']
        self.assertEqual(len(supports), 3)
        for m in supports:
            self.assertEqual(m.li, 0)
            self.assertEqual(m.ti + m.mo + m.nai + m.minjie, 40)

    def test_team_name_reflects_combo(self):
        """海选队伍名称体现组合（009）：花=花果、须=须弥海、化=化生"""
        self.assertEqual(services.combo_name((3, 2, 0)), '花3须2')
        self.assertEqual(services.combo_name((2, 2, 1)), '花2须2化1')
        self.assertEqual(services.combo_name((5, 0, 0)), '花5')
        self.assertEqual(services.combo_name((0, 0, 4)), '化4')
        # 生成的海选队伍名称以组合名开头
        team = services.generate_team(random.Random(6), combo=(3, 2, 0),
                                      reuse=False, name_prefix='花3须2')
        self.assertTrue(team.name.startswith('花3须2'))


class QualifierFlowTest(TestCase):
    """海选流程：预热入池、迭代对战、超 5 淘汰、结束"""

    def setUp(self):
        self.admin = User.objects.create_user(username='boss', password='pass12345',
                                              is_staff=True)

    def test_run_qualifier_small(self):
        search = QualifierSearch.objects.create(host=self.admin, iterations=2)
        services.run_qualifier(search, rng=random.Random(1),
                               combos=[(3, 1, 1), (2, 2, 1)], warmup=1, run_final=False)
        search.refresh_from_db()
        self.assertEqual(search.status, QualifierSearch.Status.FINISHED)
        self.assertIsNotNone(search.finished_at)
        # 预热：2 组合 ×1 队 = 至少 2 队入池
        self.assertGreaterEqual(QualifierTeam.objects.filter(search=search).count(), 2)

    def _make_battles(self, team_a, team_b, a_wins):
        """为两支队伍制造对战记录（Battle 模型级）"""
        from battle.models import Battle
        for i in range(a_wins):
            Battle.objects.create(owner=self.admin, team_a=team_a, team_b=team_b,
                                  result='a', rounds=1, log=[], fighters={})
        for i in range(60 - a_wins):
            Battle.objects.create(owner=self.admin, team_a=team_a, team_b=team_b,
                                  result='b', rounds=1, log=[], fighters={})

    def test_pool_seeded_from_library(self):
        """009 修订：初始化优先取队伍管理中该组合"场次>50 胜率前2"的队伍入池"""
        # 准备两支同组合队伍（拥有者为管理员），高胜率队应被选入
        strong = services.generate_team(random.Random(50), combo=(5, 0, 0), reuse=False)
        weak = services.generate_team(random.Random(51), combo=(5, 0, 0), reuse=False)
        filler = services.generate_team(random.Random(52), combo=(5, 0, 0), reuse=False)
        # strong 45/60、weak 15/60，filler 不打
        self._make_battles(strong, weak, 45)
        self._make_battles(weak, filler, 15)

        search = QualifierSearch.objects.create(host=self.admin, iterations=1)
        services.run_qualifier(search, rng=random.Random(7),
                               combos=[(5, 0, 0)], warmup=1, run_final=False)
        seeded = QualifierTeam.objects.filter(search=search, combo='5-0-0')
        # 迭代可能新增入池队伍，但初始种子必须是胜率最高的 strong
        self.assertIn(strong.pk, [qt.team_id for qt in seeded])

    def test_pool_seeded_fallback_when_no_qualified(self):
        """队伍库中无"场次>50"的队伍时：随机生成补齐"""
        # 库里只有一支从未对战的队伍（场次 0，不满足条件）
        services.generate_team(random.Random(60), combo=(5, 0, 0), reuse=False)
        search = QualifierSearch.objects.create(host=self.admin, iterations=0)
        services.run_qualifier(search, rng=random.Random(8),
                               combos=[(5, 0, 0)], warmup=2, run_final=False)
        seeded = QualifierTeam.objects.filter(search=search, combo='5-0-0')
        self.assertEqual(seeded.count(), 2)  # 随机生成 2 队补齐

    def test_pool_seed_carries_library_stats(self):
        """种子队伍把队伍库战绩作为初始海选战绩带入（防止 0/0 胜率被秒淘汰）"""
        strong = services.generate_team(random.Random(70), combo=(5, 0, 0), reuse=False)
        weak = services.generate_team(random.Random(71), combo=(5, 0, 0), reuse=False)
        self._make_battles(strong, weak, 54)  # strong 54/60 = 90%，weak 6/60
        search = QualifierSearch.objects.create(host=self.admin, iterations=0)
        services.run_qualifier(search, rng=random.Random(9),
                               combos=[(5, 0, 0)], warmup=1, run_final=False)
        seed = QualifierTeam.objects.get(search=search, team=strong)
        self.assertEqual(seed.wins, 54)
        self.assertEqual(seed.losses, 6)   # 60 - 54
        self.assertEqual(seed.battles, 60)
        self.assertAlmostEqual(seed.win_rate, 90.0)

    def test_pool_seed_survives_elimination(self):
        """种子（库胜率高）在同组合超 5 淘汰时不被误淘汰：0/0 的秒淘汰 bug 回归"""
        strong = services.generate_team(random.Random(80), combo=(5, 0, 0), reuse=False)
        weak = services.generate_team(random.Random(81), combo=(5, 0, 0), reuse=False)
        self._make_battles(strong, weak, 58)  # strong 58/60 = 96.7%
        search = QualifierSearch.objects.create(host=self.admin, iterations=15)
        services.run_qualifier(search, rng=random.Random(10),
                               combos=[(5, 0, 0)], warmup=1, run_final=False)
        # 高胜率种子应存活在最终池中（若未带战绩会以 0% 立即被淘汰）
        survived = QualifierTeam.objects.filter(search=search, team=strong)
        self.assertTrue(survived.exists(),
                        '高胜率种子不应在组合内淘汰中被移除')

    def test_pool_combo_cap(self):
        """某组合超过 5 队时淘汰胜率最低者，池中该组合不超过 5"""
        search = QualifierSearch.objects.create(host=self.admin, iterations=8)
        services.run_qualifier(search, rng=random.Random(2),
                               combos=[(3, 1, 1), (2, 2, 1)], warmup=1, run_final=False)
        # 统计入池中每个组合的数量（淘汰后），应 <=5
        from collections import Counter
        combo_counts = Counter(qt.combo for qt in QualifierTeam.objects.filter(search=search))
        for key, count in combo_counts.items():
            self.assertLessEqual(count, 5)

    def test_top_by_rate_sorted(self):
        """未跑决赛时最强队伍按资格赛胜率回退排序（降序）"""
        search = QualifierSearch.objects.create(host=self.admin, iterations=3)
        services.run_qualifier(search, rng=random.Random(3),
                               combos=[(3, 1, 1), (2, 2, 1)], warmup=1, run_final=False)
        top = services.qualifier_top_by_final(search, n=10)
        rates = [q.win_rate for q in top]
        self.assertEqual(rates, sorted(rates, reverse=True))

    def test_is_qualified_modes(self):
        """晋级判定：按百分比 / 按队伍数（009 海选开始前设置）"""
        search = QualifierSearch.objects.create(host=self.admin, iterations=1,
                                                advance_mode='rate', advance_value=20)
        # 10 个对手赢 2 场 = 20% → 达标
        self.assertTrue(services._is_qualified(search, 2, 10))
        self.assertFalse(services._is_qualified(search, 1, 10))
        # 按队伍数：赢 20 场达标
        search.advance_mode = 'count'
        search.advance_value = 20
        self.assertTrue(services._is_qualified(search, 20, 30))
        self.assertFalse(services._is_qualified(search, 19, 30))
        # 无对手不晋级
        self.assertFalse(services._is_qualified(search, 0, 0))

    def test_final_grants_special_labels(self):
        """决赛：冠军ai（第1名）、精英ai（前5%）、最强ai组合（各组合分数第一）"""
        from characters.models import Team
        search = QualifierSearch.objects.create(host=self.admin, iterations=1)
        services.run_qualifier(search, rng=random.Random(4),
                               combos=[(3, 1, 1), (2, 2, 1)], warmup=1)
        search.refresh_from_db()
        self.assertEqual(search.status, QualifierSearch.Status.FINISHED)
        labeled = [t for t in Team.objects.all() if t.labels]
        all_labels = [label for t in labeled for label in t.labels]
        self.assertIn(services.LABEL_CHAMPION, all_labels)
        self.assertIn(services.LABEL_ELITE, all_labels)
        self.assertIn(services.LABEL_BEST_COMBO, all_labels)
        # 冠军唯一
        champions = [t for t in labeled if services.LABEL_CHAMPION in t.labels]
        self.assertEqual(len(champions), 1)

    def test_generate_team_reuses_duplicate(self):
        """009：已存在属性分配与策略完全一致的队伍时直接复用，不新建"""
        from characters.models import Team
        rng = random.Random(5)
        before = Team.objects.count()
        team1 = services.generate_team(rng, combo=(5, 0, 0), reuse=False)
        self.assertEqual(Team.objects.count(), before + 1)
        # 用相同种子生成同样的队伍 → 指纹一致 → 复用已有队伍
        rng2 = random.Random(5)
        team2 = services.generate_team(rng2, combo=(5, 0, 0), reuse=True)
        self.assertEqual(team2.pk, team1.pk)
        self.assertEqual(Team.objects.count(), before + 1)

    def test_team_fingerprint_detects_difference(self):
        """属性点不同的队伍指纹不同"""
        team1 = services.generate_team(random.Random(6), combo=(5, 0, 0), reuse=False)
        team2 = services.generate_team(random.Random(99), combo=(5, 0, 0), reuse=False)
        self.assertNotEqual(services.team_fingerprint(team1),
                            services.team_fingerprint(team2))


class QualifierOptimizationTest(TestCase):
    """009 优化：进化生成、分级决赛、并行对战"""

    def setUp(self):
        self.admin = User.objects.create_user(username='boss', password='pass12345',
                                              is_staff=True)

    def test_mutate_plan_keeps_constraints(self):
        """变异后仍满足约束：总分 40、步长 5、物理不分配魔、法术/辅助不分配力"""
        team = services.generate_team(random.Random(1), combo=(3, 1, 1), reuse=False)
        plan = services.plan_from_team(team)
        for seed in range(10):
            mutated = services.mutate_plan(random.Random(seed), plan)
            for ch in mutated:
                pts = ch['points']
                self.assertEqual(sum(pts.values()), 40)
                for v in pts.values():
                    self.assertEqual(v % 5, 0)
                if ch['char_type'] == 'warrior':
                    self.assertEqual(pts.get('mo', 0), 0)
                if ch['char_type'] == 'mage':
                    self.assertEqual(pts.get('li', 0), 0)
                if ch['char_type'] == 'support':
                    self.assertEqual(pts.get('li', 0), 0)

    def test_generate_mutant_returns_valid_team(self):
        """进化生成：对父队变异产生一支满员新队伍"""
        parent = services.generate_team(random.Random(2), combo=(2, 2, 1), reuse=False)
        mutant = services.generate_mutant(random.Random(3), parent)
        self.assertIsNotNone(mutant.pk)
        self.assertEqual(len(mutant.members), 5)

    def _assert_equipment_valid(self, char_type, equipment):
        """断言装备配置符合 010 规则（槽位宝石范围、门派限制、强化约束）"""
        from characters.equipment import (ATTRIBUTE_ONLY_SLOTS, EFFECTS, EQUIP_GEMS, GEMS)
        for slot, conf in (equipment or {}).items():
            self.assertIn(slot, EQUIP_GEMS)
            for gem in conf.get('gems', []):
                self.assertIn(gem, EQUIP_GEMS[slot])
                gem_class = GEMS[gem]['class']
                self.assertTrue(gem_class is None or gem_class == char_type,
                                f'宝石 {gem} 不适用于门派 {char_type}')
            if conf.get('enhance') == 'effect':
                self.assertNotIn(slot, ATTRIBUTE_ONLY_SLOTS, '衣服/武器不能特效强化')
                self.assertIn(conf.get('effect'), EFFECTS)
                self.assertIn(char_type, EFFECTS[conf['effect']]['classes'])

    def test_generated_equipment_valid(self):
        """海选生成的角色装备符合 010 规则，且 6 个槽位全部穿戴装备"""
        from characters.equipment import EQUIPMENT_SLOTS
        team = services.generate_team(random.Random(11), combo=(1, 1, 1), reuse=False)
        for c in team.members:
            self.assertEqual(set(c.equipment.keys()), set(EQUIPMENT_SLOTS),
                             '每个槽位都必须穿戴装备')
            self._assert_equipment_valid(c.character_type, c.equipment)

    def test_mutate_keeps_equipment_valid(self):
        """变异（含装备变异）后装备仍合法且槽位齐全、属性点约束不变"""
        from characters.equipment import EQUIPMENT_SLOTS
        team = services.generate_team(random.Random(12), combo=(2, 2, 1), reuse=False)
        plan = services.plan_from_team(team)
        for seed in range(20):
            mutated = services.mutate_plan(random.Random(seed), plan)
            for ch in mutated:
                self.assertEqual(sum(ch['points'].values()), 40)
                self.assertEqual(set(ch.get('equipment', {}).keys()), set(EQUIPMENT_SLOTS),
                                 '变异后每个槽位仍必须穿戴装备')
                self._assert_equipment_valid(ch['char_type'], ch.get('equipment'))

    def test_fingerprint_includes_equipment(self):
        """指纹包含装备：仅装备不同即指纹不同"""
        import copy
        plan1 = [services.plan_character(random.Random(1), 'warrior')]
        plan2 = copy.deepcopy(plan1)
        plan2[0]['equipment'] = {}  # 清空装备
        # 确保 plan1 确实有装备（种子 1 下随机生成非空）
        self.assertTrue(plan1[0]['equipment'])
        self.assertNotEqual(services.plan_fingerprint(plan1),
                            services.plan_fingerprint(plan2))

    def test_generated_team_snapshot_has_equipment_effects(self):
        """带装备的海选队伍快照含特效几率，且属性不低于基础值"""
        from battle.engine import team_snapshots
        team = services.generate_team(random.Random(13), combo=(3, 1, 1), reuse=False)
        snaps = team_snapshots(team)
        self.assertEqual(len(snaps), 5)
        for s in snaps:
            self.assertGreaterEqual(s.crit_rate, 0.0)
            self.assertGreaterEqual(s.combo_rate, 0.0)
            self.assertGreaterEqual(s.max_hp, 3000)

    def test_final_staged_battle_count(self):
        """分级决赛：3 队同组合 → 组内 3 场 + 晋级 2 队组间 1 场 = 4 场"""
        from battle.models import Battle
        from characters.models import Team
        search = QualifierSearch.objects.create(host=self.admin, iterations=1)
        teams = [services.generate_team(random.Random(10 + i), combo=(5, 0, 0), reuse=False)
                 for i in range(3)]
        for t in teams:
            QualifierTeam.objects.create(search=search, team=t, combo='5-0-0')
        before = Battle.objects.count()
        services.run_qualifier_final(search)
        self.assertEqual(Battle.objects.count() - before, 4)
        labels = [label for t in Team.objects.all() for label in t.labels]
        self.assertIn(services.LABEL_CHAMPION, labels)

    def test_final_stats_and_rank_written_back(self):
        """决赛结束后：晋级队决赛战绩（胜/平/负）与名次写回；淘汰队补名次不打决赛"""
        search = QualifierSearch.objects.create(host=self.admin, iterations=1)
        teams = [services.generate_team(random.Random(20 + i), combo=(5, 0, 0), reuse=False)
                 for i in range(3)]
        for t in teams:
            QualifierTeam.objects.create(search=search, team=t, combo='5-0-0')
        services.run_qualifier_final(search)
        qts = list(QualifierTeam.objects.filter(search=search))
        self.assertEqual(len(qts), 3)
        for qt in qts:
            self.assertIsNotNone(qt.final_rank)  # 名次全部写回
        # 晋级二阶段的队伍（名次 1..2）有决赛战绩
        finalists = [qt for qt in qts if qt.final_rank <= services.FINAL_ADVANCE_PER_COMBO]
        self.assertEqual(len(finalists), 2)
        for qt in finalists:
            total = qt.final_wins + qt.final_draws + qt.final_losses
            self.assertGreater(total, 0)
        # 淘汰队名次排在晋级队之后，无决赛战绩
        eliminated = [qt for qt in qts if qt.final_rank > services.FINAL_ADVANCE_PER_COMBO]
        for qt in eliminated:
            self.assertEqual(qt.final_wins + qt.final_draws + qt.final_losses, 0)
        # 名次为 1..3
        ranks = sorted(qt.final_rank for qt in qts)
        self.assertEqual(ranks, [1, 2, 3])
        # 第 1 名的队伍带冠军标签
        first = next(qt for qt in qts if qt.final_rank == 1)
        self.assertIn(services.LABEL_CHAMPION, first.team.labels)

    def test_top_by_final_uses_final_rank(self):
        """最强 10 队按决赛名次展示（冠军=第 1 名，与标签一致）"""
        search = QualifierSearch.objects.create(host=self.admin, iterations=1)
        teams = [services.generate_team(random.Random(30 + i), combo=(5, 0, 0), reuse=False)
                 for i in range(3)]
        for t in teams:
            QualifierTeam.objects.create(search=search, team=t, combo='5-0-0')
        services.run_qualifier_final(search)
        top = services.qualifier_top_by_final(search, n=10)
        self.assertEqual(len(top), 3)
        ranks = [q.final_rank for q in top]
        self.assertEqual(ranks, sorted(ranks))
        self.assertEqual(ranks[0], 1)
        # 冠军在第 1 位且带冠军标签
        self.assertIn(services.LABEL_CHAMPION, top[0].team.labels)

    def test_top_by_final_fallback_without_final(self):
        """未跑决赛的海选（run_final=False）：按资格赛胜率回退排序"""
        search = QualifierSearch.objects.create(host=self.admin, iterations=1)
        t1 = services.generate_team(random.Random(40), combo=(5, 0, 0), reuse=False)
        t2 = services.generate_team(random.Random(41), combo=(5, 0, 0), reuse=False)
        QualifierTeam.objects.create(search=search, team=t1, combo='5-0-0',
                                     wins=8, losses=0, battles=8)
        QualifierTeam.objects.create(search=search, team=t2, combo='5-0-0',
                                     wins=4, losses=4, battles=8)
        top = services.qualifier_top_by_final(search, n=10)
        self.assertEqual(top[0].team.pk, t1.pk)  # 胜率高在前

    def test_parallel_battles_results(self):
        """并行对战：达到并行阈值（32 场）走进程池，结果完整且强势方全胜"""
        from tests.test_engine import fighter, skill, strat

        def strong():
            return [fighter(f'a{i}', hp=100000, atk=99999, strategies=[strat()],
                            skills={'测试技能': skill()}) for i in range(5)]

        def weak():
            return [fighter(f'b{i}', hp=100, atk=1, strategies=[strat()],
                            skills={'测试技能': skill()}) for i in range(5)]

        n = services.PARALLEL_MIN_BATTLES  # 取阈值，确保走进程池路径
        pairs = [(strong(), weak()) for _ in range(n)]
        results = services.run_battles_parallel(pairs)
        self.assertEqual(len(results), n)
        self.assertTrue(all(r.winner == 'a' for r in results))


class QualifierStaleCleanupTest(TestCase):
    """僵尸 running 海选清理：服务器重启杀死线程后，遗留状态自动标记结束"""

    def setUp(self):
        self.admin = User.objects.create_user(username='boss', password='pass12345',
                                              is_staff=True)

    def test_stale_running_marked_finished(self):
        from django.utils import timezone
        from datetime import timedelta
        from battle.models import Battle
        # 无任何战斗记录的 running 海选 → 僵尸
        stale = QualifierSearch.objects.create(host=self.admin, iterations=5)
        QualifierSearch.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(hours=2))
        # 刚发起、正在跑的（有近期战斗记录）→ 保留 running
        active = QualifierSearch.objects.create(host=self.admin, iterations=5)
        team = services.generate_team(random.Random(1), combo=(5, 0, 0), reuse=False)
        QualifierTeam.objects.create(search=active, team=team, combo='5-0-0')
        Battle.objects.create(owner=self.admin, team_a=team, team_b=team,
                              result='draw', rounds=1, log=[], fighters={},
                              created_at=timezone.now())

        from tournaments.views import _start_qualifier_async
        # 只调清理逻辑（不真正起线程）：模拟一次新的海选启动触发清理
        import threading
        orig_thread = threading.Thread
        threading.Thread = lambda *a, **k: type('Fake', (), {'start': lambda self: None})()
        try:
            _start_qualifier_async(999999)  # 不存在的 pk，仅触发清理
        finally:
            threading.Thread = orig_thread

        stale.refresh_from_db()
        active.refresh_from_db()
        self.assertEqual(stale.status, QualifierSearch.Status.FINISHED)  # 僵尸被标记
        self.assertIsNotNone(stale.finished_at)
        self.assertEqual(active.status, QualifierSearch.Status.RUNNING)  # 活跃保留


class QualifierPermissionTest(TestCase):
    """009 权限：仅管理员可用，第一个真实用户默认为管理员"""

    def test_first_real_user_is_admin(self):
        # 通过注册创建第一个真实用户 → 自动成为管理员
        self.client.post(reverse('accounts:register'), {
            'username': 'firstuser', 'password1': 'pass12345', 'password2': 'pass12345'})
        first = User.objects.get(username='firstuser')
        self.assertTrue(first.is_staff)
        self.assertTrue(first.is_superuser)
        # 可访问海选页
        resp = self.client.get(reverse('tournaments:strongest_list'))
        self.assertEqual(resp.status_code, 200)

    def test_non_admin_second_user_forbidden(self):
        # 先注册第一个用户（成为管理员），再注册第二个
        self.client.post(reverse('accounts:register'), {
            'username': 'firstuser', 'password1': 'pass12345', 'password2': 'pass12345'})
        self.client.logout()
        self.client.post(reverse('accounts:register'), {
            'username': 'seconduser', 'password1': 'pass12345', 'password2': 'pass12345'})
        second = User.objects.get(username='seconduser')
        self.assertFalse(second.is_staff)
        resp = self.client.get(reverse('tournaments:strongest_list'))
        self.assertEqual(resp.status_code, 403)
