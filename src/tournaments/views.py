# -*- coding: utf-8 -*-
"""赛事视图（design/007-赛事机制）：创建、报名、开赛、排名回顾"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from characters.models import Team
from ttg.permissions import ensure_admin

from .models import Tournament, TournamentEntry
from . import services


@login_required
def tournament_list(request):
    """赛事列表：所有玩家可创建的比赛"""
    tournaments = Tournament.objects.select_related('host')
    return render(request, 'tournaments/tournament_list.html', {'tournaments': tournaments})


@login_required
def tournament_create(request):
    """创建比赛：设置名称与参赛队伍数量"""
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        try:
            total_teams = int(request.POST.get('total_teams', 0))
        except (TypeError, ValueError):
            total_teams = 0
        errors = []
        if not name:
            errors.append('比赛名称不能为空')
        if total_teams < 2:
            errors.append('参赛队伍数量至少为 2')
        if errors:
            return render(request, 'tournaments/tournament_create.html',
                          {'errors': errors, 'name': name, 'total_teams': total_teams})
        tournament = Tournament.objects.create(
            host=request.user, name=name, total_teams=total_teams)
        messages.success(request, f'比赛「{tournament.name}」已创建，可添加队伍或开赛')
        return redirect('tournaments:tournament_detail', pk=tournament.pk)
    return render(request, 'tournaments/tournament_create.html')


@login_required
def tournament_detail(request, pk):
    """赛事详情与回顾：报名信息、排名、胜负数、特色积分"""
    tournament = get_object_or_404(Tournament, pk=pk)
    entries = (TournamentEntry.objects.filter(tournament=tournament)
               .select_related('team', 'user').order_by('rank'))
    my_teams = Team.objects.filter(user=request.user)
    context = {
        'tournament': tournament,
        'entries': entries,
        'my_teams': my_teams,
        'entry_count': entries.count(),
        'is_host': tournament.host == request.user,
    }
    return render(request, 'tournaments/tournament_detail.html', context)


@login_required
def tournament_add_team(request, pk):
    """报名：玩家把自己的队伍加入赛事（赛事期间开赛即锁定）"""
    tournament = get_object_or_404(Tournament, pk=pk)
    if tournament.status != Tournament.Status.OPEN:
        messages.error(request, '比赛已结束，无法再添加队伍')
        return redirect('tournaments:tournament_detail', pk=pk)
    team_id = request.POST.get('team_id')
    team = Team.objects.filter(pk=team_id, user=request.user).first()
    if team is None:
        messages.error(request, '请选择你自己的队伍')
        return redirect('tournaments:tournament_detail', pk=pk)
    if tournament.entry_set.count() >= tournament.total_teams:
        messages.error(request, '参赛队伍已满')
        return redirect('tournaments:tournament_detail', pk=pk)
    if tournament.entry_set.filter(team=team).exists():
        messages.error(request, '该队伍已在本场比赛中')
        return redirect('tournaments:tournament_detail', pk=pk)
    TournamentEntry.objects.create(tournament=tournament, team=team, user=request.user)
    messages.success(request, f'队伍「{team.name}」已加入比赛')
    return redirect('tournaments:tournament_detail', pk=pk)


@login_required
def tournament_start(request, pk):
    """开赛：补齐 AI 队伍并全部对战，计算积分与排名（仅举办方）"""
    tournament = get_object_or_404(Tournament, pk=pk)
    if tournament.host != request.user:
        raise PermissionDenied('仅举办方可以开赛')
    if tournament.status == Tournament.Status.FINISHED:
        messages.info(request, '比赛已结束')
        return redirect('tournaments:tournament_detail', pk=pk)
    services.run_tournament(tournament)
    messages.success(request, f'比赛「{tournament.name}」已结束，查看排名')
    return redirect('tournaments:tournament_detail', pk=pk)


# ---------------------------------------------------------------------------
# 最强队伍海选（009）：仅管理员可用
# ---------------------------------------------------------------------------

def _ensure_admin(user) -> bool:
    """管理员判定（已抽取到 ttg.permissions.ensure_admin，保留薄封装兼容旧引用）"""
    return ensure_admin(user)


@login_required
def strongest_list(request):
    """最强队伍海选列表（仅管理员）"""
    if not _ensure_admin(request.user):
        raise PermissionDenied('最强队伍海选仅管理员可用')
    from .models import QualifierSearch
    searches = QualifierSearch.objects.select_related('host')
    return render(request, 'tournaments/strongest_list.html', {'searches': searches})


@login_required
def strongest_start(request):
    """发起一次海选（仅管理员，009：异步执行）"""
    if not _ensure_admin(request.user):
        raise PermissionDenied('最强队伍海选仅管理员可用')
    from .models import QualifierSearch
    if request.method == 'POST':
        try:
            iterations = int(request.POST.get('iterations', 30))
        except (TypeError, ValueError):
            iterations = 30
        iterations = max(1, min(iterations, 200))
        advance_mode = request.POST.get('advance_mode', QualifierSearch.AdvanceMode.RATE)
        if advance_mode not in QualifierSearch.AdvanceMode.values:
            advance_mode = QualifierSearch.AdvanceMode.RATE
        try:
            advance_value = int(request.POST.get('advance_value', 50))
        except (TypeError, ValueError):
            advance_value = 20
        advance_value = max(1, min(advance_value, 100))
        search = QualifierSearch.objects.create(
            host=request.user, iterations=iterations,
            advance_mode=advance_mode, advance_value=advance_value)
        # 009：海选规模较大，使用异步执行
        _start_qualifier_async(search.pk)
        messages.success(request, f'海选 #{search.pk} 已在后台开始（{search.advance_display}），稍后刷新查看结果')
        return redirect('tournaments:strongest_detail', pk=search.pk)
    return redirect('tournaments:strongest_list')


def _start_qualifier_async(search_pk):
    """后台线程执行海选（含决赛与特殊标签授予）。

    同时清理遗留的僵尸 running 海选：服务器重启会杀死后台线程，
    running 且创建超过 30 分钟的海选标记为已结束（海选战斗不落库，
    无法以战斗进度判活，改用创建时间判定；海选全程通常数分钟内完成）。
    """
    import threading
    from datetime import timedelta
    from django.utils import timezone
    from .models import QualifierSearch

    # 僵尸判定：running 且创建时间早于 30 分钟前
    stale_cutoff = timezone.now() - timedelta(minutes=30)
    QualifierSearch.objects.filter(
        status=QualifierSearch.Status.RUNNING,
        created_at__lt=stale_cutoff).update(
        status=QualifierSearch.Status.FINISHED, finished_at=timezone.now())

    def _worker(pk):
        from django.db import close_old_connections
        close_old_connections()
        try:
            from .models import QualifierSearch
            search = QualifierSearch.objects.get(pk=pk)
            services.run_qualifier(search)
        finally:
            close_old_connections()

    threading.Thread(target=_worker, args=(search_pk,), daemon=True).start()


@login_required
def strongest_detail(request, pk):
    """海选回顾：最强 10 队（按决赛名次，与冠军标签一致）+ 海选池全部队伍
    （按资格赛胜率降序，仅管理员）"""
    if not _ensure_admin(request.user):
        raise PermissionDenied('最强队伍海选仅管理员可用')
    from .models import QualifierSearch, QualifierTeam
    search = get_object_or_404(QualifierSearch, pk=pk)
    top10 = services.qualifier_top_by_final(search, n=10)
    all_teams = sorted(
        QualifierTeam.objects.filter(search=search)
        .select_related('team', 'team__user'),
        key=lambda q: (-q.win_rate, -q.wins))
    return render(request, 'tournaments/strongest_detail.html', {
        'search': search, 'top10': top10, 'all_teams': all_teams})


# ---------------------------------------------------------------------------
# 队伍克制搜索（012）：所有玩家可用
# ---------------------------------------------------------------------------

@login_required
def counter_search(request):
    """队伍克制（012）：指定任意玩家的一支队伍，复用海选生成器随机产生候选队，
    3 局两胜（平局算打赢）直到找到能克制它的队伍（同步执行，最多 300 支候选）"""
    from battle.engine import BattleError
    from characters.models import Team

    teams = (Team.objects.select_related('user')
             .prefetch_related('slots__character__school').order_by('name'))
    # 目标预选：队伍详情页"寻找克制队伍"按钮携带 ?team=pk
    selected_id = str(request.GET.get('team') or request.POST.get('team') or '')

    if request.method == 'POST':
        team_id = request.POST.get('team') or ''
        team = (Team.objects.filter(pk=team_id).select_related('user').first()
                if team_id.strip().isdigit() else None)
        if team is None:
            messages.error(request, '请选择要克制的目标队伍')
            return render(request, 'tournaments/counter_search.html',
                          {'teams': teams, 'selected_id': ''})
        try:
            found, played, tried = services.counter_search(team, request.user)
        except BattleError as e:
            messages.error(request, f'目标队伍无法参赛：{e}')
            return render(request, 'tournaments/counter_search.html',
                          {'teams': teams, 'selected_id': selected_id})
        if found is None:
            messages.error(request, f'已尝试 {tried} 支候选队伍，仍未找到能克制'
                                     f'「{team.name}」的队伍，请再试一次')
            return render(request, 'tournaments/counter_search.html',
                          {'teams': teams, 'selected_id': selected_id})
        wins = sum(1 for r in played if r.winner == 'a')
        draws = sum(1 for r in played if r.winner == 'draw')
        messages.success(request, f'第 {tried} 支候选队「{found.name}」克制'
                                  f'「{team.name}」成功（{wins} 胜 {draws} 平），队伍已归你所有')
        return redirect('characters:team_detail', pk=found.pk)

    return render(request, 'tournaments/counter_search.html',
                  {'teams': teams, 'selected_id': selected_id})
