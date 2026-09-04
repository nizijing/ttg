# -*- coding: utf-8 -*-
"""队伍管理（008）测试：全局浏览、多维筛选、AI 建队"""

from django.test import TestCase
from django.urls import reverse

from characters.models import Character, School, Team


class TeamBrowseTestCase(TestCase):
    def setUp(self):
        self.school = School.objects.get(name='花果')

    def _register(self, username, password='pass12345'):
        self.client.post(reverse('accounts:register'), {
            'username': username, 'password1': password, 'password2': password})

    def _create_team(self, name):
        pks = []
        for i in range(5):
            self.client.post(reverse('characters:character_create'), {
                'name': f'{name}-角色{i}', 'school': self.school.pk,
                'ti': 10, 'mo': 0, 'li': 10, 'nai': 10, 'minjie': 10})
            char = Character.objects.get(name=f'{name}-角色{i}')
            skill = char.school.skills.first()
            self.client.post(reverse('characters:character_detail', args=[char.pk]), {
                'action': 'add_strategy', 'priority': 1, 'target_scope': skill.target_scope,
                'target_picker': 'cur_speed_max', 'skill': skill.pk})
            pks.append(char.pk)
        self.client.post(reverse('characters:team_create'), {
            'name': name, 'slot_0': pks[0], 'slot_1': pks[1], 'slot_2': pks[2],
            'slot_3': pks[3], 'slot_4': pks[4]})
        return Team.objects.get(name=name)

    def test_browse_shows_teams_and_owners(self):
        self._register('alice')
        self._create_team('Alice战队')
        resp = self.client.get(reverse('characters:team_browse'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Alice战队')
        self.assertContains(resp, 'alice')

    def test_browse_requires_login(self):
        resp = self.client.get(reverse('characters:team_browse'))
        self.assertEqual(resp.status_code, 302)

    def test_ai_create_team_owner_is_ai(self):
        self._register('alice')
        before = Team.objects.count()
        resp = self.client.post(reverse('characters:team_create_ai'))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Team.objects.count(), before + 1)
        new_team = Team.objects.order_by('-pk').first()
        self.assertEqual(new_team.user.username, 'npc_ai')
        # 满员 5 人
        self.assertEqual(new_team.members.__len__(), 5)

    def test_filter_by_class_count(self):
        self._register('alice')
        self._create_team('五战士')  # 花果全战士
        resp = self.client.get(reverse('characters:team_browse'), {'warrior_count': '5'})
        self.assertContains(resp, '五战士')
        resp = self.client.get(reverse('characters:team_browse'), {'warrior_count': '0'})
        self.assertNotContains(resp, '五战士')

    def test_filter_by_user(self):
        self._register('alice')
        self._create_team('Alice 队')
        alice_id = Character.objects.get(name='Alice 队-角色0').user_id
        resp = self.client.get(reverse('characters:team_browse'), {'users': [str(alice_id)]})
        self.assertContains(resp, 'Alice 队')

    def test_default_limit_and_sort(self):
        self._register('alice')
        self._create_team('队伍甲')
        resp = self.client.get(reverse('characters:team_browse'))
        self.assertContains(resp, '仅展示前 50 支队伍')
        self.assertContains(resp, '胜率')

    def test_team_name_unique(self):
        """008：所有队伍名称均不可重复"""
        self._register('alice')
        self._create_team('重名测试')
        resp = self.client.post(reverse('characters:team_create'), {
            'name': '重名测试', 'slot_0': '', 'slot_1': '', 'slot_2': '',
            'slot_3': '', 'slot_4': ''})
        self.assertContains(resp, '队伍名称已存在')
        self.assertEqual(Team.objects.filter(name='重名测试').count(), 1)

    def test_view_other_player_team_readonly(self):
        """008：所有玩家可查看其他玩家的队伍配置，但不可修改（只读）"""
        self._register('alice')
        team = self._create_team('Alice战队')
        # 切换到 bob 查看 alice 的队伍
        self.client.post(reverse('accounts:logout'))
        self._register('bob')
        resp = self.client.get(reverse('characters:team_detail', args=[team.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '仅可查看，不可修改')
        self.assertContains(resp, 'alice')  # 显示拥有者
        self.assertNotContains(resp, '删除队伍')  # 无删除按钮
        self.assertNotContains(resp, '用这支队伍战斗')

    def test_owner_sees_modify_buttons(self):
        """拥有者能看到删除/战斗按钮"""
        self._register('alice')
        team = self._create_team('Alice战队')
        resp = self.client.get(reverse('characters:team_detail', args=[team.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '删除队伍')
        self.assertContains(resp, '用这支队伍战斗')
        self.assertNotContains(resp, '仅可查看，不可修改')

    def test_other_player_cannot_delete_team(self):
        """008：其他玩家不可删除他人队伍"""
        self._register('alice')
        team = self._create_team('Alice战队')
        self.client.post(reverse('accounts:logout'))
        self._register('bob')
        resp = self.client.post(reverse('characters:team_delete', args=[team.pk]))
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(Team.objects.filter(name='Alice战队').exists())

    def test_team_detail_shows_equipment_and_strategies(self):
        """008：队伍详情展示成员的装备与策略配置"""
        self._register('alice')
        team = self._create_team('Alice战队')
        resp = self.client.get(reverse('characters:team_detail', args=[team.pk]))
        self.assertContains(resp, '装备')
        self.assertContains(resp, '行动策略')
        self.assertContains(resp, '泼天乱棍')  # 花果技能

