from django.urls import path

from .views import AdminSessionView, CurrentUserView, LoginView, LogoutView, RefreshView, VerifyView

app_name = "accounts"

urlpatterns = [
    path("login/", LoginView.as_view(), name="login"),
    path("verify/", VerifyView.as_view(), name="verify"),
    path("refresh/", RefreshView.as_view(), name="refresh"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("me/", CurrentUserView.as_view(), name="me"),
    path("admin/session/", AdminSessionView.as_view(), name="admin-session"),
]
