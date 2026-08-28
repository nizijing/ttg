# -*- coding: utf-8 -*-
"""管理员后台：战斗记录"""

from django.contrib import admin

from .models import Battle


@admin.register(Battle)
class BattleAdmin(admin.ModelAdmin):
    list_display = ('id', 'owner', 'team_a', 'team_b', 'result', 'rounds', 'created_at')
    list_filter = ('result',)
    readonly_fields = ('log',)
