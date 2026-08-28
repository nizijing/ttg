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
        search = QualifierSearch.objects.create(host=self.admin, iterations=3)
        services.run_qualifier(search, rng=random.Random(3),
                               combos=[(3, 1, 1), (2, 2, 1)], warmup=1, run_final=False)
        top = services.qualifier_top_by_rate(search, n=10)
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
