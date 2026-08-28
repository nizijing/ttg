# -*- coding: utf-8 -*-
"""赛事积分计算测试（design/007 事件积分）"""

from django.test import SimpleTestCase

from tournaments.scoring import (MAX_GUARD_PER_BATTLE, compute_guard_points,
                                 speed_points_for, team_ever_downed)


class GuardPointsTest(SimpleTestCase):
    """守尸积分：敌方角色复活后本回合未行动则对方 +1"""

    A_IDS = {'a1', 'a2'}
    B_IDS = {'b1', 'b2'}

    def test_revived_char_not_acting_gives_opponent_point(self):
        log = [{'round': 1, 'events': [
            {'actor': 'b1', 'effects': [{'type': 'damage', 'target': 'a2', 'down': True, 'by': 'b'}]},
            {'actor': 'a1', 'effects': [{'type': 'revive', 'target': 'a2', 'by': 'a'}]},
            # a2 复活后本回合未再行动
        ]}]
        guard_a, guard_b = compute_guard_points(log, self.A_IDS, self.B_IDS)
        self.assertEqual(guard_a, 0)
        self.assertEqual(guard_b, 1)  # a 复活了角色但未行动 → b 得守尸分

    def test_revived_char_acting_gives_no_point(self):
        log = [{'round': 1, 'events': [
            {'actor': 'b1', 'effects': [{'type': 'damage', 'target': 'a2', 'down': True, 'by': 'b'}]},
            {'actor': 'a1', 'effects': [{'type': 'revive', 'target': 'a2', 'by': 'a'}]},
            {'actor': 'a2', 'effects': [{'type': 'damage', 'target': 'b1', 'by': 'a'}]},
        ]}]
        guard_a, guard_b = compute_guard_points(log, self.A_IDS, self.B_IDS)
        self.assertEqual(guard_a, 0)
        self.assertEqual(guard_b, 0)  # 复活后行动了 → 不得分

    def test_guard_capped_per_battle(self):
        # 制造 4 次有效守尸，验证单场封顶 3 点
        events = []
        for i in range(4):
            events.append({'actor': 'b1', 'effects': [
                {'type': 'damage', 'target': 'a2', 'down': True, 'by': 'b'}]})
            events.append({'actor': 'a1', 'effects': [
                {'type': 'revive', 'target': 'a2', 'by': 'a'}]})
        log = [{'round': 1, 'events': events}]
        guard_a, guard_b = compute_guard_points(log, self.A_IDS, self.B_IDS)
        self.assertEqual(guard_b, MAX_GUARD_PER_BATTLE)


class EverDownedTest(SimpleTestCase):
    """无人倒地判定"""

    def test_downed_detected(self):
        log = [{'round': 1, 'events': [
            {'actor': 'b1', 'effects': [{'type': 'damage', 'target': 'a1', 'down': True, 'by': 'b'}]},
        ]}]
        self.assertTrue(team_ever_downed(log, {'a1', 'a2'}))

    def test_not_downed(self):
        log = [{'round': 1, 'events': [
            {'actor': 'b1', 'effects': [{'type': 'damage', 'target': 'a1', 'down': False, 'by': 'b'}]},
        ]}]
        self.assertFalse(team_ever_downed(log, {'a1', 'a2'}))


class SpeedPointsTest(SimpleTestCase):
    """速战积分：仅胜利方，5 回合内 +2，10 回合内 +1"""

    def test_fast_win(self):
        self.assertEqual(speed_points_for('a', 5, 'a'), 2)
        self.assertEqual(speed_points_for('a', 1, 'a'), 2)

    def test_medium_win(self):
        self.assertEqual(speed_points_for('a', 6, 'a'), 1)
        self.assertEqual(speed_points_for('a', 10, 'a'), 1)

    def test_slow_or_not_winner(self):
        self.assertEqual(speed_points_for('a', 11, 'a'), 0)
        self.assertEqual(speed_points_for('b', 3, 'a'), 0)  # a 未获胜
        self.assertEqual(speed_points_for('draw', 3, 'a'), 0)
