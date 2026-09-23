# -*- coding: utf-8 -*-
"""管理员判定（009/011）：staff/superuser，或系统第一个真实用户（默认管理员）"""


def ensure_admin(user) -> bool:
    """管理员判定：staff/superuser，或系统第一个真实用户（排除系统 NPC 账号）。

    第一个真实用户自动授予 staff/superuser（注册首个账号时即成为管理员）。
    """
    from django.contrib.auth.models import User
    if not getattr(user, 'is_authenticated', False):
        return False
    if user.is_staff or user.is_superuser:
        return True
    first = User.objects.exclude(username='npc_ai').order_by('pk').first()
    if first is not None and first.pk == user.pk:
        user.is_staff = True
        user.is_superuser = True
        user.save(update_fields=['is_staff', 'is_superuser'])
        return True
    return False
