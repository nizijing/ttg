# -*- coding: utf-8 -*-
"""角色与队伍相关 URL"""

from django.urls import path

from . import views

app_name = 'characters'

urlpatterns = [
    path('', views.character_list, name='character_list'),
    path('create/', views.character_create, name='character_create'),
    path('<int:pk>/', views.character_detail, name='character_detail'),
    path('teams/', views.team_list, name='team_list'),
    path('teams/browse/', views.team_browse, name='team_browse'),
    path('teams/create-ai/', views.team_create_ai, name='team_create_ai'),
    path('teams/create/', views.team_create, name='team_create'),
    path('teams/<int:pk>/', views.team_detail, name='team_detail'),
    path('teams/<int:pk>/delete/', views.team_delete, name='team_delete'),
    path('teams/<int:pk>/copy/', views.team_copy, name='team_copy'),
]
