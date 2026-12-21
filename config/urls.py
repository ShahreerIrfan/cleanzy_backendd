from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve

from app.accounts.security import api_server_error

handler500 = api_server_error

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("app.accounts.urls")),
    path("api/", include("app.services.urls")),
    path("api/", include("app.bookings.urls")),
    path("api/admin/dashboard/", include("app.dashboard.urls")),
    re_path(r"^media/(?P<path>.*)$", serve, {"document_root": settings.MEDIA_ROOT}),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
