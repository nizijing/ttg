# -*- coding: utf-8 -*-
"""战斗相关 URL"""

from django.urls import path

from . import views

app_name = 'battle'

urlpatterns = [
    path('', views.battle_list, name='battle_list'),
    path('create/', views.battle_create, name='battle_create'),
    path('delete/', views.battle_delete, name='battle_delete'),
    path('<int:pk>/', views.battle_detail, name='battle_detail'),
]
