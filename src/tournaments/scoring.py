# -*- coding: utf-8 -*-
"""赛事积分计算（design/007-赛事机制）。

基于战斗引擎产出的日志与快照，计算单场比赛双方的事件积分：
- 守尸积分：敌方角色复活后，该角色在本回合没有行动，则 +1（每场最多 3 点）
- 速战积分：5 回合内胜利 +2，10 回合内胜利 +1
- 无人倒地：直到比赛结束己方角色从未倒地 +1（倒地被复活不抵消）
"""

MAX_GUARD_PER_BATTLE = 3


def compute_guard_points(log, a_ids, b_ids):
    """计算守尸积分。返回 (甲方获得的守尸积分, 乙方获得的守尸积分)。

    判定：某一方（S）复活了一个角色，若该角色在本回合剩余事件中未再行动，
    则对方（非 S）获得 +1 守尸积分。"""
    guard_a = guard_b = 0
    for round_data in log:
        events = round_data.get('events', [])
        # 收集本回合所有复活事件：(事件下标, 被复活角色id, 施法方)
        revives = []
        for idx, event in enumerate(events):
            actor_id = event.get('actor')
            if actor_id in a_ids:
                caster_side = 'a'
            elif actor_id in b_ids:
                caster_side = 'b'
            else:
                continue
            for eff in event.get('effects', []):
                if eff.get('type') == 'revive':
                    revives.append((idx, eff.get('target'), caster_side))
        for idx, revived_id, caster_side in revives:
            # 被复活角色在复活之后本回合是否再行动（含观望事件）
            acted = any(e.get('actor') == revived_id for e in events[idx + 1:])
            if not acted:
                if caster_side == 'a':
                    guard_b += 1
                else:
                    guard_a += 1
    return min(guard_a, MAX_GUARD_PER_BATTLE), min(guard_b, MAX_GUARD_PER_BATTLE)


def team_ever_downed(log, side_ids):
    """判定某方在本场比赛中是否有角色曾倒地（血量被打到 0）"""
    for round_data in log:
        for event in round_data.get('events', []):
            for eff in event.get('effects', []):
                if eff.get('type') == 'damage' and eff.get('down') \
                        and eff.get('target') in side_ids:
                    return True
    return False


def speed_points_for(winner_side: str, rounds: int, side: str) -> int:
    """速战积分：仅胜利方计算，5 回合内 +2，10 回合内 +1"""
    if winner_side != side:
        return 0
    if rounds <= 5:
        return 2
    if rounds <= 10:
        return 1
    return 0
