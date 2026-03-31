"""
URL configuration for voltrack project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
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

from django.contrib import admin
from django.urls import include, path
from django.conf import settings
from django.conf.urls.static import static
from battery.views.battery_temp_vs_soc import battery_temp_vs_soc

project_prefixed_urlpatterns = [
    path("", include("dashboard.urls")),
    path("livenotif/", include("livenotif.urls")),
    path("livetracker/", include("livetracker.urls")),
    path("globaltracker/", include("globaltracker.urls")),
    path("roster/", include("roster.urls")),
    path("mis/", include("mis.urls")),
    path("battery/", include("battery.urls")),
    path("reports/", include("reports.urls")),
    path("vehicle/", include("vehicle.urls")),
    path("alarms/", include("alarms.urls")),
]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("dashboard.urls")),
    path("accounts/", include(("dashboard.urls", "accounts"), namespace="accounts")),
    path("livenotif/", include("livenotif.urls")),
    path("livetracker/", include("livetracker.urls")),
    path("globaltracker/", include("globaltracker.urls")),
    path("roster/", include("roster.urls")),
    path("mis/", include("mis.urls")),
    path("battery/", include("battery.urls")),
    path("reports/", include("reports.urls")),
    path("vehicle/", include("vehicle.urls")),
    path("alarms/", include("alarms.urls")),
    path("<slug:project>/", include((project_prefixed_urlpatterns, "project_prefixed"))),
    # Backward compatibility alias for templates using {% url 'temp_vs_soc' %}
    path('battery/temp-vs-soc/', battery_temp_vs_soc, name='temp_vs_soc'),
]

if settings.DEBUG:
    # Serve media files in development
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

    # Add debug toolbar URLs
    import debug_toolbar
    urlpatterns += [
        path("__debug__/", include(debug_toolbar.urls)),
    ]
