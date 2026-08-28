# -*- coding: utf-8 -*-
"""管理员后台：赛事、参赛队伍与最强队伍海选"""

from django.contrib import admin

from .models import QualifierSearch, QualifierTeam, Tournament, TournamentEntry


class TournamentEntryInline(admin.TabularInline):
    model = TournamentEntry
    extra = 0
    readonly_fields = ('wins', 'draws', 'losses', 'guard_points', 'speed_points',
                       'nodown_points', 'rank', 'medal', 'label')


@admin.register(Tournament)
class TournamentAdmin(admin.ModelAdmin):
    list_display = ('name', 'host', 'total_teams', 'status', 'created_at', 'finished_at')
    list_filter = ('status',)
    search_fields = ('name',)
    inlines = [TournamentEntryInline]


@admin.register(TournamentEntry)
class TournamentEntryAdmin(admin.ModelAdmin):
    list_display = ('tournament', 'team', 'user', 'is_ai', 'wins', 'draws', 'losses',
                    'rank', 'medal')
    list_filter = ('is_ai', 'medal')


class QualifierTeamInline(admin.TabularInline):
    model = QualifierTeam
    extra = 0
    readonly_fields = ('combo', 'wins', 'losses', 'battles')


@admin.register(QualifierSearch)
class QualifierSearchAdmin(admin.ModelAdmin):
    list_display = ('id', 'host', 'iterations', 'status', 'created_at', 'finished_at')
    list_filter = ('status',)
    inlines = [QualifierTeamInline]


@admin.register(QualifierTeam)
class QualifierTeamAdmin(admin.ModelAdmin):
    list_display = ('search', 'team', 'combo', 'wins', 'losses', 'battles')
    list_filter = ('combo',)
