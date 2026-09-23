# -*- coding: utf-8 -*-
"""赛事机制端到端测试（design/007）"""

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from characters.models import Character, School, Team
from tournaments.models import Tournament, TournamentEntry


class TournamentTestCase(TestCase):
    """赛事：创建、报名、锁定、开赛、排名"""

    def setUp(self):
        self.school = School.objects.get(name='花果')

    def _register(self, username, password='pass12345'):
        self.client.post(reverse('accounts:register'), {
            'username': username, 'password1': password, 'password2': password})

    def _create_team(self, username, team_name='队伍'):
        """为指定用户创建 5 名带策略的角色 + 一支满员队伍"""
        char_pks = []
        for i in range(5):
            resp = self.client.post(reverse('characters:character_create'), {
                'name': f'{username}-角色{i}', 'school': self.school.pk,
                'ti': 10, 'mo': 0, 'li': 10, 'nai': 10, 'minjie': 10})
            self.assertEqual(resp.status_code, 302)
            char = Character.objects.get(name=f'{username}-角色{i}')
            # 配置一条行动策略（赛前检查要求）
            skill = char.school.skills.first()
            self.client.post(reverse('characters:character_detail', args=[char.pk]), {
                'action': 'add_strategy', 'priority': 1, 'target_scope': skill.target_scope,
                'target_picker': 'cur_speed_max', 'skill': skill.pk})
            char_pks.append(char.pk)
        self.client.post(reverse('characters:team_create'), {
            'name': team_name,
            'slot_0': char_pks[0], 'slot_1': char_pks[1], 'slot_2': char_pks[2],
            'slot_3': char_pks[3], 'slot_4': char_pks[4]})
        return Team.objects.get(name=team_name)

    def test_create_tournament(self):
        self._register('alice')
        resp = self.client.post(reverse('tournaments:tournament_create'), {
            'name': '第一届大赛', 'total_teams': 4})
        self.assertEqual(resp.status_code, 302)
        t = Tournament.objects.get(name='第一届大赛')
        self.assertEqual(t.host.username, 'alice')
        self.assertEqual(t.total_teams, 4)
        self.assertEqual(t.status, Tournament.Status.OPEN)

    def test_create_tournament_validates(self):
        self._register('alice')
        resp = self.client.post(reverse('tournaments:tournament_create'), {
            'name': '', 'total_teams': 1})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '比赛名称不能为空')
        self.assertContains(resp, '参赛队伍数量至少为 2')
        self.assertEqual(Tournament.objects.count(), 0)

    def test_add_team_and_lock(self):
        self._register('alice')
        team = self._create_team('alice')
        self.client.post(reverse('tournaments:tournament_create'), {
            'name': '锁定赛', 'total_teams': 4})
        t = Tournament.objects.get(name='锁定赛')
        self.client.post(reverse('tournaments:tournament_add_team', args=[t.pk]),
                         {'team_id': team.pk})
        self.assertTrue(t.entry_set.filter(team=team).exists())
        # 报名后：角色属性调整被锁定
        char = team.members[0]
        self.client.login(username='alice', password='pass12345')
        resp = self.client.post(reverse('characters:character_detail', args=[char.pk]), {
            'action': 'allocate', 'ti': 40, 'mo': 0, 'li': 0, 'nai': 0, 'minjie': 0},
            follow=True)
        self.assertContains(resp, '已报名赛事')
        char.refresh_from_db()
        self.assertEqual(char.ti, 10)  # 未被修改

    def test_add_team_duplicate_rejected(self):
        self._register('alice')
        team = self._create_team('alice')
        self.client.post(reverse('tournaments:tournament_create'), {
            'name': '重复赛', 'total_teams': 2})
        t = Tournament.objects.get(name='重复赛')
        self.client.post(reverse('tournaments:tournament_add_team', args=[t.pk]),
                         {'team_id': team.pk})
        # 同一队伍再次添加被拒绝
        self.client.post(reverse('tournaments:tournament_add_team', args=[t.pk]),
                         {'team_id': team.pk}, follow=True)
        self.assertEqual(t.entry_set.count(), 1)

    def test_start_fills_ai_and_ranks(self):
        """报名不足由 AI 填充，开赛后计算排名与标签"""
        self._register('alice')
        team = self._create_team('alice')
        self.client.post(reverse('tournaments:tournament_create'), {
            'name': 'AI 填充赛', 'total_teams': 3})
        t = Tournament.objects.get(name='AI 填充赛')
        self.client.post(reverse('tournaments:tournament_add_team', args=[t.pk]),
                         {'team_id': team.pk})
        self.assertEqual(t.entry_set.count(), 1)
        # 开赛（仅举办方）
        resp = self.client.post(reverse('tournaments:tournament_start', args=[t.pk]))
        self.assertEqual(resp.status_code, 302)
        t.refresh_from_db()
        self.assertEqual(t.status, Tournament.Status.FINISHED)
        self.assertEqual(t.entry_set.count(), 3)  # AI 填充至 3 支
        ai_entries = t.entry_set.filter(is_ai=True)
        self.assertEqual(ai_entries.count(), 2)
        # 所有参赛队伍都有名次与标签
        for entry in t.entry_set.all():
            self.assertIsNotNone(entry.rank)
            self.assertTrue(entry.label.startswith('AI 填充赛-'))
            self.assertIn(entry.medal, ['gold', 'silver', 'normal'])
        # 名次覆盖 1..3
        ranks = sorted(e.rank for e in t.entry_set.all())
        self.assertEqual(ranks, [1, 2, 3])

    def test_only_host_can_start(self):
        self._register('alice')
        self.client.post(reverse('tournaments:tournament_create'), {
            'name': '权限赛', 'total_teams': 2})
        t = Tournament.objects.get(name='权限赛')
        self.assertEqual(t.host.username, 'alice')
        # 非举办方 bob 尝试开赛 → 403
        User.objects.create_user(username='bob', password='pass12345')
        self.client.login(username='bob', password='pass12345')
        resp = self.client.post(reverse('tournaments:tournament_start', args=[t.pk]))
        self.assertEqual(resp.status_code, 403)

    def test_medal_thresholds(self):
        """前10%金牌、10-50%银牌，其余普通（10 支队伍验证）"""
        self._register('alice')
        team = self._create_team('alice')
        self.client.post(reverse('tournaments:tournament_create'), {
            'name': '十队赛', 'total_teams': 10})
        t = Tournament.objects.get(name='十队赛')
        self.client.post(reverse('tournaments:tournament_add_team', args=[t.pk]),
                         {'team_id': team.pk})
        self.client.post(reverse('tournaments:tournament_start', args=[t.pk]))
        t.refresh_from_db()
        self.assertEqual(t.entry_set.count(), 10)
        medals = {e.rank: e.medal for e in t.entry_set.all()}
        self.assertEqual(medals[1], 'gold')   # 前10% → 金牌（10 队取第1名）
        self.assertEqual(medals[2], 'silver')
        self.assertEqual(medals[5], 'silver')
        self.assertEqual(medals[6], 'normal')
        self.assertEqual(medals[10], 'normal')

    def test_ai_fill_rule_half_top_half_random(self):
        """007 修订：缺 x 队时取所选赛事前 x/2 名 + 队伍库随机补足"""
        import random
        from django.utils import timezone
        from tournaments import services
        self._register('alice')
        host = User.objects.get(username='alice')
        # 源赛事（已结束，4 队带名次）
        src = Tournament.objects.create(host=host, name='源赛事', total_teams=4,
                                        status=Tournament.Status.FINISHED,
                                        finished_at=timezone.now())
        src_teams = [self._create_team(f'源用户{i}', team_name=f'源队伍{i}') for i in range(4)]
        for rank, team in enumerate(src_teams, start=1):
            TournamentEntry.objects.create(tournament=src, team=team,
                                           user=team.user, rank=rank)
        # 新赛事缺 4 队 → 前 2 名必选 + 队伍库随机补足 2 队
        t2 = Tournament.objects.create(host=host, name='新赛事', total_teams=4)
        services.fill_ai_teams(t2, source_tournament=src, rng=random.Random(1))
        filled_names = set(t2.entry_set.values_list('team__name', flat=True))
        self.assertEqual(t2.entry_set.count(), 4)
        self.assertIn('源队伍0', filled_names)  # 第 1 名（前 x/2 必选）
        self.assertIn('源队伍1', filled_names)  # 第 2 名（前 x/2 必选）

    def test_ai_vs_ai_battles_not_recorded(self):
        """007：AI 之间的战斗不做记录（涉及玩家队伍的对战正常记录）"""
        from battle.models import Battle
        self._register('alice')
        team = self._create_team('alice')
        self.client.post(reverse('tournaments:tournament_create'), {
            'name': '记录赛', 'total_teams': 3})
        t = Tournament.objects.get(name='记录赛')
        self.client.post(reverse('tournaments:tournament_add_team', args=[t.pk]),
                         {'team_id': team.pk})
        before = Battle.objects.count()
        self.client.post(reverse('tournaments:tournament_start', args=[t.pk]))
        t.refresh_from_db()
        self.assertEqual(t.status, Tournament.Status.FINISHED)
        self.assertEqual(t.entry_set.count(), 3)  # alice 1 队 + AI 填充 2 队
        # 3 队循环赛共 3 场：AI vs AI 的 1 场不记录，涉及 alice 队伍的 2 场记录
        self.assertEqual(Battle.objects.count() - before, 2)
        for b in Battle.objects.all():
            self.assertEqual(b.owner.username, 'alice')   # 记录归属举办方
            self.assertTrue(b.team_a_id == team.pk or b.team_b_id == team.pk)
        # 排名结算不受记录影响（3 队全部有名次）
        ranks = sorted(e.rank for e in t.entry_set.all())
        self.assertEqual(ranks, [1, 2, 3])
