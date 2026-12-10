from django.urls import include, path

from app.accounts.security import api_server_error

handler500 = api_server_error

urlpatterns = [
    path("api/", include("app.accounts.urls")),
    path("api/", include("app.services.urls")),
    path("api/", include("app.bookings.urls")),
    path("api/admin/dashboard/", include("app.dashboard.urls")),
]
