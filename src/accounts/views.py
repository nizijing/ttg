# -*- coding: utf-8 -*-
"""注册视图"""

from django.contrib.auth import login
from django.contrib.auth.models import User
from django.shortcuts import redirect, render

from .forms import RegisterForm


def register(request):
    """用户注册，注册成功后自动登录（第一个用户默认成为管理员，009）"""
    if request.user.is_authenticated:
        return redirect('home')
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            # 第一个真实玩家用户默认成为管理员（009）；排除系统 NPC 账号
            is_first = not User.objects.exclude(username='npc_ai').exists()
            user = form.save()
            if is_first:
                user.is_staff = True
                user.is_superuser = True
                user.save(update_fields=['is_staff', 'is_superuser'])
            login(request, user)
            return redirect('home')
    else:
        form = RegisterForm()
    return render(request, 'accounts/register.html', {'form': form})
