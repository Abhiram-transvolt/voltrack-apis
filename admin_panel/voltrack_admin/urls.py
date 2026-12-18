"""
URL configuration for voltrack_admin project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import path

from access_control.views import performance

admin.site.index_template = 'access_control/admin_index.html'

urlpatterns = [
    # Must come before admin.site.urls, which would otherwise swallow it.
    path('admin/performance/', admin.site.admin_view(performance), name='admin_performance'),
    path('admin/', admin.site.urls),
]

# `manage.py runserver` serves static files through its own dev-server
# machinery regardless of urls.py, but adding this explicitly here means
# static serving also works under the test Client and any other WSGI runner
# in DEBUG mode — and it's a no-op in production, where DEBUG is false and a
# real web server serves collected static assets instead.
if settings.DEBUG:
    urlpatterns += staticfiles_urlpatterns()
