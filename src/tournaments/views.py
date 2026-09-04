# -*- coding: utf-8 -*-
"""赛事视图（design/007-赛事机制）：创建、报名、开赛、排名回顾"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from characters.models import Team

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
    """管理员判定（009）：staff/superuser，或系统第一个真实用户（默认第一个用户为管理员，
    排除系统 NPC 账号）"""
    from django.contrib.auth.models import User
    if user.is_staff or user.is_superuser:
        return True
    first = User.objects.exclude(username='npc_ai').order_by('pk').first()
    if first is not None and first.pk == user.pk:
        user.is_staff = True
        user.is_superuser = True
        user.save(update_fields=['is_staff', 'is_superuser'])
        return True
    return False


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
    已无战斗进度的 running 记录标记为已结束（中断），避免永远卡在进行中。
    """
    import threading
    from datetime import timedelta
    from django.utils import timezone
    from .models import QualifierSearch
    from battle.models import Battle

    # 僵尸判定：running 且最近 30 分钟无新战斗记录（海选迭代持续产生对战）
    stale_cutoff = timezone.now() - timedelta(minutes=30)
    for s in QualifierSearch.objects.filter(status=QualifierSearch.Status.RUNNING):
        last = (Battle.objects.filter(Q(team_a__qualifier_entries__search=s) |
                                      Q(team_b__qualifier_entries__search=s))
                .order_by('-created_at').first())
        if last is None or last.created_at < stale_cutoff:
            QualifierSearch.objects.filter(pk=s.pk).update(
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
