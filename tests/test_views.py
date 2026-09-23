# -*- coding: utf-8 -*-
"""端到端集成测试：注册→登录→创建角色→配置策略→编排队伍→发起战斗→回放"""

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from battle.models import Battle
from characters.models import Character, School, Team, ActionStrategy


class FlowTestCase(TestCase):
    """完整用户流程（测试库自动执行 0002 数据迁移，内置 AI 队伍）"""

    def setUp(self):
        # 数据迁移创建的 AI 队伍
        self.ai_team = Team.objects.get(name='系统挑战队')
        self.school_huaguo = School.objects.get(name='花果')

    def _register(self, username='alice', password='pass12345'):
        """注册并自动登录"""
        return self.client.post(reverse('accounts:register'), {
            'username': username,
            'password1': password,
            'password2': password,
        })

    def _create_warrior(self, name='小虎', **points):
        """创建花果（战士）角色"""
        return self.client.post(reverse('characters:character_create'), {
            'name': name,
            'school': self.school_huaguo.pk,
            'ti': points.get('ti', 10),
            'mo': points.get('mo', 0),
            'li': points.get('li', 10),
            'nai': points.get('nai', 10),
            'minjie': points.get('minjie', 10),
        })

    def _add_strategy(self, character, priority=1, target_scope='enemy', skill=None,
                      conditions=(), target_picker='cur_speed_max', follow=False):
        return self.client.post(reverse('characters:character_detail', args=[character.pk]), {
            'action': 'add_strategy',
            'priority': priority,
            'target_scope': target_scope,
            'target_picker': target_picker,
            'skill': skill.pk if skill else character.school.skills.first().pk,
            'conditions': conditions,
        }, follow=follow)

    def _create_full_team(self, name='敢死队'):
        chars = list(Character.objects.filter(user__username='alice'))
        return self.client.post(reverse('characters:team_create'), {
            'name': name,
            'slot_0': chars[0].pk,
            'slot_1': chars[0].pk,
            'slot_2': chars[0].pk,
            'slot_3': chars[0].pk,
            'slot_4': chars[0].pk,
        })

    def test_register_and_home(self):
        resp = self._register()
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(User.objects.filter(username='alice').exists())
        # 注册后已登录，首页可访问
        resp = self.client.get(reverse('home'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '进入游戏')

    def test_home_anonymous(self):
        resp = self.client.get(reverse('home'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '注册开始游戏')

    def test_character_create_flow(self):
        self._register()
        resp = self._create_warrior()
        # 创建成功后跳转到角色详情
        self.assertEqual(resp.status_code, 302)
        char = Character.objects.get(name='小虎')
        self.assertEqual(char.allocated_points, 40)
        # 详情页展示整体属性卡片（分配后的数值：体10 → 血 3000+800=3800）
        resp = self.client.get(reverse('characters:character_detail', args=[char.pk]))
        self.assertContains(resp, '整体属性')
        self.assertContains(resp, '3800')

    def test_character_create_over_limit_rejected(self):
        self._register()
        resp = self.client.post(reverse('characters:character_create'), {
            'name': '超点',
            'school': self.school_huaguo.pk,
            'ti': 30, 'mo': 30, 'li': 0, 'nai': 0, 'minjie': 0,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '属性点总和不能超过 40')
        self.assertFalse(Character.objects.filter(name='超点').exists())

    def test_allocate_points_then_strategy(self):
        self._register()
        self._create_warrior()
        char = Character.objects.get(name='小虎')
        # 重新分配属性点（体15 其余0）
        resp = self.client.post(reverse('characters:character_detail', args=[char.pk]), {
            'action': 'allocate', 'ti': 15, 'mo': 0, 'li': 0, 'nai': 0, 'minjie': 0,
        })
        self.assertEqual(resp.status_code, 302)
        char.refresh_from_db()
        self.assertEqual(char.ti, 15)
        # 添加策略
        self._add_strategy(char)
        self.assertEqual(char.strategies.count(), 1)
        # 重复优先级被拒绝（重定向后显示错误消息）
        resp = self._add_strategy(char, priority=1, follow=True)
        self.assertContains(resp, '已存在')

    def test_strategy_edit_flow(self):
        """003：点进角色详情页可修改行动策略"""
        self._register()
        self._create_warrior()
        char = Character.objects.get(name='小虎')
        self._add_strategy(char, priority=1, target_picker='cur_speed_max',
                           conditions=('round_1',))
        strategy = char.strategies.get()
        skill = char.school.skills.first()
        # 修改：优先级、目标选择、条件
        resp = self.client.post(reverse('characters:character_detail', args=[char.pk]), {
            'action': 'edit_strategy',
            'strategy_id': strategy.pk,
            'priority': 5,
            'target_scope': 'enemy',
            'target_picker': 'atk_max',
            'skill': skill.pk,
            'conditions': ['speed_max_alive', 'fallback'],
        }, follow=True)
        self.assertContains(resp, '策略已修改')
        strategy.refresh_from_db()
        self.assertEqual(strategy.priority, 5)
        self.assertEqual(strategy.target_picker, 'atk_max')
        self.assertEqual(strategy.conditions, [{'type': 'speed_max_alive'},
                                               {'type': 'fallback'}])

    def test_strategy_edit_priority_conflict_excludes_self(self):
        """修改策略时：与其他策略优先级冲突被拒绝，改回自己的优先级则通过"""
        self._register()
        self._create_warrior()
        char = Character.objects.get(name='小虎')
        skill = char.school.skills.first()
        self._add_strategy(char, priority=1)
        self._add_strategy(char, priority=2)
        s1, s2 = list(char.strategies.order_by('priority'))
        skill_pk = skill.pk
        # 把策略2改成优先级1 → 与策略1冲突
        resp = self.client.post(reverse('characters:character_detail', args=[char.pk]), {
            'action': 'edit_strategy',
            'strategy_id': s2.pk,
            'priority': 1,
            'target_scope': 'enemy',
            'target_picker': 'cur_speed_max',
            'skill': skill_pk,
        }, follow=True)
        self.assertContains(resp, '已存在')
        # 保持自己的优先级2则通过
        resp = self.client.post(reverse('characters:character_detail', args=[char.pk]), {
            'action': 'edit_strategy',
            'strategy_id': s2.pk,
            'priority': 2,
            'target_scope': 'enemy',
            'target_picker': 'speed_min',
            'skill': skill_pk,
        }, follow=True)
        self.assertContains(resp, '策略已修改')
        s2.refresh_from_db()
        self.assertEqual(s2.target_picker, 'speed_min')

    def test_strategy_detail_shows_edit_button(self):
        """003：角色详情页展示修改按钮；?editing= 参数渲染编辑表单"""
        self._register()
        self._create_warrior()
        char = Character.objects.get(name='小虎')
        self._add_strategy(char, priority=1, conditions=('round_1',))
        strategy = char.strategies.get()
        resp = self.client.get(reverse('characters:character_detail', args=[char.pk]))
        self.assertContains(resp, '修改')
        resp = self.client.get(reverse('characters:character_detail', args=[char.pk]),
                               {'editing': strategy.pk})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'edit_strategy')
        self.assertContains(resp, '保存修改')
        self.assertContains(resp, '取消')

    def test_strategy_scope_must_match_skill(self):
        """策略作用对象必须与技能的可指定对象一致（否则会出现治疗敌方等不合理行为）"""
        self._register()
        self._create_warrior()
        char = Character.objects.get(name='小虎')
        skill = char.school.skills.first()  # 泼天乱棍，可指定对象为敌方
        resp = self.client.post(reverse('characters:character_detail', args=[char.pk]), {
            'action': 'add_strategy',
            'priority': 1,
            'target_scope': 'ally',  # 我方 → 与技能(enemy)不匹配
            'target_picker': 'cur_speed_max',
            'skill': skill.pk,
        }, follow=True)
        self.assertContains(resp, '作用对象必须与技能的可指定对象一致')
        self.assertEqual(char.strategies.count(), 0)
        # 正确的作用对象可以添加成功
        resp = self.client.post(reverse('characters:character_detail', args=[char.pk]), {
            'action': 'add_strategy',
            'priority': 1,
            'target_scope': 'enemy',
            'target_picker': 'cur_speed_max',
            'skill': skill.pk,
        }, follow=True)
        self.assertEqual(char.strategies.count(), 1)

    def test_strategy_must_be_own_school_skill(self):
        self._register()
        self._create_warrior()
        char = Character.objects.get(name='小虎')
        mage_skill = char.school.skills.first()  # 战士只有花果技能
        # 尝试提交一个不属于本门派的技能 id（化生的推气过宫）
        other_skill = School.objects.get(name='化生').skills.get(name='推气过宫')
        resp = self.client.post(reverse('characters:character_detail', args=[char.pk]), {
            'action': 'add_strategy',
            'priority': 1,
            'target_scope': 'ally',
            'skill': other_skill.pk,
        }, follow=True)
        self.assertContains(resp, '请选择本门派的技能')
        self.assertEqual(char.strategies.count(), 0)

    def test_team_create_flow(self):
        self._register()
        self._create_warrior()
        char = Character.objects.get(name='小虎')
        self._add_strategy(char)
        resp = self._create_full_team()
        self.assertEqual(resp.status_code, 302)
        team = Team.objects.get(name='敢死队')
        self.assertEqual(team.members.__len__(), 5)

    def test_battle_vs_ai_flow(self):
        """完整流程：建 5 角色（同角色可重复上场）+ 策略 → 队伍 → 挑战 AI → 回放页"""
        self._register()
        # 创建 5 个角色（速度有差异，保证战斗多样化）
        names = ['小虎', '二虎', '三虎', '四虎', '五虎']
        for n in names:
            self._create_warrior(name=n)
        chars = list(Character.objects.filter(user__username='alice'))
        for c in chars:
            self._add_strategy(c)
        # 组队（5 个不同角色）
        self.client.post(reverse('characters:team_create'), {
            'name': '五虎队',
            'slot_0': chars[0].pk, 'slot_1': chars[1].pk, 'slot_2': chars[2].pk,
            'slot_3': chars[3].pk, 'slot_4': chars[4].pk,
        })
        my_team = Team.objects.get(name='五虎队')
        # 发起战斗 vs AI
        resp = self.client.post(reverse('battle:battle_create'), {
            'team_a': my_team.pk, 'team_b': self.ai_team.pk,
        })
        self.assertEqual(resp.status_code, 302)
        battle = Battle.objects.get(owner__username='alice')
        self.assertIn(battle.result, ('a', 'b', 'draw'))
        self.assertGreater(battle.rounds, 0)
        self.assertTrue(battle.log)
        # 006：战斗记录保存了速度调整后的参赛角色属性快照
        self.assertIn('a', battle.fighters)
        self.assertIn('b', battle.fighters)
        self.assertEqual(len(battle.fighters['a']), 5)
        self.assertEqual(len(battle.fighters['b']), 5)
        # 快照速度应为调整后的值（可能与基础速度不同），且我方全部唯一
        speeds = [f['speed'] for f in battle.fighters['a']]
        self.assertEqual(len(speeds), len(set(speeds)))
        # 回放页可访问并包含日志数据与调整后的速度标记
        resp = self.client.get(reverse('battle:battle_detail', args=[battle.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'battle-log')
        self.assertContains(resp, '速度为赛前波动调整后的数值')

    def test_battle_precheck_fails_without_strategy(self):
        """角色无策略时赛前检查应拦截"""
        self._register()
        self._create_warrior()
        chars = list(Character.objects.filter(user__username='alice'))
        # 不配策略直接组队
        self.client.post(reverse('characters:team_create'), {
            'name': '无策队',
            'slot_0': chars[0].pk, 'slot_1': chars[0].pk, 'slot_2': chars[0].pk,
            'slot_3': chars[0].pk, 'slot_4': chars[0].pk,
        })
        my_team = Team.objects.get(name='无策队')
        resp = self.client.post(reverse('battle:battle_create'), {
            'team_a': my_team.pk, 'team_b': self.ai_team.pk,
        })
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '未配置行动策略')
        self.assertFalse(Battle.objects.filter(owner__username='alice').exists())


class BattleSearchTestCase(TestCase):
    """011：战斗记录搜索、结果筛选与分页；发起战斗页下拉过滤"""

    def setUp(self):
        # 数据迁移创建的 AI 队伍
        self.ai_team = Team.objects.get(name='系统挑战队')
        self.school_huaguo = School.objects.get(name='花果')
        self.client.post(reverse('accounts:register'), {
            'username': 'bob', 'password1': 'pass12345', 'password2': 'pass12345',
        })
        # 建角色 + 策略 + 满员队伍
        for n in ['甲', '乙', '丙', '丁', '戊']:
            self.client.post(reverse('characters:character_create'), {
                'name': n, 'school': self.school_huaguo.pk,
                'ti': 10, 'mo': 0, 'li': 10, 'nai': 10, 'minjie': 10,
            })
        chars = list(Character.objects.filter(user__username='bob'))
        for c in chars:
            self.client.post(reverse('characters:character_detail', args=[c.pk]), {
                'action': 'add_strategy', 'priority': 1, 'target_scope': 'enemy',
                'target_picker': 'cur_speed_max',
                'skill': c.school.skills.first().pk, 'conditions': (),
            })
        self.client.post(reverse('characters:team_create'), {
            'name': '猛虎队',
            'slot_0': chars[0].pk, 'slot_1': chars[1].pk, 'slot_2': chars[2].pk,
            'slot_3': chars[3].pk, 'slot_4': chars[4].pk,
        })
        self.my_team = Team.objects.get(name='猛虎队')

    def _create_battle(self, result):
        """直接造战斗记录（绕过引擎随机性，指定结果）"""
        return Battle.objects.create(
            owner=User.objects.get(username='bob'),
            team_a=self.my_team, team_b=self.ai_team,
            result=result, rounds=5, log=[], fighters={})

    def test_battle_list_search_by_team_name(self):
        """按队伍名搜索：命中我方或对手名字均可显示"""
        self._create_battle('a')
        resp = self.client.get(reverse('battle:battle_list'), {'q': '猛虎'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '猛虎队')
        # 对手名（系统挑战队）命中也应显示
        resp = self.client.get(reverse('battle:battle_list'), {'q': '系统挑战'})
        self.assertContains(resp, '猛虎队')
        # 无命中关键字返回空提示
        resp = self.client.get(reverse('battle:battle_list'), {'q': '不存在的队伍'})
        self.assertContains(resp, '没有符合条件的战斗记录')

    def test_battle_list_result_filter(self):
        """结果筛选：胜/负/平各自只显示对应记录"""
        self._create_battle('a')
        self._create_battle('b')
        self._create_battle('draw')
        resp = self.client.get(reverse('battle:battle_list'), {'result': 'a'})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context['battles']), 1)
        self.assertEqual(resp.context['battles'][0].result, 'a')
        # 关键字 + 结果筛选组合
        resp = self.client.get(reverse('battle:battle_list'), {'q': '猛虎', 'result': 'draw'})
        self.assertEqual(len(resp.context['battles']), 1)
        self.assertEqual(resp.context['battles'][0].result, 'draw')
        # 无效结果值不报错，等同不过滤
        resp = self.client.get(reverse('battle:battle_list'), {'result': 'x'})
        self.assertEqual(len(resp.context['battles']), 3)

    def test_battle_list_pagination(self):
        """分页：每页 50 条，第二页返回剩余记录，参数保留"""
        for _ in range(52):
            self._create_battle('a')
        resp = self.client.get(reverse('battle:battle_list'))
        self.assertEqual(len(resp.context['battles']), 50)
        self.assertEqual(resp.context['page_obj'].paginator.count, 52)
        resp = self.client.get(reverse('battle:battle_list'),
                               {'q': '猛虎', 'result': 'a', 'page': 2})
        self.assertEqual(len(resp.context['battles']), 2)
        # 分页链接保留搜索参数
        self.assertContains(resp, 'q=%E7%8C%9B%E8%99%8E')

    def test_battle_create_page_has_search_inputs(self):
        """发起战斗页含下拉过滤搜索框与过滤脚本"""
        resp = self.client.get(reverse('battle:battle_create'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'team-a-search')
        self.assertContains(resp, 'team-b-search')
        # 对手选项含 data-search 属性（队伍名 + 玩家名）
        self.assertContains(resp, 'data-search')
        self.assertContains(resp, '系统挑战队'.lower())


class BattleDeleteTestCase(TestCase):
    """011：管理员批量删除战斗记录；管理员可见全部记录与回放"""

    def setUp(self):
        # 数据迁移创建的 AI 队伍
        self.ai_team = Team.objects.get(name='系统挑战队')
        # 先创建的用户默认成为管理员（009 规则，pk 最小的真实用户）
        self.admin = User.objects.create_user(username='admin1', password='pass12345')
        self.player = User.objects.create_user(username='player1', password='pass12345')

    def _make_battle(self, owner, result='a'):
        """直接造一条战斗记录"""
        return Battle.objects.create(
            owner=owner, team_a=self.ai_team, team_b=self.ai_team,
            result=result, rounds=3, log=[], fighters={})

    def test_admin_sees_all_battles(self):
        """管理员战斗记录页显示全部玩家记录，含勾选框与删除按钮"""
        self._make_battle(self.admin)
        self._make_battle(self.player)
        self.client.login(username='admin1', password='pass12345')
        resp = self.client.get(reverse('battle:battle_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context['is_admin'])
        self.assertEqual(len(resp.context['battles']), 2)
        self.assertContains(resp, 'battle_ids')
        self.assertContains(resp, '删除勾选记录')
        self.assertContains(resp, '发起人')

    def test_player_sees_only_own_battles(self):
        """普通玩家仅见本人记录，无勾选框与删除按钮"""
        self._make_battle(self.admin)
        own = self._make_battle(self.player)
        self.client.login(username='player1', password='pass12345')
        resp = self.client.get(reverse('battle:battle_list'))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['is_admin'])
        self.assertEqual([b.pk for b in resp.context['battles']], [own.pk])
        self.assertNotContains(resp, 'battle_ids')

    def test_admin_delete_selected(self):
        """管理员勾选删除：仅删除勾选的记录"""
        keep = self._make_battle(self.admin)
        del1 = self._make_battle(self.player)
        del2 = self._make_battle(self.player, result='draw')
        self.client.login(username='admin1', password='pass12345')
        resp = self.client.post(reverse('battle:battle_delete'),
                                {'battle_ids': [str(del1.pk), str(del2.pk)]})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Battle.objects.count(), 1)
        self.assertTrue(Battle.objects.filter(pk=keep.pk).exists())

    def test_player_delete_forbidden(self):
        """普通玩家删除被拒绝（403），记录保留"""
        b = self._make_battle(self.player)
        self.client.login(username='player1', password='pass12345')
        resp = self.client.post(reverse('battle:battle_delete'),
                                {'battle_ids': [str(b.pk)]})
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(Battle.objects.filter(pk=b.pk).exists())

    def test_delete_preserves_search_filters(self):
        """删除后返回列表页时保留搜索关键字与结果筛选"""
        self._make_battle(self.player)
        self.client.login(username='admin1', password='pass12345')
        resp = self.client.post(reverse('battle:battle_delete'),
                                {'battle_ids': [], 'q': '系统挑战', 'result': 'a'})
        self.assertEqual(resp.status_code, 302)
        self.assertIn('q=', resp.url)
        self.assertIn('result=a', resp.url)

    def test_admin_can_view_others_battle_detail(self):
        """管理员可回放他人的战斗记录"""
        b = self._make_battle(self.player)
        self.client.login(username='admin1', password='pass12345')
        resp = self.client.get(reverse('battle:battle_detail', args=[b.pk]))
        self.assertEqual(resp.status_code, 200)


class PermissionTestCase(TestCase):
    """权限控制"""

    def setUp(self):
        self.alice = User.objects.create_user(username='alice', password='pass12345')
        self.bob = User.objects.create_user(username='bob', password='pass12345')
        school = School.objects.get(name='花果')
        self.alice_char = Character.objects.create(user=self.alice, name='爱丽丝的虎', school=school)

    def test_login_required_redirects(self):
        resp = self.client.get(reverse('characters:character_list'))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse('accounts:login'), resp.url)

    def test_cannot_view_other_users_character(self):
        self.client.login(username='bob', password='pass12345')
        resp = self.client.get(reverse('characters:character_detail', args=[self.alice_char.pk]))
        self.assertEqual(resp.status_code, 403)

    def test_cannot_edit_other_users_character(self):
        self.client.login(username='bob', password='pass12345')
        resp = self.client.post(reverse('characters:character_detail', args=[self.alice_char.pk]),
                                {'action': 'allocate', 'ti': 10, 'mo': 0, 'li': 0, 'nai': 0, 'minjie': 0})
        self.assertEqual(resp.status_code, 403)
        self.alice_char.refresh_from_db()
        self.assertEqual(self.alice_char.ti, 0)  # 未被修改

    def test_customer_cannot_access_admin(self):
        """普通客户访问管理员页面被拒绝（重定向到登录）"""
        self.client.login(username='alice', password='pass12345')
        resp = self.client.get(reverse('admin:index'))
        self.assertEqual(resp.status_code, 302)

    def test_staff_can_access_admin(self):
        self.alice.is_staff = True
        self.alice.is_superuser = True
        self.alice.save()
        self.client.login(username='alice', password='pass12345')
        resp = self.client.get(reverse('admin:index'))
        self.assertEqual(resp.status_code, 200)

    def test_cannot_view_other_users_battle(self):
        self.client.login(username='alice', password='pass12345')
        battle = Battle.objects.create(owner=self.alice, team_a_id=1, team_b_id=1,
                                       result='a', rounds=1, log=[])
        self.client.logout()
        self.client.login(username='bob', password='pass12345')
        resp = self.client.get(reverse('battle:battle_detail', args=[battle.pk]))
        self.assertEqual(resp.status_code, 403)
