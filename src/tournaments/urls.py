# -*- coding: utf-8 -*-
"""赛事 URL"""

from django.urls import path

from . import views

app_name = 'tournaments'

urlpatterns = [
    path('', views.tournament_list, name='tournament_list'),
    path('create/', views.tournament_create, name='tournament_create'),
    path('strongest/', views.strongest_list, name='strongest_list'),
    path('strongest/start/', views.strongest_start, name='strongest_start'),
    path('strongest/<int:pk>/', views.strongest_detail, name='strongest_detail'),
    path('counter/', views.counter_search, name='counter_search'),
    path('<int:pk>/', views.tournament_detail, name='tournament_detail'),
    path('<int:pk>/add-team/', views.tournament_add_team, name='tournament_add_team'),
    path('<int:pk>/start/', views.tournament_start, name='tournament_start'),
]
