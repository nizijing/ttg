# -*- coding: utf-8 -*-
"""赛事服务（design/007-赛事机制）：AI 填充、循环赛、积分与排名结算"""

import json
import random
from itertools import combinations

from django.db import transaction
from django.utils import timezone

from battle.engine import run_battle, team_snapshots
from battle.models import Battle
from characters.models import Character, School, Team, TeamMember

from .models import Tournament, TournamentEntry
from . import scoring

NPC_USERNAME = 'npc_ai'


def fill_ai_teams(tournament, source_tournament=None, rng=None):
    """AI 填充：补齐至参赛队伍数量。

    规则（007 修订）：缺 x 个参赛队伍时，从所选赛事（默认最新赛事）取前 x/2 名队伍，
    再从队伍库随机取 x/2 队（不重复）；仍不足时生成 AI 队伍。
    """
    rng = rng or random.Random()
    existing_team_ids = set(tournament.entry_set.values_list('team_id', flat=True))
    needed = tournament.total_teams - tournament.entry_set.count()
    if needed <= 0:
        return []

    candidates = []
    seen = set(existing_team_ids)

    # 1. 从所选赛事取前 x/2 名队伍
    top_count = needed // 2
    if source_tournament is None:
        source_tournament = (Tournament.objects.filter(status=Tournament.Status.FINISHED)
                             .exclude(pk=tournament.pk).order_by('-finished_at').first())
    if source_tournament is not None:
        ranked = (TournamentEntry.objects.filter(tournament=source_tournament)
                  .order_by('rank')[:top_count])
        for entry in ranked:
            if entry.team_id not in seen:
                candidates.append(entry.team)
                seen.add(entry.team_id)

    # 2. 队伍库中随机队伍（补齐至 x，不重复）
    pool = list(Team.objects.exclude(pk__in=seen))
    rng.shuffle(pool)
    for team in pool:
        if len(candidates) >= needed:
            break
        candidates.append(team)
        seen.add(team.pk)

    # 3. 仍不足则生成 AI 队伍
    while len(candidates) < needed:
        candidates.append(generate_ai_team(rng))

    created = []
    for team in candidates[:needed]:
        entry = TournamentEntry.objects.create(
            tournament=tournament, team=team, user=team.user, is_ai=True)
        created.append(entry)
    return created


def _get_npc_user():
    from django.contrib.auth.models import User
    user, _ = User.objects.get_or_create(username=NPC_USERNAME,
                                         defaults={'is_staff': False})
    return user


# 门派 → 角色类型
SCHOOL_BY_TYPE = {'warrior': '花果', 'mage': '须弥海', 'support': '化生'}
# 战斗策略目标选择限制（009）
PHYS_PICKERS = ['cur_speed_max', 'hp_min', 'cur_pdef_min']
MAG_PICKERS = ['cur_speed_max', 'hp_min', 'cur_mdef_min']
# 海选决赛特殊标签（009）
LABEL_CHAMPION = '冠军ai'
LABEL_ELITE = '精英ai'
LABEL_BEST_COMBO = '最强ai组合'


def _alloc_points(rng, allowed, total=40, step=5):
    """把 total 点按 step 步长随机分配到 allowed 属性上，返回 {属性: 点数}"""
    alloc = {a: 0 for a in allowed}
    for _ in range(total // step):
        alloc[rng.choice(allowed)] += step
    return alloc


# 海选生成装备时，非强制槽位选择特效强化的概率（009 + 010：装备纳入搜索空间）
EQUIPMENT_EFFECT_RATE = 0.4


def plan_slot_equipment(rng, slot, char_type):
    """随机生成单个槽位的装备配置（010 规则，必不空置）：

    - 宝石从该槽位允许且门派可用的宝石中随机选 2 颗
    - 强化方向随机：衣服/武器只能选择简易；其余槽位按概率选特效强化，
      特效从门派可用的特效中随机选
    """
    from characters.equipment import (ATTRIBUTE_ONLY_SLOTS, EFFECTS,
                                      ENHANCE_ATTRIBUTE, ENHANCE_EFFECT, EQUIP_GEMS,
                                      GEMS, GEMS_PER_EQUIPMENT)
    allowed_gems = [g for g in EQUIP_GEMS[slot]
                    if GEMS[g]['class'] is None or GEMS[g]['class'] == char_type]
    gems = [rng.choice(allowed_gems) for _ in range(GEMS_PER_EQUIPMENT)]
    config = {'gems': gems}
    if slot not in ATTRIBUTE_ONLY_SLOTS and rng.random() < EQUIPMENT_EFFECT_RATE:
        effects = [k for k, info in EFFECTS.items() if char_type in info['classes']]
        if effects:
            config['enhance'] = ENHANCE_EFFECT
            config['effect'] = rng.choice(effects)
        else:
            config['enhance'] = ENHANCE_ATTRIBUTE
    elif rng.random() < 0.5:
        config['enhance'] = ENHANCE_ATTRIBUTE
    return config


def plan_equipment(rng, char_type):
    """随机生成一个角色的装备配置：6 个槽位全部穿戴装备（010）"""
    from characters.equipment import EQUIPMENT_SLOTS
    return {slot: plan_slot_equipment(rng, slot, char_type) for slot in EQUIPMENT_SLOTS}


def _equipment_signature(equipment):
    """装备配置签名（指纹用）；None 归一化为空串，避免排序时类型比较错误"""
    return tuple(sorted(
        (slot, tuple(conf.get('gems', [])), conf.get('enhance') or '', conf.get('effect') or '')
        for slot, conf in (equipment or {}).items()))


def plan_character(rng, char_type):
    """生成单个角色计划：属性点分配 + 行动策略设置 + 装备配置（009/010 约束）"""
    if char_type == 'warrior':
        points = _alloc_points(rng, ['ti', 'li', 'nai', 'minjie'])
        strategies = [('phys_damage', rng.choice(PHYS_PICKERS), [])]
    elif char_type == 'mage':
        points = _alloc_points(rng, ['ti', 'mo', 'nai', 'minjie'])
        strategies = [('mag_damage', rng.choice(MAG_PICKERS), [])]
    else:
        # 辅助固定：有人倒地时复活，无人倒地时回复；辅助不分配力（009）
        points = _alloc_points(rng, ['ti', 'mo', 'nai', 'minjie'])
        strategies = [('revive', 'cur_speed_max', [{'type': 'ally_down'}]),
                      ('heal', 'hp_min', [{'type': 'ally_no_down'}])]
    return {'char_type': char_type, 'points': points, 'strategies': strategies,
            'equipment': plan_equipment(rng, char_type)}


def _strategy_signature(picker, conditions):
    """策略签名（目标选择 + 条件序列化）"""
    return (picker, json.dumps(conditions or [], sort_keys=True, ensure_ascii=False))


def plan_fingerprint(plan):
    """队伍计划指纹（009 去重）：角色类型 + 属性点 + 策略设置 + 装备配置，排序后与槽位顺序无关"""
    fp = []
    for ch in plan:
        strat_sig = tuple(sorted(
            (eff, *_strategy_signature(p, c)) for eff, p, c in ch['strategies']))
        p = ch['points']
        fp.append((ch['char_type'], p.get('ti', 0), p.get('mo', 0), p.get('li', 0),
                   p.get('nai', 0), p.get('minjie', 0), strat_sig,
                   _equipment_signature(ch.get('equipment'))))
    return tuple(sorted(fp))


def team_fingerprint(team):
    """已有队伍的指纹（与 plan_fingerprint 同构）"""
    fp = []
    for c in team.members:
        strat_sig = tuple(sorted(
            (s.skill.effect_type, *_strategy_signature(s.target_picker, s.conditions))
            for s in c.strategies.all()))
        fp.append((c.character_type, c.ti, c.mo, c.li, c.nai, c.minjie, strat_sig,
                   _equipment_signature(c.equipment)))
    return tuple(sorted(fp))


def find_duplicate_team(fingerprint):
    """在队伍库中查找指纹一致（角色属性分配与战斗策略均相同）的队伍（009）"""
    teams = Team.objects.prefetch_related('slots__character__school',
                                          'slots__character__strategies__skill')
    for team in teams:
        if team_fingerprint(team) == fingerprint:
            return team
    return None


def _unique_team_name(rng, prefix):
    """生成不重复的队伍名（008：所有队伍名称均不可重复）"""
    while True:
        name = f'{prefix}-{rng.randint(1000, 99999)}'
        if not Team.objects.filter(name=name).exists():
            return name


def _materialize_team(plan, owner, name_prefix, rng):
    """实例化队伍计划：创建 Team + 角色（含装备）+ 行动策略"""
    from characters.models import ActionStrategy
    schools = {s.name: s for s in School.objects.all()}
    name = _unique_team_name(rng, name_prefix)
    team = Team.objects.create(user=owner, name=name)
    with transaction.atomic():
        for slot, ch in enumerate(plan):
            school = schools[SCHOOL_BY_TYPE[ch['char_type']]]
            char = Character.objects.create(
                user=owner, name=f'{name}-{slot}', school=school,
                ti=ch['points'].get('ti', 0), mo=ch['points'].get('mo', 0),
                li=ch['points'].get('li', 0), nai=ch['points'].get('nai', 0),
                minjie=ch['points'].get('minjie', 0),
                equipment=ch.get('equipment', {}))
            for priority, (effect_type, picker, conditions) in enumerate(ch['strategies'], start=1):
                skill = next(s for s in school.skills.all() if s.effect_type == effect_type)
                ActionStrategy.objects.create(
                    character=char, priority=priority, target_scope=skill.target_scope,
                    target_picker=picker, skill=skill, conditions=conditions)
            TeamMember.objects.create(team=team, character=char, slot=slot)
    return team


def generate_team(rng, combo=None, owner=None, name_prefix='AI 队伍', reuse=True):
    """按阵容组合生成一支队伍（009：先查重，已有相同配置的队伍直接复用）。

    combo：(warrior, mage, support) 数量，合计 5 且战士+法师≥1；为 None 时随机一个合法组合。
    """
    npc = owner or _get_npc_user()
    if combo is None:
        combo = random_combo(rng)
    warrior_n, mage_n, support_n = combo
    lineup = (['warrior'] * warrior_n + ['mage'] * mage_n + ['support'] * support_n)
    rng.shuffle(lineup)
    plan = [plan_character(rng, ct) for ct in lineup]
    if reuse:
        existing = find_duplicate_team(plan_fingerprint(plan))
        if existing is not None:
            return existing
    return _materialize_team(plan, npc, name_prefix, rng)


def random_combo(rng):
    """随机一个合法阵容组合（合计 5 且非 5 辅助）"""
    while True:
        warrior_n = rng.randint(0, 5)
        mage_n = rng.randint(0, 5 - warrior_n)
        support_n = 5 - warrior_n - mage_n
        if warrior_n + mage_n >= 1:
            return (warrior_n, mage_n, support_n)


def generate_ai_team(rng):
    """008：AI 创建队伍（随机阵容，拥有者为 AI）"""
    return generate_team(rng)


def run_tournament(tournament, rng=None):
    """开赛：补齐队伍后全部两两对战，计算积分与排名。赛事期间不允许变更队伍。
    AI 之间的对战不做记录（007），仅参与积分与排名计算。"""
    if tournament.status == Tournament.Status.FINISHED:
        return
    rng = rng or random.Random()
    with transaction.atomic():
        fill_ai_teams(tournament, rng=rng)
        entries = list(tournament.entry_set.select_related('team').all())

        # 每个参赛队伍的累计统计
        stats = {e.id: {'wins': 0, 'draws': 0, 'losses': 0,
                        'guard': 0, 'speed': 0, 'ever_downed': False}
                 for e in entries}

        for e1, e2 in combinations(entries, 2):
            result = run_battle(team_snapshots(e1.team), team_snapshots(e2.team))
            # AI 之间的战斗不做记录（007：双方均为 AI 填充的参赛队）
            if not (e1.is_ai and e2.is_ai):
                Battle.objects.create(
                    owner=tournament.host, team_a=e1.team, team_b=e2.team,
                    result=result.winner, rounds=result.rounds,
                    log=result.log, fighters=result.fighters)
            a_ids = {f['id'] for f in result.fighters.get('a', [])}
            b_ids = {f['id'] for f in result.fighters.get('b', [])}

            s1, s2 = stats[e1.id], stats[e2.id]
            # 胜负
            if result.winner == 'a':
                s1['wins'] += 1
                s2['losses'] += 1
            elif result.winner == 'b':
                s2['wins'] += 1
                s1['losses'] += 1
            else:
                s1['draws'] += 1
                s2['draws'] += 1
            # 速战积分（仅胜利方）
            s1['speed'] += scoring.speed_points_for(result.winner, result.rounds, 'a')
            s2['speed'] += scoring.speed_points_for(result.winner, result.rounds, 'b')
            # 守尸积分
            guard_a, guard_b = scoring.compute_guard_points(result.log, a_ids, b_ids)
            s1['guard'] += guard_a
            s2['guard'] += guard_b
            # 无人倒地：任一场比赛中曾倒地则失去资格
            if scoring.team_ever_downed(result.log, a_ids):
                s1['ever_downed'] = True
            if scoring.team_ever_downed(result.log, b_ids):
                s2['ever_downed'] = True

        # 写回积分
        for entry in entries:
            s = stats[entry.id]
            entry.wins, entry.draws, entry.losses = s['wins'], s['draws'], s['losses']
            entry.guard_points = s['guard']
            entry.speed_points = s['speed']
            entry.nodown_points = 0 if s['ever_downed'] else 1
            entry.save()

        _assign_rankings(tournament, entries)
        tournament.status = Tournament.Status.FINISHED
        tournament.finished_at = timezone.now()
        tournament.save()


def _assign_rankings(tournament, entries):
    """按胜负总分（胜利*2+平局）降序排名，并列时比事件积分；授予奖牌与标签"""
    total = len(entries)
    ordered = sorted(entries, key=lambda e: (-e.win_score, -e.event_points, -e.wins))
    for rank, entry in enumerate(ordered, start=1):
        entry.rank = rank
        if rank <= max(1, int(total * 0.10)):
            entry.medal = TournamentEntry.Medal.GOLD
        elif rank <= int(total * 0.50):
            entry.medal = TournamentEntry.Medal.SILVER
        else:
            entry.medal = TournamentEntry.Medal.NORMAL
        entry.label = f'{tournament.name}-{rank}/{total}'
        entry.save()


# ---------------------------------------------------------------------------
# 最强队伍海选（009）
# ---------------------------------------------------------------------------

MAX_PER_COMBO = 5        # 每种组合最多保留 5 队
WARMUP_PER_COMBO = 2     # 池为空时每种组合先随机生成 2 队
EXPLORE_RATE = 0.5       # 迭代阶段"纯随机探索"的概率，其余为"池内强队变异（进化）"
FINAL_ADVANCE_PER_COMBO = 2   # 决赛第一阶段每组晋级队伍数
# 并行阈值：单场对战很快（约 1ms），进程池启动约数百毫秒，只有大批量（如组间决赛
# 可达数百场）并行才划算；小批量（组内几场）保持串行以免得不偿失
PARALLEL_MIN_BATTLES = 32

# 各类型可分配的属性（物理不分配魔、法术不分配力、辅助不分配力，009）
MUTATE_ATTRS_BY_TYPE = {
    'warrior': ['ti', 'li', 'nai', 'minjie'],
    'mage': ['ti', 'mo', 'nai', 'minjie'],
    'support': ['ti', 'mo', 'nai', 'minjie'],
}


def combo_name(combo):
    """阵容组合的可读名称（009）：花=花果、须=须弥海、化=化生，0 个的门派省略。
    例如 (3,2,0) → 花3须2，(2,2,1) → 花2须2化1。"""
    warrior_n, mage_n, support_n = combo
    parts = []
    if warrior_n:
        parts.append(f'花{warrior_n}')
    if mage_n:
        parts.append(f'须{mage_n}')
    if support_n:
        parts.append(f'化{support_n}')
    return ''.join(parts)


def run_battles_parallel(pairs):
    """并行运行一批对战（CPU 密集，多进程）；场数过少或进程池失败时串行回退"""
    from battle.engine import battle_worker
    if len(pairs) < PARALLEL_MIN_BATTLES:
        return [battle_worker(p) for p in pairs]
    try:
        from concurrent.futures import ProcessPoolExecutor
        with ProcessPoolExecutor() as ex:
            return list(ex.map(battle_worker, pairs))
    except Exception:  # noqa: BLE001（并行失败时回退串行，保证可用）
        return [battle_worker(p) for p in pairs]


def _round_robin(qts):
    """循环赛（并行执行，009：战斗不做记录），返回战绩 {qt.id: {wins, draws, losses}}"""
    pairs_qt = list(combinations(qts, 2))
    pairs = [(team_snapshots(q1.team), team_snapshots(q2.team)) for q1, q2 in pairs_qt]
    results = run_battles_parallel(pairs)
    stats = {qt.id: {'wins': 0, 'draws': 0, 'losses': 0} for qt in qts}
    for (qt1, qt2), result in zip(pairs_qt, results):
        s1, s2 = stats[qt1.id], stats[qt2.id]
        if result.winner == 'a':
            s1['wins'] += 1
            s2['losses'] += 1
        elif result.winner == 'b':
            s2['wins'] += 1
            s1['losses'] += 1
        else:
            s1['draws'] += 1
            s2['draws'] += 1
    return stats


def plan_from_team(team):
    """从已有队伍反推队伍计划（供进化变异，含装备配置）"""
    plan = []
    for c in team.members:
        strategies = []
        for s in c.strategies.select_related('skill').order_by('priority'):
            strategies.append((s.skill.effect_type, s.target_picker, list(s.conditions or [])))
        plan.append({
            'char_type': c.character_type,
            'points': {'ti': c.ti, 'mo': c.mo, 'li': c.li, 'nai': c.nai, 'minjie': c.minjie},
            'strategies': strategies,
            'equipment': dict(c.equipment or {}),
        })
    return plan


def mutate_plan(rng, plan):
    """变异队伍计划：属性点移动一个步长（5 点）、战士/法师更换策略目标选择，
    或重新生成某个槽位的装备配置（009/010，槽位必不空置）。

    遵守 009 约束：物理不分配魔、法术不分配力、步长 5、辅助策略固定不变。
    """
    import copy
    from characters.equipment import EQUIPMENT_SLOTS
    new_plan = copy.deepcopy(plan)
    ch = new_plan[rng.randrange(len(new_plan))]
    allowed = MUTATE_ATTRS_BY_TYPE[ch['char_type']]
    mutable_pickers = None
    if ch['char_type'] == 'warrior':
        mutable_pickers = PHYS_PICKERS
    elif ch['char_type'] == 'mage':
        mutable_pickers = MAG_PICKERS

    modes = ['points', 'equipment']
    if mutable_pickers:
        modes.append('picker')
    mode = rng.choice(modes)
    if mode == 'points':
        # 从有富余的属性移动 5 点到另一属性
        sources = [a for a in allowed if ch['points'].get(a, 0) >= 5]
        if sources:
            src = rng.choice(sources)
            dsts = [a for a in allowed if a != src]
            if dsts:
                dst = rng.choice(dsts)
                ch['points'][src] -= 5
                ch['points'][dst] = ch['points'].get(dst, 0) + 5
    elif mode == 'picker':
        eff, picker, cond = ch['strategies'][0]
        candidates = [p for p in mutable_pickers if p != picker]
        if candidates:
            ch['strategies'][0] = (eff, rng.choice(candidates), cond)
    else:  # equipment：重新生成一个槽位的装备（所有槽位必须穿戴装备）
        slot = rng.choice(EQUIPMENT_SLOTS)
        ch.setdefault('equipment', {})[slot] = plan_slot_equipment(rng, slot, ch['char_type'])
    return new_plan


def generate_mutant(rng, parent_team, owner=None, name_prefix='海选'):
    """进化生成（009 优化）：对父队伍计划做变异产生新队伍；指纹一致时复用已有队伍"""
    npc = owner or _get_npc_user()
    plan = mutate_plan(rng, plan_from_team(parent_team))
    existing = find_duplicate_team(plan_fingerprint(plan))
    if existing is not None:
        return existing
    return _materialize_team(plan, npc, name_prefix, rng)


def all_combos():
    """全部合法阵容组合（战士+法师+辅助=5，且非 5 辅助）"""
    combos = []
    for warrior_n in range(0, 6):
        for mage_n in range(0, 6 - warrior_n):
            support_n = 5 - warrior_n - mage_n
            if warrior_n + mage_n >= 1:
                combos.append((warrior_n, mage_n, support_n))
    return combos


def combo_key(combo):
    return '-'.join(str(x) for x in combo)


def _is_qualified(search, wins, opponent_count, advance_mode=None, advance_value=None):
    """晋级判定（009）：按百分比（战胜 ≥ value%）或按队伍数（战胜 ≥ value 队）"""
    from .models import QualifierSearch
    mode = advance_mode or search.advance_mode
    value = advance_value if advance_value is not None else search.advance_value
    if opponent_count == 0:
        return False
    if mode == QualifierSearch.AdvanceMode.COUNT:
        return wins >= value
    return wins / opponent_count >= value / 100


# 海选池初始化：从队伍管理中取"战斗次数超过该值"的队伍（009）
POOL_SEED_MIN_BATTLES = 50


def _team_battle_stats():
    """统计队伍库中各队伍的胜场与场次，返回 {team_id: (wins, played)}"""
    from collections import defaultdict
    wins = defaultdict(int)
    played = defaultdict(int)
    for b in Battle.objects.values('team_a_id', 'team_b_id', 'result'):
        played[b['team_a_id']] += 1
        played[b['team_b_id']] += 1
        if b['result'] == 'a':
            wins[b['team_a_id']] += 1
        elif b['result'] == 'b':
            wins[b['team_b_id']] += 1
    return wins, played


def _seed_pool_from_library(search, combos, warmup, owner, rng):
    """海选池初始化（009 修订）：优先从队伍管理中取"战斗次数 > 50 且胜率前 2"
    的各组合队伍直接入池；队伍库无队伍或不满足条件的组合，随机生成补齐至 warmup 队。

    返回 pool：combo_key -> [QualifierTeam]
    """
    from .models import QualifierTeam
    from characters.models import Team

    # 预聚合队伍库战绩
    wins, played = _team_battle_stats()
    # 按组合收集"场次>50"的队伍，按胜率降序
    by_combo_teams = {}
    for team in Team.objects.prefetch_related('slots__character__school'):
        members = team.members
        if len(members) != 5:
            continue
        class_counts = {
            'warrior': sum(1 for m in members if m.character_type == 'warrior'),
            'mage': sum(1 for m in members if m.character_type == 'mage'),
            'support': sum(1 for m in members if m.character_type == 'support'),
        }
        key = f"{class_counts['warrior']}-{class_counts['mage']}-{class_counts['support']}"
        total = played.get(team.pk, 0)
        if total > POOL_SEED_MIN_BATTLES:
            rate = wins.get(team.pk, 0) / total
            by_combo_teams.setdefault(key, []).append((rate, team))

    pool = {}
    for combo in combos:
        key = combo_key(combo)
        pool[key] = []
        # 优先取队伍库中该组合胜率前 2 的队伍
        candidates = sorted(by_combo_teams.get(key, []),
                            key=lambda x: -x[0])[:warmup]
        for _, team in candidates:
            # 种子队伍把队伍库战绩作为初始海选战绩带入（否则 0/0 场胜率为 0%，
            # 组合超 5 淘汰时会被立即误淘汰，"从队伍库选强队"等于白选）
            team_played = played.get(team.pk, 0)
            team_wins = wins.get(team.pk, 0)
            pool[key].append(QualifierTeam.objects.create(
                search=search, team=team, combo=key,
                wins=team_wins, losses=team_played - team_wins,
                battles=team_played))
        # 队伍库没有或不满足条件 → 随机生成补齐
        while len(pool[key]) < warmup:
            team = generate_team(rng, combo=combo, owner=owner,
                                 name_prefix=combo_name(combo))
            pool[key].append(QualifierTeam.objects.create(
                search=search, team=team, combo=key))
    return pool


def run_qualifier(search, rng=None, combos=None, warmup=WARMUP_PER_COMBO,
                  advance_mode=None, advance_value=None, run_final=True):
    """最强队伍海选（009 + 优化）：

    1. 海选池初始化（009 修订）：优先从队伍管理中取每种组合"战斗次数 > 50
       且胜率前 2"的队伍入池；没有队伍或不满足条件的组合随机生成 warmup 队补齐
    2. 每次迭代按 EXPLORE_RATE 概率二选一：
       - 探索：随机生成一支新队伍
       - 进化：从池内强队中选父队，变异产生新队伍（继承强配置，定向搜索）
       新队伍与池中"非同组合"的队伍各战一场（并行，战斗不做记录）；
       战胜达到晋级阈值（百分比或队伍数，海选开始前设置）则加入该组合队列；
       某组合超过 5 队则淘汰胜率最低者
    3. 全部遍历结束后，池内队伍进行分级决赛并授予特殊标签（run_final）

    combos / warmup / advance_mode / advance_value 可调，便于测试。
    """
    from .models import QualifierTeam
    rng = rng or random.Random()
    owner = _get_npc_user()
    if combos is None:
        combos = all_combos()

    # 池：combo_key -> [QualifierTeam]
    pool = _seed_pool_from_library(search, combos, warmup, owner, rng)

    # 2. 迭代（探索 + 进化）
    for _ in range(search.iterations):
        all_pool_qts = [qt for lst in pool.values() for qt in lst]
        if all_pool_qts and rng.random() >= EXPLORE_RATE:
            # 进化：池内胜率前 5 的强队中随机选父队，变异产生新队伍
            strongest = sorted(all_pool_qts, key=lambda q: q.win_rate, reverse=True)[:5]
            parent_qt = rng.choice(strongest)
            parent_combo = tuple(int(x) for x in parent_qt.combo.split('-'))
            team = generate_mutant(rng, parent_qt.team, owner=owner,
                                   name_prefix=combo_name(parent_combo))
            key = parent_qt.combo
        else:
            # 探索：随机组合、随机生成
            combo = combos[rng.randrange(len(combos))]
            key = combo_key(combo)
            team = generate_team(rng, combo=combo, owner=owner, name_prefix=combo_name(combo))
        # 池中已存在同指纹队伍（复用）→ 不重复加入
        if any(qt.team_id == team.pk for lst in pool.values() for qt in lst):
            continue
        # 对手：池中所有非同组合的队伍，并行对战（009：战斗不做记录）
        opponents = [qt for k, lst in pool.items() if k != key for qt in lst]
        if not opponents:
            continue
        pairs = [(team_snapshots(team), team_snapshots(opp.team)) for opp in opponents]
        results = run_battles_parallel(pairs)
        wins = 0
        for opp, result in zip(opponents, results):
            # 双方战绩累计
            opp.battles += 1
            if result.winner == 'a':
                wins += 1
                opp.losses += 1
            elif result.winner == 'b':
                opp.wins += 1
            opp.save()

        if _is_qualified(search, wins, len(opponents), advance_mode, advance_value):
            qt = QualifierTeam.objects.create(
                search=search, team=team, combo=key,
                wins=wins, losses=len(opponents) - wins, battles=len(opponents))
            pool[key].append(qt)
            # 组合超过 5 队 → 淘汰胜率最低者
            if len(pool[key]) > MAX_PER_COMBO:
                pool[key].sort(key=lambda x: x.win_rate)
                pool[key][0].delete()
                pool[key] = pool[key][1:]
        # 未入池的队伍不参与后续（队伍已在队伍库，可被复用）

    # 3. 结束：分级决赛 + 特殊标签
    if run_final:
        run_qualifier_final(search)
    search.status = search.Status.FINISHED
    search.finished_at = timezone.now()
    search.save()


def _add_team_label(team, label):
    """给队伍追加标签（去重）"""
    labels = list(team.labels or [])
    if label not in labels:
        labels.append(label)
        team.labels = labels
        team.save(update_fields=['labels'])


def run_qualifier_final(search, advance_per_combo=FINAL_ADVANCE_PER_COMBO):
    """海选决赛（009，分级优化）：

    - 第一阶段（组内）：每个组合 ≥3 队时组内循环赛，按胜负总分取前
      advance_per_combo 队晋级；不足 3 队的组合全部直接晋级。
    - 第二阶段（组间）：全部晋级队伍循环赛，按胜负总分总排名。
    授予特殊标签：冠军ai（第 1 名）、精英ai（前 5%）、最强ai组合（各组合分数第一）。
    决赛战绩（胜/平/负）与名次写回 QualifierTeam，供海选回顾页展示。
    """
    from .models import QualifierTeam
    qts = list(QualifierTeam.objects.filter(search=search).select_related('team'))
    if not qts:
        return

    def win_score(qt, stats):
        s = stats[qt.id]
        return s['wins'] * 2 + s['draws']

    # 第一阶段：组内循环赛 → 每组取前 N 晋级
    by_combo = {}
    for qt in qts:
        by_combo.setdefault(qt.combo, []).append(qt)
    finalists = []
    for combo, group in by_combo.items():
        if len(group) >= 3:
            stats = _round_robin(group)
            group.sort(key=lambda q: (-win_score(q, stats), -stats[q.id]['wins']))
            finalists.extend(group[:advance_per_combo])
        else:
            finalists.extend(group)

    # 第二阶段：组间循环赛 → 总排名
    stats = _round_robin(finalists)
    ordered = sorted(finalists, key=lambda qt: (-win_score(qt, stats), -stats[qt.id]['wins']))
    total = len(ordered)

    # 写回决赛战绩与名次（含未晋级二阶段的队伍：名次排在晋级队之后，
    # 按资格赛胜率排序补齐名次）
    finalists_ids = {qt.id for qt in ordered}
    for rank, qt in enumerate(ordered, start=1):
        s = stats[qt.id]
        qt.final_wins = s['wins']
        qt.final_draws = s['draws']
        qt.final_losses = s['losses']
        qt.final_rank = rank
        qt.save()
    # 未晋级二阶段的队伍：名次排在全部晋级队之后，按资格赛胜率降序
    eliminated = [qt for qt in qts if qt.id not in finalists_ids]
    eliminated.sort(key=lambda q: (-q.win_rate, -q.wins))
    for i, qt in enumerate(eliminated, start=total + 1):
        qt.final_rank = i
        qt.save()

    # 特殊标签
    _add_team_label(ordered[0].team, LABEL_CHAMPION)
    # 精英：前 5%（至少 1 队）
    elite_count = max(1, int(total * 0.05))
    for qt in ordered[:elite_count]:
        _add_team_label(qt.team, LABEL_ELITE)
    # 最强组合：各组合中分数第一的队伍
    best_by_combo = {}
    for qt in ordered:
        if qt.combo not in best_by_combo:
            best_by_combo[qt.combo] = qt
    for qt in best_by_combo.values():
        _add_team_label(qt.team, LABEL_BEST_COMBO)


def qualifier_top_by_final(search, n=10):
    """决赛名次排序取前 n 队（无决赛记录时回退资格赛胜率）"""
    from .models import QualifierTeam
    qts = list(QualifierTeam.objects.filter(search=search)
               .select_related('team', 'team__user'))
    if any(q.final_rank is not None for q in qts):
        qts.sort(key=lambda q: (q.final_rank is None, q.final_rank or 0))
        return qts[:n]
    # 兼容未跑决赛的海选（run_final=False）：按资格赛胜率
    qts.sort(key=lambda q: (-(q.wins / q.battles if q.battles else 0.0), -q.wins))
    return qts[:n]


# ---------------------------------------------------------------------------
# 队伍克制搜索（design/012-队伍克制.md）
# ---------------------------------------------------------------------------

COUNTER_MAX_CANDIDATES = 300   # 最多尝试的候选队伍数
COUNTER_BEST_OF = 3            # 每支候选队与目标队最多对战 3 局
COUNTER_WIN_POINTS = 2         # 3 局两胜：候选队胜/平各计 1 分，先得 2 分即克制成功


def plan_snapshots(plan):
    """把队伍计划（plan_character 列表）直接转换为引擎快照，不落库。
    供 012 克制搜索在内存中试战候选队，避免几百支失败候选污染队伍库。"""
    from battle.engine import Combatant, SkillDef, StrategyDef
    from characters.attributes import compute_attributes
    from characters.equipment import equipment_bonuses
    from characters.models import School

    schools = {s.name: s for s in School.objects.prefetch_related('skills')}
    combatants = []
    for slot, ch in enumerate(plan):
        school = schools[SCHOOL_BY_TYPE[ch['char_type']]]
        skills = {}
        for sk in school.skills.all():
            skills[sk.name] = SkillDef(
                name=sk.name, effect_type=sk.effect_type,
                target_scope=sk.target_scope,
                value_multiplier=float(sk.value_multiplier),
                extra_targets=sk.extra_targets, extra_rule=sk.extra_rule,
                min_value=sk.min_value, max_value=sk.max_value,
                fail_if_target_alive=sk.fail_if_target_alive)
        strategies = []
        for priority, (effect_type, picker, conditions) in enumerate(ch['strategies'], start=1):
            skill = next(sk for sk in school.skills.all() if sk.effect_type == effect_type)
            strategies.append(StrategyDef(
                priority=priority, target_scope=skill.target_scope,
                skill_name=skill.name, target_picker=picker,
                conditions=list(conditions or [])))
        p = ch['points']
        base = compute_attributes(ch['char_type'], p.get('ti', 0), p.get('mo', 0),
                                  p.get('li', 0), p.get('nai', 0), p.get('minjie', 0))
        bonuses, effects = equipment_bonuses(ch.get('equipment'), ch['char_type'])
        combatants.append(Combatant(
            id=f'plan-{slot}', name=f'候选{slot}',
            character_type=ch['char_type'], school=school.name,
            max_hp=base.max_hp + bonuses['hp'],
            hp=base.max_hp + bonuses['hp'],
            phys_atk=base.phys_atk + bonuses['phys_atk'],
            mag_atk=base.mag_atk + bonuses['mag_atk'],
            phys_def=base.phys_def + bonuses['phys_def'],
            mag_def=base.mag_def + bonuses['mag_def'],
            heal=base.heal + bonuses['heal'],
            speed=base.speed + bonuses['speed'],
            strategies=strategies, skills=skills,
            crit_rate=effects['crit'], combo_rate=effects['combo'],
            ignore_rate=effects['ignore']))
    return combatants


def counter_search(target_team, owner, rng=None, max_candidates=COUNTER_MAX_CANDIDATES):
    """队伍克制搜索（012）：

    复用海选生成器随机产生候选队（内存中试战，不落库），与目标队 3 局两胜
    （候选队胜/平各计 1 分，先得 2 分即成功）。找到后把该队伍实例化并归
    发起人所有，仅记录其打赢/平局的场次；未打赢候选队的试战不记录。

    返回 (found_team 或 None, results, tried)：
    - found_team：克制成功的队伍（None 表示未找到）
    - results：成功队伍的全部对战 BattleResult 列表
    - tried：本次尝试的候选队伍数
    """
    rng = rng or random.Random()
    target_snap = team_snapshots(target_team)
    for tried in range(1, max_candidates + 1):
        combo = random_combo(rng)
        lineup = (['warrior'] * combo[0] + ['mage'] * combo[1] + ['support'] * combo[2])
        rng.shuffle(lineup)
        plan = [plan_character(rng, ct) for ct in lineup]
        candidate = plan_snapshots(plan)
        points = 0      # 候选队积分（胜/平各计 1）
        played = []     # 本候选队的对战结果
        for _ in range(COUNTER_BEST_OF):
            result = run_battle(candidate, target_snap)
            played.append(result)
            if result.winner in ('a', 'draw'):
                points += 1
            if points >= COUNTER_WIN_POINTS:
                break
            if points + (COUNTER_BEST_OF - len(played)) < COUNTER_WIN_POINTS:
                break   # 剩余局数已无法凑满 2 分，提前放弃该候选
        if points < COUNTER_WIN_POINTS:
            continue
        # 克制成功：实例化队伍并归发起人，仅记录打赢/平局的场次
        team = _materialize_team(plan, owner, '克制', rng)
        for result in played:
            if result.winner in ('a', 'draw'):
                Battle.objects.create(
                    owner=owner, team_a=team, team_b=target_team,
                    result=result.winner, rounds=result.rounds,
                    log=result.log, fighters=result.fighters)
        return team, played, tried
    return None, [], max_candidates
