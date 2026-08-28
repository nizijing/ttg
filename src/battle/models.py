# -*- coding: utf-8 -*-
"""战斗记录模型"""

from django.conf import settings
from django.db import models


class Battle(models.Model):
    """一场战斗的记录（结果与日志用于结果页展示）"""
    class Result(models.TextChoices):
        A = 'a', '甲方胜利'
        B = 'b', '乙方胜利'
        DRAW = 'draw', '平局'

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                              related_name='battles', verbose_name='发起人')
    team_a = models.ForeignKey('characters.Team', on_delete=models.PROTECT,
                               related_name='battles_as_a', verbose_name='甲方队伍')
    team_b = models.ForeignKey('characters.Team', on_delete=models.PROTECT,
                               related_name='battles_as_b', verbose_name='乙方队伍')
    result = models.CharField('结果', max_length=10, choices=Result.choices)
    rounds = models.PositiveSmallIntegerField('回合数', default=0)
    log = models.JSONField('战斗日志', default=list, blank=True)
    # 速度调整后的参赛角色属性快照（006），形如 {'a': [...], 'b': [...]}
    fighters = models.JSONField('参赛角色快照', default=dict, blank=True)
    created_at = models.DateTimeField('创建时间', auto_now_add=True)

    class Meta:
        verbose_name = '战斗记录'
        verbose_name_plural = verbose_name
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.team_a} vs {self.team_b}（{self.get_result_display()}）'
