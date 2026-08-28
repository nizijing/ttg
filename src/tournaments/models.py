# -*- coding: utf-8 -*-
"""赛事模型（design/007-赛事机制）"""

from django.conf import settings
from django.db import models


class Tournament(models.Model):
    """一场比赛：有名称、举办方、参赛队伍数量；全部队伍两两对战后按总分排名"""
    class Status(models.TextChoices):
        OPEN = 'open', '报名中'
        FINISHED = 'finished', '已结束'

    name = models.CharField('比赛名称', max_length=50)
    host = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='hosted_tournaments', verbose_name='举办方')
    total_teams = models.PositiveSmallIntegerField('参赛队伍数量', default=2)
    status = models.CharField('状态', max_length=10, choices=Status.choices,
                              default=Status.OPEN)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    finished_at = models.DateTimeField('结束时间', null=True, blank=True)

    class Meta:
        verbose_name = '赛事'
        verbose_name_plural = verbose_name
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.name}（{self.host.username}）'

    @property
    def entries(self):
        return TournamentEntry.objects.filter(tournament=self).order_by('rank')


class TournamentEntry(models.Model):
    """参赛队伍及其成绩、积分、名次与标签"""
    class Medal(models.TextChoices):
        GOLD = 'gold', '金牌'
        SILVER = 'silver', '银牌'
        NORMAL = 'normal', '普通'

    tournament = models.ForeignKey(Tournament, on_delete=models.CASCADE,
                                   related_name='entry_set', verbose_name='赛事')
    team = models.ForeignKey('characters.Team', on_delete=models.PROTECT,
                             related_name='tournament_entries', verbose_name='队伍')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='tournament_entries', verbose_name='队伍所有者')
    is_ai = models.BooleanField('AI 填充', default=False)
    # 胜负场数
    wins = models.PositiveSmallIntegerField('胜利数', default=0)
    draws = models.PositiveSmallIntegerField('平局数', default=0)
    losses = models.PositiveSmallIntegerField('败场数', default=0)
    # 事件积分（特色积分点）
    guard_points = models.PositiveSmallIntegerField('守尸积分', default=0)
    speed_points = models.PositiveSmallIntegerField('速战积分', default=0)
    nodown_points = models.PositiveSmallIntegerField('无人倒地积分', default=0)
    # 排名与标签
    rank = models.PositiveSmallIntegerField('名次', null=True, blank=True)
    medal = models.CharField('奖牌', max_length=10, choices=Medal.choices,
                             default=Medal.NORMAL)
    label = models.CharField('标签', max_length=80, blank=True, default='')

    class Meta:
        verbose_name = '赛事参赛队伍'
        verbose_name_plural = verbose_name
        unique_together = ('tournament', 'team')

    def __str__(self):
        return f'{self.tournament.name} - {self.team.name}'

    @property
    def win_score(self) -> int:
        """胜负总分：胜利数*2 + 平局数（007）"""
        return self.wins * 2 + self.draws

    @property
    def event_points(self) -> int:
        """事件积分合计"""
        return self.guard_points + self.speed_points + self.nodown_points


class QualifierSearch(models.Model):
    """最强队伍海选（design/009）：管理员发起，遍历生成队伍并比赛，选出最强 10 队"""
    class Status(models.TextChoices):
        RUNNING = 'running', '进行中'
        FINISHED = 'finished', '已结束'

    class AdvanceMode(models.TextChoices):
        RATE = 'rate', '按百分比'
        COUNT = 'count', '按队伍数'

    host = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='qualifier_searches', verbose_name='发起管理员')
    iterations = models.PositiveIntegerField('迭代次数', default=30)
    advance_mode = models.CharField('晋级方式', max_length=10, choices=AdvanceMode.choices,
                                    default=AdvanceMode.RATE)
    advance_value = models.PositiveIntegerField('晋级阈值', default=20,
                                                help_text='按百分比时为百分数（20=20%），按队伍数时为队伍数')
    status = models.CharField('状态', max_length=10, choices=Status.choices,
                              default=Status.RUNNING)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    finished_at = models.DateTimeField('结束时间', null=True, blank=True)

    class Meta:
        verbose_name = '最强队伍海选'
        verbose_name_plural = verbose_name
        ordering = ['-created_at']

    def __str__(self):
        return f'海选#{self.pk}（{self.host.username}）'

    @property
    def advance_display(self) -> str:
        if self.advance_mode == self.AdvanceMode.RATE:
            return f'战胜 {self.advance_value}% 以上'
        return f'战胜 {self.advance_value} 队以上'


class QualifierTeam(models.Model):
    """海选池中的一支队伍及其战绩"""
    search = models.ForeignKey(QualifierSearch, on_delete=models.CASCADE,
                               related_name='qualifier_teams', verbose_name='海选')
    team = models.ForeignKey('characters.Team', on_delete=models.PROTECT,
                             related_name='qualifier_entries', verbose_name='队伍')
    combo = models.CharField('阵容组合', max_length=10)   # 形如 "3-1-1"（战-法-辅）
    wins = models.PositiveSmallIntegerField('胜', default=0)
    losses = models.PositiveSmallIntegerField('负', default=0)
    battles = models.PositiveSmallIntegerField('场次', default=0)

    class Meta:
        verbose_name = '海选队伍'
        verbose_name_plural = verbose_name

    def __str__(self):
        return f'{self.team.name}（{self.combo}）'

    @property
    def win_rate(self) -> float:
        """胜率：胜场 / 总场次"""
        return (self.wins / self.battles * 100) if self.battles else 0.0
