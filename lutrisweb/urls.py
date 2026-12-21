"""Main URLconf"""

# pylint: disable=C0103
import logging
from importlib import import_module

from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.generic import RedirectView
from django.views.static import serve
from rest_framework.authtoken.views import obtain_auth_token

from bundles.views import BundleView
from common.views import server_status

logger = logging.getLogger(__name__)
admin.autodiscover()


urlpatterns = [
    path("admin/doc/", include("django.contrib.admindocs.urls")),
    path("admin/games/", include("games.urls.admin")),
    path("admin/", admin.site.urls),
    path("select2/", include("django_select2.urls")),
    path("accounts/", include("allauth.urls")),
    path("user/", include("accounts.urls")),
    path("api/accounts/token", obtain_auth_token, name="accounts_get_token"),
    path("api/accounts/auth", include("rest_framework.urls", namespace="rest_framework")),
    path("api/tosec", include("tosec.urls")),
    path("api/hardware", include("hardware.urls")),
    path("api/runners", include("runners.runner_urls")),
    path("api/runtimes", include("runners.runtime_urls")),
    path("api/libraries", include("runners.library_urls")),
    path("api/games", include("games.urls.games")),
    path("api/regressions", include("games.urls.regressions")),
    path("api/installers", include("games.urls.installers")),
    path("api/users", include("accounts.urls_api")),
    path("api/providers", include("providers.urls")),
    path("api/bundles/<slug:slug>", BundleView.as_view(), name="api_bundle_view"),
    path("games", include("games.urls.pages")),
    path("bundles", include("bundles.urls")),
    path("email/", include("emails.urls")),
    path(
        "steam-login/",
        RedirectView.as_view(
            url="/accounts/steam/login/?process=connect&next=/user/library/steam-sync/",
            permanent=False,
        ),
        name="legacy_steam_login",
    ),
    path("server-status", server_status, name="server_status"),
    path("", include("common.urls")),
]

if settings.DEBUG:
    import debug_toolbar

    urlpatterns += [
        re_path(
            r"^media/(?P<path>.*)$",
            serve,
            {"document_root": settings.MEDIA_ROOT, "show_indexes": True},
        ),
    ]

    urlpatterns = [
        path("__debug__/", include(debug_toolbar.urls)),
    ] + urlpatterns

signal_modules = {}

for app in settings.INSTALLED_APPS:
    signals_module = "%s.signals" % app
    try:
        signal_modules[app] = import_module(signals_module)
    except ImportError:
        pass
