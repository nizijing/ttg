# -*- coding: utf-8 -*-
"""队伍克制搜索（design/012-队伍克制.md）测试：
内存试战不落库、3 局两胜平局算赢、胜负记录规则、视图流程"""

import random
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from battle.engine import BattleResult
from battle.models import Battle
from characters.models import Team
from tournaments import services


def _result(winner):
    """构造一个最小战斗结果"""
    return BattleResult(winner=winner, rounds=1, log=[], fighters={})


class CounterSearchServiceTest(TestCase):
    """counter_search 服务层：用桩替换战斗结果验证胜负判定与落库规则"""

    def setUp(self):
        self.user = User.objects.create_user(username='alice', password='pass12345')
        rng = random.Random(99)
        self.target = services.generate_team(rng, combo=(3, 1, 1), reuse=False)

    def test_found_first_candidate_two_wins(self):
        """2 连胜提前结束：只打 2 局、只记录 2 场、队伍归发起人"""
        teams_before = Team.objects.count()
        with patch.object(services, 'run_battle', return_value=_result('a')):
            found, played, tried = services.counter_search(
                self.target, self.user, rng=random.Random(1), max_candidates=5)
        self.assertIsNotNone(found)
        self.assertEqual(tried, 1)
        self.assertEqual(len(played), 2)   # 2 分即停，第 3 局不打
        self.assertEqual(found.user, self.user)   # 归发起人
        self.assertTrue(found.name.startswith('克制'))
        # 只多出 1 支队伍（克制队），失败候选不落库
        self.assertEqual(Team.objects.count(), teams_before + 1)
        # 仅记录打赢的场次
        battles = Battle.objects.filter(team_a=found, team_b=self.target)
        self.assertEqual(battles.count(), 2)
        self.assertTrue(all(b.result == 'a' for b in battles))

    def test_draw_counts_as_win(self):
        """平局也算打赢：2 平即克制成功"""
        with patch.object(services, 'run_battle', return_value=_result('draw')):
            found, played, tried = services.counter_search(
                self.target, self.user, rng=random.Random(2), max_candidates=5)
        self.assertIsNotNone(found)
        self.assertEqual(len(played), 2)
        battles = Battle.objects.filter(team_a=found, team_b=self.target)
        self.assertEqual(battles.count(), 2)
        self.assertTrue(all(b.result == 'draw' for b in battles))

    def test_win_loss_win_series(self):
        """胜-负-胜系列：打满 3 局成功，只记录打赢的 2 场（输的场次不记录）"""
        results = iter([_result('a'), _result('b'), _result('a')])
        with patch.object(services, 'run_battle', side_effect=lambda *a, **k: next(results)):
            found, played, tried = services.counter_search(
                self.target, self.user, rng=random.Random(3), max_candidates=5)
        self.assertIsNotNone(found)
        self.assertEqual([r.winner for r in played], ['a', 'b', 'a'])
        battles = Battle.objects.filter(team_a=found, team_b=self.target)
        self.assertEqual(battles.count(), 2)   # 输的那场不记录
        self.assertTrue(all(b.result == 'a' for b in battles))

    def test_early_abort_after_two_losses(self):
        """2 连败提前放弃该候选（不打第 3 局）"""
        calls = []
        winners = iter(['b', 'b', 'a', 'a'])   # 第 1 支候选 2 败出局，第 2 支 2 胜成功

        def fake_battle(a, b):
            calls.append(1)
            return _result(next(winners))

        with patch.object(services, 'run_battle', side_effect=fake_battle):
            found, played, tried = services.counter_search(
                self.target, self.user, rng=random.Random(4), max_candidates=5)
        self.assertIsNotNone(found)
        self.assertEqual(tried, 2)
        self.assertEqual(len(calls), 4)   # 第 1 支 2 局 + 第 2 支 2 局

    def test_not_found_records_nothing(self):
        """全部候选失败：不落任何战斗记录，不创建任何队伍"""
        teams_before = Team.objects.count()
        battles_before = Battle.objects.count()
        with patch.object(services, 'run_battle', return_value=_result('b')):
            found, played, tried = services.counter_search(
                self.target, self.user, rng=random.Random(5), max_candidates=3)
        self.assertIsNone(found)
        self.assertEqual(tried, 3)
        self.assertEqual(played, [])
        self.assertEqual(Team.objects.count(), teams_before)
        self.assertEqual(Battle.objects.count(), battles_before)

    def test_plan_snapshots_consistent_with_materialized(self):
        """内存快照与实例化后队伍的战斗快照属性一致（保证试战=实战胜负口径）"""
        from battle.engine import team_snapshots
        rng = random.Random(42)
        lineup = ['warrior'] * 3 + ['mage'] + ['support']
        plan = [services.plan_character(rng, ct) for ct in lineup]
        snaps = services.plan_snapshots(plan)
        team = services._materialize_team(plan, self.user, '一致校验', random.Random(1))
        db_snaps = team_snapshots(team)
        # 属性集合一致（名字/ID 不同，仅比对战斗属性）
        def key(c):
            return (c.character_type, c.max_hp, c.phys_atk, c.mag_atk, c.phys_def,
                    c.mag_def, c.heal, c.speed, c.crit_rate, c.combo_rate,
                    c.ignore_rate, len(c.strategies))
        self.assertEqual(sorted(map(key, snaps)), sorted(map(key, db_snaps)))
        # 策略内容一致
        def strat_key(c):
            return sorted((s.priority, s.target_scope, s.skill_name, s.target_picker)
                          for s in c.strategies)
        self.assertEqual(sorted(map(strat_key, snaps)), sorted(map(strat_key, db_snaps)))


class CounterSearchViewTest(TestCase):
    """counter_search 视图：页面、目标预选、搜索流程"""

    def setUp(self):
        self.user = User.objects.create_user(username='alice', password='pass12345')
        self.client.login(username='alice', password='pass12345')
        self.target = services.generate_team(random.Random(7), combo=(2, 2, 1),
                                             reuse=False)

    def test_get_page(self):
        """克制页面可访问，含目标下拉与规则说明"""
        resp = self.client.get(reverse('tournaments:counter_search'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'counter-select')
        self.assertContains(resp, self.target.name)

    def test_get_with_preset_team(self):
        """从队伍详情页跳转携带 ?team=pk 时预选目标"""
        resp = self.client.get(reverse('tournaments:counter_search'),
                               {'team': self.target.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['selected_id'], str(self.target.pk))
        self.assertContains(resp, f'<option value="{self.target.pk}"')

    def test_post_found_redirects_to_team_detail(self):
        """搜索成功：跳转到克制队伍详情页，提示信息含战绩"""
        found = services.generate_team(random.Random(8), combo=(5, 0, 0),
                                       owner=self.user, reuse=False)
        played = [_result('a'), _result('a')]
        with patch.object(services, 'counter_search',
                          return_value=(found, played, 3)) as mock:
            resp = self.client.post(reverse('tournaments:counter_search'),
                                    {'team': self.target.pk})
        mock.assert_called_once()
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse('characters:team_detail', args=[found.pk]))
        messages = [str(m) for m in resp.wsgi_request._messages]
        self.assertTrue(any('克制' in m and '2 胜' in m for m in messages))

    def test_post_not_found_shows_error(self):
        """搜索失败：回到页面并提示尝试次数"""
        with patch.object(services, 'counter_search',
                          return_value=(None, [], 300)):
            resp = self.client.post(reverse('tournaments:counter_search'),
                                    {'team': self.target.pk})
        self.assertEqual(resp.status_code, 200)
        messages = [str(m) for m in resp.wsgi_request._messages]
        self.assertTrue(any('300' in m for m in messages))

    def test_post_without_team(self):
        """未选择目标队伍：提示错误"""
        resp = self.client.post(reverse('tournaments:counter_search'), {'team': ''})
        self.assertEqual(resp.status_code, 200)
        messages = [str(m) for m in resp.wsgi_request._messages]
        self.assertTrue(any('选择' in m for m in messages))

    def test_post_invalid_target_team(self):
        """目标队伍无法参赛（角色未配置策略）：提示 BattleError 信息"""
        from characters.models import ActionStrategy, Character, School, TeamMember
        school = School.objects.get(name='花果')
        char = Character.objects.create(user=self.user, name='无策略',
                                        school=school, ti=10, li=10, nai=10, minjie=10)
        team = Team.objects.create(user=self.user, name='无策略队')
        for slot in range(5):
            TeamMember.objects.create(team=team, character=char, slot=slot)
        resp = self.client.post(reverse('tournaments:counter_search'),
                                {'team': team.pk})
        self.assertEqual(resp.status_code, 200)
        messages = [str(m) for m in resp.wsgi_request._messages]
        self.assertTrue(any('无法参赛' in m for m in messages))

    def test_requires_login(self):
        """未登录跳转登录页"""
        self.client.logout()
        resp = self.client.get(reverse('tournaments:counter_search'))
        self.assertEqual(resp.status_code, 302)
        self.assertIn('login', resp.url)
