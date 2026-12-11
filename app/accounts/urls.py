from django.urls import path

from .registration_views import CleanerApplicationReview, CleanerApplications, CleanerRegistration, CustomerRegistration
from .views import AdminSessionView, CurrentUserView, LoginView, LogoutView, RefreshView, VerifyView

app_name = "accounts"

urlpatterns = [
    path("register/", CustomerRegistration.as_view(), name="register"),
    path("register/cleaner/", CleanerRegistration.as_view(), name="register-cleaner"),
    path("admin/cleaner-applications/", CleanerApplications.as_view(), name="cleaner-applications"),
    path("admin/cleaner-applications/<int:application_id>/review/", CleanerApplicationReview.as_view(), name="cleaner-application-review"),
    path("login/", LoginView.as_view(), name="login"),
    path("verify/", VerifyView.as_view(), name="verify"),
    path("refresh/", RefreshView.as_view(), name="refresh"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("me/", CurrentUserView.as_view(), name="me"),
    path("admin/session/", AdminSessionView.as_view(), name="admin-session"),
]
