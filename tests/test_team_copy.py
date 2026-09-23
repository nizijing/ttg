# -*- coding: utf-8 -*-
"""队伍拷贝（design/008-队伍管理.md）测试：拷贝他人/AI 队伍、角色名加「-拷贝」、
配置完整复制、队伍名唯一校验"""

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from characters.models import Character, Team


class TeamCopyTestCase(TestCase):
    """队伍拷贝：视图与数据完整性"""

    def setUp(self):
        # 数据迁移创建的 AI 队伍（系统挑战队）
        self.ai_team = Team.objects.get(name='系统挑战队')
        # 两个玩家：alice 造队伍，bob 来拷贝
        self.alice = User.objects.create_user(username='alice', password='pass12345')
        self.bob = User.objects.create_user(username='bob', password='pass12345')
        self.client.login(username='bob', password='pass12345')

    def _make_team(self, owner, name, char_name='小虎', equipment=None):
        """直接在模型层造一支 5 人同角色队伍（含 1 条策略）"""
        from characters.models import ActionStrategy, School, TeamMember
        school = School.objects.get(name='花果')
        char = Character.objects.create(
            user=owner, name=char_name, school=school,
            ti=10, mo=0, li=10, nai=10, minjie=10,
            equipment=equipment or {})
        skill = school.skills.first()
        ActionStrategy.objects.create(
            character=char, priority=1, target_scope=skill.target_scope,
            target_picker='cur_speed_max', skill=skill,
            conditions=[{'type': 'round', 'value': 1}])
        team = Team.objects.create(user=owner, name=name)
        for slot in range(5):
            TeamMember.objects.create(team=team, character=char, slot=slot)
        return team

    def _copy(self, team, name):
        return self.client.post(reverse('characters:team_copy', args=[team.pk]),
                                {'name': name})

    def test_copy_other_player_team(self):
        """拷贝他人队伍：新队伍归拷贝者，角色/属性/装备/策略全部复制，角色名加「-拷贝」"""
        equipment = {'helmet': {'gems': ['ti_gem', 'ti_gem'], 'enhance': 'attribute'}}
        source = self._make_team(self.alice, '敢死队', equipment=equipment)
        resp = self._copy(source, '我的敢死队')
        self.assertEqual(resp.status_code, 302)
        new_team = Team.objects.get(name='我的敢死队')
        self.assertEqual(new_team.user, self.bob)   # 拥有者为拷贝者
        self.assertEqual(resp.url, reverse('characters:team_detail', args=[new_team.pk]))

        # 成员按槽位完整复制
        self.assertEqual(new_team.slots.count(), 5)
        src_chars = source.members
        new_chars = new_team.members
        for s, n in zip(src_chars, new_chars):
            self.assertEqual(n.user, self.bob)
            self.assertEqual(n.name, s.name + '-拷贝')   # 角色重名处理
            self.assertEqual(n.school, s.school)
            self.assertEqual((n.ti, n.mo, n.li, n.nai, n.minjie),
                             (s.ti, s.mo, s.li, s.nai, s.minjie))
            self.assertEqual(n.equipment, s.equipment)   # 装备配置
            self.assertEqual(n.strategies.count(), s.strategies.count())
            for s1, s2 in zip(s.strategies.order_by('priority'),
                              n.strategies.order_by('priority')):
                self.assertEqual((s1.priority, s1.target_scope, s1.target_picker,
                                  s1.skill, s1.conditions),
                                 (s2.priority, s2.target_scope, s2.target_picker,
                                  s2.skill, s2.conditions))
        # 原队伍不受影响
        self.assertEqual(source.user, self.alice)
        self.assertEqual(source.members[0].name, '小虎')

    def test_copy_ai_team(self):
        """拷贝 AI 队伍（系统挑战队）"""
        before = Character.objects.filter(user=self.bob).count()
        resp = self._copy(self.ai_team, 'AI复刻')
        self.assertEqual(resp.status_code, 302)
        new_team = Team.objects.get(name='AI复刻')
        self.assertEqual(new_team.user, self.bob)
        self.assertEqual(new_team.slots.count(), self.ai_team.slots.count())
        for n in new_team.members:
            self.assertTrue(n.name.endswith('-拷贝'))
            self.assertEqual(n.user, self.bob)
        self.assertGreater(Character.objects.filter(user=self.bob).count(), before)

    def test_copy_name_conflict(self):
        """队伍名称全局唯一：拷贝到已存在的名称报错且不创建"""
        source = self._make_team(self.alice, '敢死队')
        before = Team.objects.count()
        resp = self._copy(source, '系统挑战队')   # 已存在的 AI 队伍名
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Team.objects.count(), before)   # 未创建新队伍
        messages = [str(m) for m in resp.wsgi_request._messages]
        self.assertTrue(any('不可重复' in m for m in messages))

    def test_copy_name_empty(self):
        """新队伍名称为空报错"""
        source = self._make_team(self.alice, '敢死队')
        resp = self._copy(source, '   ')
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Team.objects.filter(user=self.bob).exists())

    def test_copy_long_char_name_truncated(self):
        """原角色名 30 字符时截断再加「-拷贝」，总长不超过 30"""
        long_name = '飞' * 30
        source = self._make_team(self.alice, '长名队', char_name=long_name)
        self._copy(source, '副本队')
        new_team = Team.objects.get(name='副本队')
        for n in new_team.members:
            self.assertEqual(len(n.name), 30)
            self.assertTrue(n.name.endswith('-拷贝'))

    def test_copy_get_request_no_side_effect(self):
        """GET 请求不拷贝，直接跳回详情页"""
        source = self._make_team(self.alice, '敢死队')
        before = Team.objects.count()
        resp = self.client.get(reverse('characters:team_copy', args=[source.pk]))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse('characters:team_detail', args=[source.pk]))
        self.assertEqual(Team.objects.count(), before)

    def test_team_detail_shows_copy_form(self):
        """队伍详情页展示拷贝表单与克制入口（008/012）"""
        from characters.models import School
        source = self._make_team(self.alice, '敢死队')
        resp = self.client.get(reverse('characters:team_detail', args=[source.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, f'/characters/teams/{source.pk}/copy/')
        self.assertContains(resp, '拷贝队伍')
        self.assertContains(resp, '寻找克制队伍')

    def test_copy_requires_login(self):
        """未登录不可拷贝"""
        self.client.logout()
        source = self._make_team(self.alice, '敢死队')
        resp = self.client.post(reverse('characters:team_copy', args=[source.pk]),
                                {'name': 'x队'})
        self.assertEqual(resp.status_code, 302)
        self.assertIn('login', resp.url)
