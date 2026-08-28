# -*- coding: utf-8 -*-
"""管理员后台：门派、技能、角色、行动策略、队伍管理"""

from django.contrib import admin

from .models import ActionStrategy, Character, School, Skill, Team, TeamMember


@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    list_display = ('name', 'character_type')
    list_filter = ('character_type',)


@admin.register(Skill)
class SkillAdmin(admin.ModelAdmin):
    list_display = ('name', 'school', 'effect_type', 'target_scope', 'extra_targets',
                    'value_multiplier', 'min_value', 'fail_if_target_alive')
    list_filter = ('school', 'effect_type')
    search_fields = ('name',)


class ActionStrategyInline(admin.TabularInline):
    model = ActionStrategy
    extra = 0


@admin.register(Character)
class CharacterAdmin(admin.ModelAdmin):
    list_display = ('name', 'user', 'school', 'ti', 'mo', 'li', 'nai', 'minjie',
                    'allocated_points', 'created_at')
    list_filter = ('school',)
    search_fields = ('name', 'user__username')
    inlines = [ActionStrategyInline]


@admin.register(ActionStrategy)
class ActionStrategyAdmin(admin.ModelAdmin):
    list_display = ('character', 'priority', 'target_scope', 'skill', 'conditions')
    list_filter = ('target_scope', 'skill__school')
    search_fields = ('character__name',)


class TeamMemberInline(admin.TabularInline):
    model = TeamMember
    extra = 0


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ('name', 'user', 'created_at')
    search_fields = ('name', 'user__username')
    inlines = [TeamMemberInline]


@admin.register(TeamMember)
class TeamMemberAdmin(admin.ModelAdmin):
    list_display = ('team', 'slot', 'character')
