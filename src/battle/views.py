# -*- coding: utf-8 -*-
"""战斗视图：发起战斗、结果展示、历史记录"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import urlencode

from characters.models import Team
from ttg.permissions import ensure_admin

from .engine import BattleError, team_snapshots, run_battle
from .models import Battle

# 战斗记录每页条数（011）
BATTLE_PAGE_SIZE = 50


@login_required
def battle_list(request):
    """战斗历史（011）：普通玩家仅本人记录，管理员可见全部记录；
    支持队伍名搜索、结果筛选与分页；管理员可勾选批量删除"""
    is_admin = ensure_admin(request.user)
    if is_admin:
        battles = Battle.objects.select_related('team_a', 'team_b', 'owner')
    else:
        battles = Battle.objects.filter(owner=request.user).select_related('team_a', 'team_b')

    # 队伍名关键字：我方或对手名字命中即显示
    keyword = (request.GET.get('q') or '').strip()
    if keyword:
        battles = battles.filter(
            Q(team_a__name__icontains=keyword) | Q(team_b__name__icontains=keyword))

    # 结果筛选：a=胜 b=负 draw=平
    result_filter = request.GET.get('result') or ''
    if result_filter in ('a', 'b', 'draw'):
        battles = battles.filter(result=result_filter)

    battles = battles.order_by('-created_at')

    # 分页：每页 50 条，保留当前搜索参数
    paginator = Paginator(battles, BATTLE_PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get('page'))
    return render(request, 'battle/battle_list.html', {
        'page_obj': page_obj,
        'battles': page_obj.object_list,
        'keyword': keyword,
        'result_filter': result_filter,
        'is_admin': is_admin,
    })


@login_required
def battle_delete(request):
    """删除勾选的战斗记录（011：仅管理员可操作）"""
    if not ensure_admin(request.user):
        raise PermissionDenied('删除战斗记录仅管理员可用')
    if request.method == 'POST':
        ids = [i for i in request.POST.getlist('battle_ids') if i.strip().isdigit()]
        deleted, _ = Battle.objects.filter(pk__in=ids).delete()
        if deleted:
            messages.success(request, f'已删除 {deleted} 条战斗记录')
        else:
            messages.info(request, '未选择要删除的战斗记录')
    # 保留搜索/筛选参数返回列表页
    from urllib.parse import quote_plus
    keyword = (request.POST.get('q') or '').strip()
    result_filter = request.POST.get('result') or ''
    params = []
    if keyword:
        params.append(f'q={quote_plus(keyword)}')
    if result_filter in ('a', 'b', 'draw'):
        params.append(f'result={result_filter}')
    url = reverse('battle:battle_list')
    if params:
        url += '?' + '&'.join(params)
    return redirect(url)


@login_required
def battle_create(request):
    """发起战斗：选择我方队伍与对手队伍，执行战斗引擎"""
    my_teams = Team.objects.filter(user=request.user).prefetch_related('slots__character__school')
    # 对手可选任意其他队伍（包括 AI 挑战队与其他玩家队伍），不含我方所选队伍
    candidates = Team.objects.exclude(user=request.user).prefetch_related('slots__character__school')

    if request.method == 'POST':
        team_a_id = request.POST.get('team_a')
        team_b_id = request.POST.get('team_b')
        team_a = my_teams.filter(pk=team_a_id).first() if team_a_id else None
        team_b = Team.objects.filter(pk=team_b_id).first() if team_b_id else None

        errors = []
        if team_a is None:
            errors.append('请选择我方队伍')
        if team_b is None:
            errors.append('请选择对手队伍')
        if team_a is not None and team_b is not None and team_a == team_b:
            errors.append('对手队伍不能与我方队伍相同')
        if team_a is not None and not team_a.is_full:
            errors.append('我方队伍未满 5 人')
        if team_b is not None and not team_b.is_full:
            errors.append('对手队伍未满 5 人')

        if not errors:
            try:
                result = run_battle(team_snapshots(team_a), team_snapshots(team_b))
            except BattleError as exc:
                errors.append(f'赛前检查未通过：{exc}')
            else:
                battle = Battle.objects.create(
                    owner=request.user, team_a=team_a, team_b=team_b,
                    result=result.winner, rounds=result.rounds, log=result.log,
                    fighters=result.fighters)
                messages.success(request, f'战斗结束：{battle.get_result_display()}（共 {battle.rounds} 回合）')
                return redirect('battle:battle_detail', pk=battle.pk)

        return render(request, 'battle/battle_create.html', {
            'my_teams': my_teams, 'candidates': candidates,
            'errors': errors, 'team_a_id': team_a_id, 'team_b_id': team_b_id})

    return render(request, 'battle/battle_create.html', {
        'my_teams': my_teams, 'candidates': candidates})


@login_required
def battle_detail(request, pk):
    """战斗结果与过程动画展示（管理员可查看任意记录，011）"""
    battle = get_object_or_404(Battle, pk=pk)
    if battle.owner != request.user and not ensure_admin(request.user):
        raise PermissionDenied('无权查看他人的战斗')
    team_a_members = battle.team_a.members
    team_b_members = battle.team_b.members
    fighter_a = battle.fighters.get('a', []) if battle.fighters else []
    fighter_b = battle.fighters.get('b', []) if battle.fighters else []

    def _member_data(member, snapshot):
        """优先使用战斗快照（含速度调整后的属性，006），旧数据回退到当前属性"""
        if snapshot:
            data = dict(snapshot)
            data['character_id'] = member.pk
            data['name'] = snapshot.get('name', member.name)
            data['character_type'] = snapshot.get('character_type', member.character_type)
            data['school_name'] = snapshot.get('school', '')
            data['speed_adjusted'] = True
        else:
            data = member.attributes_dict()
            data['character_id'] = member.pk
            data['name'] = member.name
            data['speed_adjusted'] = False
        return data

    team_a_data = [_member_data(m, fighter_a[i] if i < len(fighter_a) else None)
                   for i, m in enumerate(team_a_members)]
    team_b_data = [_member_data(m, fighter_b[i] if i < len(fighter_b) else None)
                   for i, m in enumerate(team_b_members)]
    return render(request, 'battle/battle_detail.html', {
        'battle': battle,
        'team_a': battle.team_a, 'team_b': battle.team_b,
        'team_a_data': team_a_data, 'team_b_data': team_b_data,
    })
