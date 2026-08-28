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


def plan_character(rng, char_type):
    """生成单个角色计划：属性点分配 + 行动策略设置（009 约束）"""
    if char_type == 'warrior':
        points = _alloc_points(rng, ['ti', 'li', 'nai', 'minjie'])
        strategies = [('phys_damage', rng.choice(PHYS_PICKERS), [])]
    elif char_type == 'mage':
        points = _alloc_points(rng, ['ti', 'mo', 'nai', 'minjie'])
        strategies = [('mag_damage', rng.choice(MAG_PICKERS), [])]
    else:
        # 辅助固定：有人倒地时复活，无人倒地时回复
        points = _alloc_points(rng, ['ti', 'mo', 'li', 'nai', 'minjie'])
        strategies = [('revive', 'cur_speed_max', [{'type': 'ally_down'}]),
                      ('heal', 'hp_min', [{'type': 'ally_no_down'}])]
    return {'char_type': char_type, 'points': points, 'strategies': strategies}


def _strategy_signature(picker, conditions):
    """策略签名（目标选择 + 条件序列化）"""
    return (picker, json.dumps(conditions or [], sort_keys=True, ensure_ascii=False))


def plan_fingerprint(plan):
    """队伍计划指纹（009 去重）：角色类型 + 属性点 + 策略设置，排序后与槽位顺序无关"""
    fp = []
    for ch in plan:
        strat_sig = tuple(sorted(
            (eff, *_strategy_signature(p, c)) for eff, p, c in ch['strategies']))
        p = ch['points']
        fp.append((ch['char_type'], p.get('ti', 0), p.get('mo', 0), p.get('li', 0),
                   p.get('nai', 0), p.get('minjie', 0), strat_sig))
    return tuple(sorted(fp))


def team_fingerprint(team):
    """已有队伍的指纹（与 plan_fingerprint 同构）"""
    fp = []
    for c in team.members:
        strat_sig = tuple(sorted(
            (s.skill.effect_type, *_strategy_signature(s.target_picker, s.conditions))
            for s in c.strategies.all()))
        fp.append((c.character_type, c.ti, c.mo, c.li, c.nai, c.minjie, strat_sig))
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
    """实例化队伍计划：创建 Team + 角色 + 行动策略"""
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
                minjie=ch['points'].get('minjie', 0))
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
    """开赛：补齐队伍后全部两两对战，计算积分与排名。赛事期间不允许变更队伍。"""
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


def run_qualifier(search, rng=None, combos=None, warmup=WARMUP_PER_COMBO,
                  advance_mode=None, advance_value=None, run_final=True):
    """最强队伍海选（009）：

    1. 海选池按组合分布，初始为空，先为每种组合随机生成 warmup 队预热（拥有者均为 AI）
    2. 每次迭代随机生成一支队伍，与池中"非同组合"的队伍各战一场；
       战胜达到晋级阈值（百分比或队伍数，海选开始前设置）则加入该组合队列；
       某组合超过 5 队则淘汰胜率最低者
    3. 全部遍历结束后，池内队伍进行特殊赛事并授予特殊标签（run_final）

    combos / warmup / advance_mode / advance_value 可调，便于测试。
    """
    from .models import QualifierTeam
    rng = rng or random.Random()
    owner = _get_npc_user()
    if combos is None:
        combos = all_combos()

    # 池：combo_key -> [QualifierTeam]
    pool = {}
    # 1. 预热：每种组合生成 warmup 队直接入池
    for combo in combos:
        key = combo_key(combo)
        pool[key] = []
        for _ in range(warmup):
            team = generate_team(rng, combo=combo, owner=owner, name_prefix='海选')
            pool[key].append(QualifierTeam.objects.create(
                search=search, team=team, combo=key))

    # 2. 迭代
    for _ in range(search.iterations):
        combo = combos[rng.randrange(len(combos))]
        key = combo_key(combo)
        team = generate_team(rng, combo=combo, owner=owner, name_prefix='海选')
        # 池中已存在同指纹队伍（复用）→ 不重复加入
        if any(qt.team_id == team.pk for lst in pool.values() for qt in lst):
            continue
        # 对手：池中所有非同组合的队伍
        opponents = [qt for k, lst in pool.items() if k != key for qt in lst]
        wins = 0
        for opp in opponents:
            result = run_battle(team_snapshots(team), team_snapshots(opp.team))
            Battle.objects.create(
                owner=search.host, team_a=team, team_b=opp.team,
                result=result.winner, rounds=result.rounds,
                log=result.log, fighters=result.fighters)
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

    # 3. 结束：特殊赛事 + 特殊标签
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


def run_qualifier_final(search):
    """海选决赛（009）：池内全部队伍进行特殊赛事（举办方为 AI），
    不授予金/银牌标签，授予特殊标签：冠军ai（第1名）、精英ai（前5%）、
    最强ai组合（各组合中分数第一）。"""
    from .models import QualifierTeam
    npc = _get_npc_user()
    qts = list(QualifierTeam.objects.filter(search=search).select_related('team'))
    if not qts:
        return

    # 循环赛，按胜负总分（胜利*2+平局）排名
    stats = {qt.id: {'wins': 0, 'draws': 0, 'losses': 0} for qt in qts}
    for qt1, qt2 in combinations(qts, 2):
        result = run_battle(team_snapshots(qt1.team), team_snapshots(qt2.team))
        Battle.objects.create(
            owner=npc, team_a=qt1.team, team_b=qt2.team,
            result=result.winner, rounds=result.rounds,
            log=result.log, fighters=result.fighters)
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

    def win_score(qt):
        s = stats[qt.id]
        return s['wins'] * 2 + s['draws']

    ordered = sorted(qts, key=lambda qt: (-win_score(qt), -stats[qt.id]['wins']))
    total = len(ordered)

    # 冠军：第 1 名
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


def qualifier_top_by_rate(search, n=10):
    """按胜率降序取前 n 队（胜率为 胜/场次）"""
    from .models import QualifierTeam
    qts = list(QualifierTeam.objects.filter(search=search)
               .select_related('team', 'team__user'))
    qts.sort(key=lambda q: (-(q.wins / q.battles if q.battles else 0.0), -q.wins))
    return qts[:n]
