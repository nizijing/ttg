"""ttg 项目 URL 配置"""

from django.contrib import admin
from django.urls import include, path

from . import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', views.home, name='home'),
    path('accounts/', include('accounts.urls')),
    path('characters/', include('characters.urls')),
    path('battles/', include('battle.urls')),
    path('tournaments/', include('tournaments.urls')),
]
