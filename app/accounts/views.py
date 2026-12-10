from django.conf import settings
from django.db import transaction
from django.db.models import F
from rest_framework import exceptions, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from .models import AdminLoginAudit, LoginChallenge, User
from .permissions import IsPortalAdmin
from .security import (
    ADMIN_ROLES,
    MAX_JSON_BYTES,
    CleenzyJWTAuthentication,
    PayloadTooLarge,
    client_ip,
    eligible_for_session,
    limit_attempts,
    validate_browser_origin,
)
from .serializers import LoginSerializer, RefreshSerializer, UserSerializer, VerifySerializer
from .services import issue_tokens, password_login, start_admin_login, start_customer_login, verify_challenge


class AuthView(APIView):
    permission_classes = [AllowAny]
    http_method_names = ["post", "options"]

    def initial(self, request, *args, **kwargs):
        if request.method not in self.allowed_methods:
            raise exceptions.MethodNotAllowed(request.method)
        if request.method == "POST":
            if request.content_type.partition(";")[0].strip().lower() != "application/json":
                raise exceptions.UnsupportedMediaType(request.content_type)
            length = request.META.get("CONTENT_LENGTH")
            if length and (not length.isascii() or not length.isdecimal()):
                raise exceptions.ParseError()
            if length and (len(length) > 10 or int(length) > MAX_JSON_BYTES):
                raise PayloadTooLarge()
            validate_browser_origin(request)
            limit_attempts("ip", client_ip(request), limit=60, seconds=60)
        super().initial(request, *args, **kwargs)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store, no-cache, must-revalidate"
        return response


def session_response(user):
    return Response({**issue_tokens(user), "user": UserSerializer(user).data})


class LoginView(AuthView):
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = serializer.validated_data
        identifier = fields.get("email") or fields.get("phone_number")
        if "password" not in fields:
            if not settings.CLEENZY_OTP_ENABLED:
                raise exceptions.AuthenticationFailed()
            limit_attempts("sms", identifier, limit=5, seconds=3600)
            challenge = start_customer_login(identifier)
            return Response(
                {"challenge_id": challenge.pk, "method": "sms_otp", "resend_after": 0 if settings.DEBUG else 60},
                status=status.HTTP_202_ACCEPTED,
            )

        limit_attempts("password", identifier, limit=5, seconds=300)
        user, valid = password_login(fields)
        if user and user.role in ADMIN_ROLES:
            if not valid:
                AdminLoginAudit.objects.create(user=user, ip_address=client_ip(request), outcome="invalid_password")
                raise exceptions.AuthenticationFailed()
            validate_browser_origin(request, required=True)
            if not settings.CLEENZY_OTP_ENABLED:
                AdminLoginAudit.objects.create(user=user, ip_address=client_ip(request), outcome="success")
                return session_response(user)
            challenge = start_admin_login(user)
            AdminLoginAudit.objects.create(user=user, ip_address=client_ip(request), outcome="mfa_required")
            return Response({"challenge_id": challenge.pk, "method": "totp"}, status=status.HTTP_202_ACCEPTED)
        if request.headers.get("Origin") or request.headers.get("Referer"):
            AdminLoginAudit.objects.create(user=None, ip_address=client_ip(request), outcome="unknown_admin")
        if valid and user.role == User.Role.CUSTOMER and not settings.CLEENZY_OTP_ENABLED:
            return session_response(user)
        if not valid or user.role != User.Role.CLEANER:
            raise exceptions.AuthenticationFailed()
        if not eligible_for_session(user):
            return Response({"error": "Cleaner account approval is required."}, status=status.HTTP_403_FORBIDDEN)
        return session_response(user)


class VerifyView(AuthView):
    def post(self, request):
        if not settings.CLEENZY_OTP_ENABLED:
            raise exceptions.NotFound()
        serializer = VerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        challenge_id = serializer.validated_data["challenge_id"]
        limit_attempts("verify", challenge_id, limit=5, seconds=300)
        if LoginChallenge.objects.filter(pk=challenge_id, kind=LoginChallenge.Kind.ADMIN).exists():
            validate_browser_origin(request, required=True)
        user = verify_challenge(challenge_id, serializer.validated_data["code"], client_ip(request))
        if not user:
            raise exceptions.AuthenticationFailed()
        return session_response(user)


class RefreshView(AuthView):
    def post(self, request):
        serializer = RefreshSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        raw = serializer.validated_data["refresh"]

        try:
            token = RefreshToken(raw)
            with transaction.atomic():
                # Serialize refresh/logout by user so the same token cannot win twice.
                User.objects.filter(pk=token["user_id"]).update(last_login=F("last_login"))
                token = RefreshToken(raw)
                user = CleenzyJWTAuthentication().get_user(token)
                if user.role in ADMIN_ROLES:
                    validate_browser_origin(request, required=True)
                token.blacklist()
                return self.after_blacklist(user)
        except (TokenError, KeyError, ValueError):
            raise exceptions.AuthenticationFailed() from None

    def after_blacklist(self, user):
        return session_response(user)


class LogoutView(RefreshView):
    def after_blacklist(self, user):
        return Response(status=status.HTTP_204_NO_CONTENT)


class CurrentUserView(AuthView):
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        return Response(UserSerializer(request.user).data)


class AdminSessionView(CurrentUserView):
    permission_classes = [IsAuthenticated, IsPortalAdmin]
