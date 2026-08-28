# -*- coding: utf-8 -*-
"""首页视图"""

from django.shortcuts import render


def home(request):
    """游戏首页：介绍与入口"""
    return render(request, 'home.html')
