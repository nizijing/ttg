# -*- coding: utf-8 -*-
"""角色创建、培养、策略配置、队伍编排视图"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render

from .attributes import TOTAL_POINTS
from .equipment import BASE_GEM_LEVEL, ENHANCED_GEM_LEVEL
from .models import (ActionStrategy, Character, School, Skill, TargetPicker, Team,
                     TeamMember)

# 策略条件选项（表单多选 → 引擎 conditions JSON；条件在每回合开始前判定一次，005 修订版）
CONDITION_CHOICES = [
    # 通用条件
    ('round_1', '第一回合'),
    ('round_2', '第二回合'),
    # 属性极值单位的状态（针对策略作用对象阵营）
    ('speed_max_alive', '速度最快的单位存活'),
    ('speed_max_down', '速度最快的单位倒地'),
    ('atk_max_alive', '物攻最高的单位存活'),
    ('matk_max_down', '法伤最高的单位倒地'),
    # 门派存活情况
    ('has_warrior', '有存活的战士门派单位'),
    ('has_mage', '有存活的法师门派单位'),
    ('has_support', '有存活的辅助门派单位'),
    ('no_warrior', '没有存活的战士门派单位'),
    ('no_mage', '没有存活的法师门派单位'),
    ('no_support', '没有存活的辅助门派单位'),
    # 我方倒地状态（针对行动角色己方）
    ('ally_down', '我方有角色倒地'),
    ('ally_no_down', '我方无角色倒地'),
    # 保底
    ('fallback', '保底（无条件）'),
]

CONDITION_MAP = {
    'round_1': {'type': 'round', 'value': 1},
    'round_2': {'type': 'round', 'value': 2},
    'speed_max_alive': {'type': 'speed_max_alive'},
    'speed_max_down': {'type': 'speed_max_down'},
    'atk_max_alive': {'type': 'atk_max_alive'},
    'matk_max_down': {'type': 'matk_max_down'},
    'has_warrior': {'type': 'has_class', 'value': 'warrior'},
    'has_mage': {'type': 'has_class', 'value': 'mage'},
    'has_support': {'type': 'has_class', 'value': 'support'},
    'no_warrior': {'type': 'no_class', 'value': 'warrior'},
    'no_mage': {'type': 'no_class', 'value': 'mage'},
    'no_support': {'type': 'no_class', 'value': 'support'},
    'ally_down': {'type': 'ally_down'},
    'ally_no_down': {'type': 'ally_no_down'},
    'fallback': {'type': 'fallback'},
}

CONDITION_REVERSE_MAP = {tuple(sorted(v.items())): k for k, v in CONDITION_MAP.items()}


def condition_to_key(cond: dict) -> str:
    """将引擎条件 dict 转为表单选项 key（未识别返回空串）"""
    return CONDITION_REVERSE_MAP.get(tuple(sorted(cond.items())), '')


def condition_label(cond: dict) -> str:
    """将引擎条件 dict 转为中文标签（界面展示用）"""
    t = cond.get('type')
    v = cond.get('value')
    class_names = {'warrior': '战士', 'mage': '法师', 'support': '辅助'}
    labels = {
        'round': f'第{v}回合',
        'speed_max_alive': '速度最快的单位存活',
        'speed_max_down': '速度最快的单位倒地',
        'atk_max_alive': '物攻最高的单位存活',
        'matk_max_down': '法伤最高的单位倒地',
        'has_class': f"有存活的{class_names.get(v, v)}门派单位",
        'no_class': f"没有存活的{class_names.get(v, v)}门派单位",
        'ally_down': '我方有角色倒地',
        'ally_no_down': '我方无角色倒地',
        'fallback': '保底',
    }
    return labels.get(t, str(cond))


def _owned_character(request, pk):
    """获取属于当前用户的角色，否则 403"""
    character = get_object_or_404(Character, pk=pk)
    if character.user != request.user:
        raise PermissionDenied('无权访问他人的角色')
    return character


def _owned_team(request, pk):
    team = get_object_or_404(Team, pk=pk)
    if team.user != request.user:
        raise PermissionDenied('无权访问他人的队伍')
    return team


def _character_locked(character) -> bool:
    """赛事锁定（007）：角色所属队伍若已报名"报名中"的赛事，则不可调整属性/策略"""
    from tournaments.models import Tournament, TournamentEntry
    team_ids = character.team_slots.values_list('team_id', flat=True)
    return TournamentEntry.objects.filter(
        team_id__in=team_ids, tournament__status=Tournament.Status.OPEN).exists()


@login_required
def character_list(request):
    """我的角色列表"""
    characters = Character.objects.filter(user=request.user).select_related('school')
    return render(request, 'characters/character_list.html', {
        'characters': characters, 'total_points': TOTAL_POINTS})


@login_required
def character_create(request):
    """创建角色：选择门派 + 分配属性点"""
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        school_id = request.POST.get('school')
        school = School.objects.filter(pk=school_id).first() if school_id else None
        points = {k: _parse_points(request.POST.get(k)) for k in ('ti', 'mo', 'li', 'nai', 'minjie')}

        errors = []
        if not name:
            errors.append('角色名称不能为空')
        if school is None:
            errors.append('请选择门派')
        if points is None or sum(points.values()) > TOTAL_POINTS:
            errors.append(f'属性点总和不能超过 {TOTAL_POINTS}')
        if any(v < 0 for v in points.values()):
            errors.append('属性点不能为负数')

        if errors:
            schools = School.objects.all()
            return render(request, 'characters/character_create.html', {
                'schools': schools, 'errors': errors, 'name': name, 'points': points,
                'total_points': TOTAL_POINTS})
        character = Character.objects.create(
            user=request.user, name=name, school=school,
            ti=points['ti'], mo=points['mo'], li=points['li'],
            nai=points['nai'], minjie=points['minjie'])
        messages.success(request, f'角色「{character.name}」创建成功，快去配置行动策略吧')
        return redirect('characters:character_detail', pk=character.pk)

    schools = School.objects.all()
    return render(request, 'characters/character_create.html', {
        'schools': schools, 'total_points': TOTAL_POINTS})


def _parse_points(raw):
    """解析属性点输入：非负整数，非法返回 -1"""
    if raw is None:
        return 0
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return -1
    return value


@login_required
def character_detail(request, pk):
    """角色详情：属性展示、属性点分配、行动策略配置"""
    character = _owned_character(request, pk)
    attrs = character.attributes_dict()
    skills = character.school.skills.all()

    if request.method == 'POST':
        action = request.POST.get('action')
        locked = _character_locked(character)
        if locked:
            messages.error(request, '该角色所在队伍已报名赛事，赛事结束前不可调整属性、策略与装备')
            return redirect('characters:character_detail', pk=character.pk)
        if action == 'allocate':
            # 属性点重新分配
            points = {k: _parse_points(request.POST.get(k)) for k in ('ti', 'mo', 'li', 'nai', 'minjie')}
            if any(v < 0 for v in points.values()):
                messages.error(request, '属性点必须为非负整数')
            elif sum(points.values()) > TOTAL_POINTS:
                messages.error(request, f'属性点总和不能超过 {TOTAL_POINTS}，当前 {sum(points.values())} 点')
            else:
                character.ti, character.mo = points['ti'], points['mo']
                character.li, character.nai = points['li'], points['nai']
                character.minjie = points['minjie']
                character.save()
                messages.success(request, '属性点分配已保存')
        elif action == 'save_equipment':
            _save_equipment(request, character)
        elif action == 'add_strategy':
            _add_strategy(request, character)
        elif action == 'edit_strategy':
            _edit_strategy(request, character, request.POST.get('strategy_id'))
        elif action == 'delete_strategy':
            strategy = ActionStrategy.objects.filter(pk=request.POST.get('strategy_id'),
                                                     character=character).first()
            if strategy:
                strategy.delete()
                messages.success(request, '策略已删除')
        return redirect('characters:character_detail', pk=character.pk)

    # 编辑状态：?editing=<策略id> 时在对应行展示编辑表单
    editing_id = None
    if request.GET.get('editing'):
        editing_id = character.strategies.filter(pk=request.GET['editing']).values_list('pk', flat=True).first()

    strategies = character.strategies.select_related('skill').order_by('priority')
    strategy_data = []
    for s in strategies:
        cond_labels = [condition_label(c) for c in s.conditions]
        cond_keys = [CONDITION_REVERSE_MAP.get(tuple(sorted(c.items())), '') for c in s.conditions]
        strategy_data.append((s, cond_labels, cond_keys))
    equipment_slots, effect_choices = _equipment_form_data(character)
    return render(request, 'characters/character_detail.html', {
        'character': character,
        'attrs': attrs,
        'skills': skills,
        'strategy_data': strategy_data,
        'total_points': TOTAL_POINTS,
        'condition_choices': CONDITION_CHOICES,
        'picker_choices': TargetPicker.choices,
        'strategy_count': strategies.count(),
        'editing_id': editing_id,
        'locked': _character_locked(character),
        'equipment_slots': equipment_slots,
        'effect_choices': effect_choices,
        'base_gem_level': BASE_GEM_LEVEL,
        'enhanced_gem_level': ENHANCED_GEM_LEVEL,
    })


def _equipment_form_data(character):
    """装备配置表单数据：各槽位可选宝石（按门派过滤）与可选特效"""
    from .equipment import (ATTRIBUTE_ONLY_SLOTS, EFFECTS, EQUIPMENT_SLOT_NAMES,
                            EQUIPMENT_SLOTS, EQUIP_GEMS, GEMS)
    ctype = character.character_type
    slots = []
    for slot in EQUIPMENT_SLOTS:
        gem_options = [(key, GEMS[key]['name']) for key in EQUIP_GEMS[slot]
                       if GEMS[key]['class'] is None or GEMS[key]['class'] == ctype]
        slots.append({
            'slot': slot,
            'name': EQUIPMENT_SLOT_NAMES[slot],
            'gem_options': gem_options,
            'effect_allowed': slot not in ATTRIBUTE_ONLY_SLOTS,
            'current': (character.equipment or {}).get(slot, {}),
        })
    effects = [(key, f"{info['name']}（每件+{int(info['rate'] * 100)}%）")
               for key, info in EFFECTS.items() if ctype in info['classes']]
    return slots, effects


def _save_equipment(request, character):
    """保存装备配置（010）：逐槽位校验宝石/强化/特效后写入 character.equipment"""
    from .equipment import (ENHANCE_ATTRIBUTE, ENHANCE_EFFECT, EQUIPMENT_SLOTS,
                            validate_equipment_config)
    equipment = {}
    for slot in EQUIPMENT_SLOTS:
        gems = [g for g in (request.POST.get(f'gem_{slot}_1', ''),
                            request.POST.get(f'gem_{slot}_2', '')) if g]
        enhance = request.POST.get(f'enhance_{slot}', '')
        effect = request.POST.get(f'effect_{slot}', '')
        if not gems and enhance not in (ENHANCE_ATTRIBUTE, ENHANCE_EFFECT):
            continue  # 该槽位未配置装备
        config = {'gems': gems}
        if enhance == ENHANCE_ATTRIBUTE:
            config['enhance'] = ENHANCE_ATTRIBUTE
        elif enhance == ENHANCE_EFFECT:
            config['enhance'] = ENHANCE_EFFECT
            config['effect'] = effect
        error = validate_equipment_config(slot, config, character.character_type)
        if error:
            messages.error(request, f'装备配置无效：{error}')
            return
        equipment[slot] = config
    character.equipment = equipment
    character.save(update_fields=['equipment'])
    messages.success(request, '装备配置已保存')


def _validate_strategy(request, character):
    """策略表单公共校验，返回 (data, error_message)；error_message 非 None 表示校验失败"""
    try:
        priority = int(request.POST.get('priority'))
    except (TypeError, ValueError):
        return None, '优先级必须为 1-10 的数字'
    target_scope = request.POST.get('target_scope')
    target_picker = request.POST.get('target_picker')
    skill_id = request.POST.get('skill')
    skill = Skill.objects.filter(pk=skill_id, school=character.school).first()
    selected_conditions = request.POST.getlist('conditions')

    if not (1 <= priority <= 10):
        return None, '优先级必须为 1-10 的数字'
    if target_scope not in ('enemy', 'ally', 'self'):
        return None, '请选择作用对象'
    if skill is None:
        return None, '请选择本门派的技能'
    if target_scope != skill.target_scope:
        return None, (f'作用对象必须与技能的可指定对象一致'
                      f'（{skill.name} 指定对象为「{skill.get_target_scope_display()}」）')
    if target_picker not in TargetPicker.values:
        return None, '请选择目标选择规则'
    conditions = [CONDITION_MAP[k] for k in selected_conditions if k in CONDITION_MAP]
    return {'priority': priority, 'target_scope': target_scope,
            'target_picker': target_picker, 'skill': skill, 'conditions': conditions}, None


def _add_strategy(request, character):
    """添加行动策略（校验：优先级1-10、角色内不重复、最多5条、技能属于角色门派、
    作用对象必须与技能的可指定对象一致、目标选择规则合法）"""
    data, error = _validate_strategy(request, character)
    if error:
        messages.error(request, error)
        return
    if character.strategies.count() >= 5:
        messages.error(request, '每个角色最多配置 5 条行动策略')
        return
    try:
        with transaction.atomic():
            ActionStrategy.objects.create(
                character=character, priority=data['priority'], target_scope=data['target_scope'],
                target_picker=data['target_picker'], skill=data['skill'], conditions=data['conditions'])
        messages.success(request, f"策略已添加：优先级{data['priority']} - {data['skill'].name}")
    except IntegrityError:
        messages.error(request, f"优先级 {data['priority']} 已存在，同一角色内不允许重复")


def _edit_strategy(request, character, strategy_id):
    """修改行动策略（003：支持增/删/改行动策略）"""
    strategy = ActionStrategy.objects.filter(pk=strategy_id, character=character).first()
    if strategy is None:
        messages.error(request, '策略不存在')
        return
    data, error = _validate_strategy(request, character)
    if error:
        messages.error(request, error)
        return
    # 优先级冲突检查（排除自身）
    if character.strategies.exclude(pk=strategy.pk).filter(priority=data['priority']).exists():
        messages.error(request, f"优先级 {data['priority']} 已存在，同一角色内不允许重复")
        return
    strategy.priority = data['priority']
    strategy.target_scope = data['target_scope']
    strategy.target_picker = data['target_picker']
    strategy.skill = data['skill']
    strategy.conditions = data['conditions']
    strategy.save()
    messages.success(request, f"策略已修改：优先级{data['priority']} - {data['skill'].name}")


@login_required
def team_list(request):
    """我的队伍列表"""
    teams = Team.objects.filter(user=request.user).prefetch_related('slots__character__school')
    return render(request, 'characters/team_list.html', {'teams': teams})


@login_required
def team_create(request):
    """创建队伍：5 个槽位各选一个角色（允许重复）"""
    my_characters = list(Character.objects.filter(user=request.user).select_related('school'))
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        slot_ids = [request.POST.get(f'slot_{i}') for i in range(5)]
        errors = []
        if not name:
            errors.append('队伍名称不能为空')
        elif Team.objects.filter(name=name).exists():
            errors.append('队伍名称已存在，所有队伍名称均不可重复')
        characters = []
        for raw in slot_ids:
            if not raw:
                errors.append('每个槽位都必须选择角色')
                break
            c = next((c for c in my_characters if str(c.pk) == raw), None)
            if c is None:
                errors.append('选择的角色无效')
                break
            characters.append(c)
        if not errors and not my_characters:
            errors.append('请先创建角色，再编排队伍')
        if not errors:
            team = Team.objects.create(user=request.user, name=name)
            for i, c in enumerate(characters):
                TeamMember.objects.create(team=team, character=c, slot=i)
            messages.success(request, f'队伍「{team.name}」创建成功')
            return redirect('characters:team_detail', pk=team.pk)
        return render(request, 'characters/team_create.html', {
            'characters': my_characters, 'errors': errors, 'name': name, 'slot_ids': slot_ids})

    return render(request, 'characters/team_create.html', {'characters': my_characters})


@login_required
def team_detail(request, pk):
    """队伍详情（008）：所有玩家可查看任意队伍的完整配置（成员属性/装备/策略），
    但仅拥有者可删除（不可修改他人队伍）。"""
    from .equipment import EQUIPMENT_SLOT_NAMES, GEMS
    team = get_object_or_404(Team, pk=pk)
    members = team.members
    member_data = []
    for c in members:
        data = c.attributes_dict()
        data['character'] = c
        strategies = c.strategies.select_related('skill').order_by('priority')
        data['strategies'] = strategies
        data['strategy_count'] = strategies.count()
        # 装备摘要：槽位名 + 宝石名 + 强化/特效
        equip_summary = []
        for slot, conf in (c.equipment or {}).items():
            gem_names = '、'.join(GEMS[g]['name'] for g in conf.get('gems', []) if g in GEMS)
            enhance = conf.get('enhance')
            if enhance == 'effect':
                from .equipment import EFFECTS
                eff_name = EFFECTS.get(conf.get('effect'), {}).get('name', '')
                enhance_text = f'特效强化（{eff_name}）'
            elif enhance == 'attribute':
                enhance_text = '简易'
            else:
                enhance_text = ''
            equip_summary.append({
                'slot_name': EQUIPMENT_SLOT_NAMES.get(slot, slot),
                'gems': gem_names,
                'enhance': enhance_text,
            })
        data['equip_summary'] = equip_summary
        member_data.append(data)
    return render(request, 'characters/team_detail.html', {
        'team': team,
        'members': member_data,
        'is_owner': team.user == request.user,
    })


@login_required
def team_delete(request, pk):
    """删除队伍"""
    team = _owned_team(request, pk)
    # 赛事锁定（007）：已报名"报名中"赛事的队伍不可删除
    from tournaments.models import Tournament, TournamentEntry
    if TournamentEntry.objects.filter(team=team,
                                      tournament__status=Tournament.Status.OPEN).exists():
        messages.error(request, '该队伍已报名赛事，赛事结束前不可删除')
        return redirect('characters:team_detail', pk=team.pk)
    team.delete()
    messages.success(request, f'队伍「{team.name}」已删除')
    return redirect('characters:team_list')


@login_required
def team_copy(request, pk):
    """队伍拷贝（008）：拷贝任意玩家或 AI 的队伍，同时拷贝其全部角色
    （属性点/装备/行动策略），新队伍拥有者为当前用户。
    拷贝的角色名追加「-拷贝」后缀；新队伍名称由用户填写且全局不可重复。"""
    team = get_object_or_404(Team, pk=pk)
    if request.method != 'POST':
        return redirect('characters:team_detail', pk=team.pk)
    name = request.POST.get('name', '').strip()
    errors = []
    if not name:
        errors.append('新队伍名称不能为空')
    if len(name) > 30:
        errors.append('新队伍名称不能超过 30 个字符')
    if not errors and Team.objects.filter(name=name).exists():
        errors.append('队伍名称已存在，所有队伍名称均不可重复')
    if errors:
        for e in errors:
            messages.error(request, e)
        return redirect('characters:team_detail', pk=team.pk)

    suffix = '-拷贝'
    try:
        with transaction.atomic():
            new_team = Team.objects.create(user=request.user, name=name)
            members = team.members   # 按槽位排序
            for slot, c in enumerate(members):
                # 角色重名处理：追加「-拷贝」，超长时截断原角色名
                char_name = c.name if len(c.name) + len(suffix) <= 30 \
                    else c.name[:30 - len(suffix)]
                char_name += suffix
                char = Character.objects.create(
                    user=request.user, name=char_name, school=c.school,
                    ti=c.ti, mo=c.mo, li=c.li, nai=c.nai, minjie=c.minjie,
                    equipment=dict(c.equipment or {}))
                for s in c.strategies.select_related('skill').order_by('priority'):
                    ActionStrategy.objects.create(
                        character=char, priority=s.priority,
                        target_scope=s.target_scope, target_picker=s.target_picker,
                        skill=s.skill, conditions=list(s.conditions or []))
                TeamMember.objects.create(team=new_team, character=char, slot=slot)
    except IntegrityError:
        messages.error(request, '队伍名称已存在，所有队伍名称均不可重复')
        return redirect('characters:team_detail', pk=team.pk)
    messages.success(request, f'已拷贝队伍「{team.name}」为「{new_team.name}」')
    return redirect('characters:team_detail', pk=new_team.pk)


@login_required
def team_browse(request):
    """队伍管理（008）：展示所有队伍及拥有者，默认按胜率降序取 50 支，支持多维组合筛选"""
    from collections import defaultdict
    from django.contrib.auth.models import User
    from battle.models import Battle
    from tournaments.models import Tournament, TournamentEntry

    # 预聚合：各队伍的战斗战绩
    wins = defaultdict(int)
    played = defaultdict(int)
    for b in Battle.objects.values('team_a_id', 'team_b_id', 'result'):
        played[b['team_a_id']] += 1
        played[b['team_b_id']] += 1
        if b['result'] == 'a':
            wins[b['team_a_id']] += 1
        elif b['result'] == 'b':
            wins[b['team_b_id']] += 1

    # 预聚合：各队伍的赛事积分与金银牌数
    entry_stats = defaultdict(lambda: {'points': 0, 'gold': 0, 'silver': 0})
    for e in TournamentEntry.objects.all():
        st = entry_stats[e.team_id]
        st['points'] += e.event_points
        if e.medal == TournamentEntry.Medal.GOLD:
            st['gold'] += 1
        elif e.medal == TournamentEntry.Medal.SILVER:
            st['silver'] += 1

    # 筛选参数
    tournament_id = request.GET.get('tournament') or ''
    user_ids = [u for u in request.GET.getlist('users') if u]
    counts = {k: request.GET.get(k, '') for k in ('warrior_count', 'mage_count', 'support_count')}
    has_gold = request.GET.get('has_gold') == '1'
    has_silver = request.GET.get('has_silver') == '1'
    min_points_raw = request.GET.get('min_event_points', '')
    try:
        min_points = int(min_points_raw) if min_points_raw != '' else None
    except ValueError:
        min_points = None

    in_tournament_team_ids = None
    if tournament_id:
        in_tournament_team_ids = set(
            TournamentEntry.objects.filter(tournament_id=tournament_id)
            .values_list('team_id', flat=True))

    rows = []
    teams = Team.objects.select_related('user').prefetch_related('slots__character__school')
    for team in teams:
        if in_tournament_team_ids is not None and team.pk not in in_tournament_team_ids:
            continue
        if user_ids and str(team.user_id) not in user_ids:
            continue
        members = team.members
        class_counts = {
            'warrior': sum(1 for m in members if m.character_type == 'warrior'),
            'mage': sum(1 for m in members if m.character_type == 'mage'),
            'support': sum(1 for m in members if m.character_type == 'support'),
        }
        if counts['warrior_count'] != '' and class_counts['warrior'] != int(counts['warrior_count'] or 0):
            continue
        if counts['mage_count'] != '' and class_counts['mage'] != int(counts['mage_count'] or 0):
            continue
        if counts['support_count'] != '' and class_counts['support'] != int(counts['support_count'] or 0):
            continue
        st = entry_stats[team.pk]
        if has_gold and st['gold'] == 0:
            continue
        if has_silver and st['silver'] == 0:
            continue
        if min_points is not None and st['points'] < min_points:
            continue
        total = played[team.pk]
        win_rate = (wins[team.pk] / total * 100) if total else 0.0
        rows.append({
            'team': team,
            'owner': team.user,
            'class_counts': class_counts,
            'wins': wins[team.pk], 'played': total, 'win_rate': win_rate,
            'event_points': st['points'], 'gold': st['gold'], 'silver': st['silver'],
        })

    rows.sort(key=lambda r: r['win_rate'], reverse=True)
    rows = rows[:50]

    return render(request, 'characters/team_browse.html', {
        'rows': rows,
        'all_users': User.objects.order_by('username'),
        'tournaments': Tournament.objects.order_by('-created_at'),
        'filters': {
            'tournament': tournament_id, 'users': user_ids,
            'warrior_count': counts['warrior_count'], 'mage_count': counts['mage_count'],
            'support_count': counts['support_count'],
            'has_gold': has_gold, 'has_silver': has_silver,
            'min_event_points': min_points_raw,
        },
    })


@login_required
def team_create_ai(request):
    """队伍管理（008）：让 AI 创建一支队伍，拥有者为 AI"""
    import random
    from tournaments.services import generate_ai_team
    if request.method == 'POST':
        team = generate_ai_team(random.Random())
        messages.success(request, f'AI 已创建队伍「{team.name}」')
    return redirect('characters:team_browse')
