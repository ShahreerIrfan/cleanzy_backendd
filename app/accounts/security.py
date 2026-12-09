import ipaddress
import time
from functools import lru_cache
from io import BytesIO
from math import ceil
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from rest_framework import exceptions
from rest_framework.parsers import JSONParser
from rest_framework_simplejwt.authentication import JWTAuthentication

from .models import CleanerProfile, RateWindow, User

ADMIN_ROLES = frozenset({User.Role.SUPER_ADMIN, User.Role.OPERATIONS, User.Role.SUPPORT})
MAX_JSON_BYTES = 10_239


class PayloadTooLarge(exceptions.APIException):
    status_code = 413
    default_detail = "Request body is too large."


class AuthUnavailable(exceptions.APIException):
    status_code = 503
    default_detail = "Authentication is temporarily unavailable."


class BoundedJSONParser(JSONParser):
    def parse(self, stream, media_type=None, parser_context=None):
        data = stream.read(MAX_JSON_BYTES + 1)
        if len(data) > MAX_JSON_BYTES:
            raise PayloadTooLarge()
        return super().parse(BytesIO(data), media_type, parser_context)


def validate_browser_origin(request, *, required=False):
    origin = request.headers.get("Origin")
    referer = request.headers.get("Referer")
    expected = settings.APP_ORIGIN
    if origin is None and referer is None and not required:
        return
    try:
        source = urlsplit(referer) if referer is not None else None
        valid_referer = source is None or (
            f"{source.scheme}://{source.netloc}" == expected
            and source.username is None
        )
    except ValueError:
        valid_referer = False
    if not expected or (origin is not None and origin != expected) or not valid_referer:
        raise exceptions.PermissionDenied("Request origin is not allowed.")
    if origin is None and referer is None:
        raise exceptions.PermissionDenied("Request origin is required.")


def client_ip(request):
    try:
        return str(ipaddress.ip_address(request.META.get("REMOTE_ADDR", "")))
    except ValueError:
        return None


def digest(namespace, value):
    return salted_hmac(namespace, value, secret=settings.SECRET_KEY, algorithm="sha256").hexdigest()


def limit_attempts(scope, identity, *, limit, seconds):
    if settings.DEBUG:
        return
    key = digest("accounts-rate", f"{scope}:{identity}")
    with transaction.atomic():
        RateWindow.objects.bulk_create([RateWindow(key=key, expires_at=timezone.now())], ignore_conflicts=True)
        # Acquire a write lock before reading hits, including on SQLite.
        RateWindow.objects.filter(pk=key).update(key=key)
        window = RateWindow.objects.get(pk=key)
        now = time.time()
        hits = [hit for hit in window.hits if hit > now - seconds]
        if len(hits) >= limit:
            raise exceptions.Throttled(wait=max(1, ceil(hits[0] + seconds - now)))
        window.hits = [*hits, now]
        window.expires_at = timezone.now() + timezone.timedelta(seconds=seconds)
        window.save(update_fields=["hits", "expires_at"])


@lru_cache(maxsize=1)
def dummy_password_hash():
    return make_password("cleenzy-unknown-account")


def eligible_for_session(user):
    if not user.is_active:
        return False
    if user.role == User.Role.CLEANER:
        return CleanerProfile.objects.filter(user=user, approval_status=CleanerProfile.Status.APPROVED).exists()
    return user.role == User.Role.CUSTOMER or user.role in ADMIN_ROLES


class CleenzyJWTAuthentication(JWTAuthentication):
    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        if validated_token.get("role") != user.role or not eligible_for_session(user):
            raise exceptions.AuthenticationFailed("Invalid or expired credentials.")
        return user


def sanitized_exception_handler(exc, context):
    from rest_framework.views import exception_handler

    response = exception_handler(exc, context)
    if response is None:
        return None
    message = {
        400: "Invalid request.",
        401: "Invalid or expired credentials.",
        403: "Access denied.",
        404: "Resource not found.",
        405: "Method not allowed.",
        413: "Request body is too large.",
        415: "Content-Type must be application/json.",
        429: "Too many attempts. Try again later.",
        503: "Authentication is temporarily unavailable.",
    }.get(response.status_code, "Request could not be completed.")
    response.data = {"error": message}
    return response


def api_server_error(request):
    response = JsonResponse({"error": "Request could not be completed."}, status=500)
    response["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response
