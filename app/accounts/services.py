import base64
import binascii
import secrets
from datetime import timedelta
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pyotp
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from rest_framework import exceptions
from rest_framework_simplejwt.tokens import RefreshToken

from .models import AdminLoginAudit, CustomerProfile, LoginChallenge, User
from .security import ADMIN_ROLES, AuthUnavailable, digest, dummy_password_hash, eligible_for_session

CHALLENGE_TTL = timedelta(minutes=5)
MAX_FAILURES = 5


def send_sms_code(phone, code, *, challenge_id):
    if settings.AUTH_SMS_BACKEND == "console":
        print(f"Cleenzy development OTP for challenge {challenge_id}: {code}", flush=True)
        return
    if settings.AUTH_SMS_BACKEND != "twilio":
        raise AuthUnavailable()
    sid = settings.TWILIO_ACCOUNT_SID
    credentials = base64.b64encode(f"{sid}:{settings.TWILIO_AUTH_TOKEN}".encode()).decode()
    data = urlencode({
        "To": phone,
        "From": settings.TWILIO_FROM_NUMBER,
        "Body": f"Your Cleenzy code is {code}. It expires in 5 minutes.",
    }).encode()
    request = Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
        data=data,
        headers={"Authorization": f"Basic {credentials}", "Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urlopen(request, timeout=5):
            pass
    except (URLError, TimeoutError):
        raise AuthUnavailable() from None


def start_challenge(kind, subject, proof):
    with transaction.atomic():
        now = timezone.now()
        challenge, _ = LoginChallenge.objects.get_or_create(
            kind=kind,
            subject=subject,
            defaults={"proof": proof, "issued_at": now, "expires_at": now},
        )
        LoginChallenge.objects.filter(pk=challenge.pk).update(id=challenge.pk)
        challenge.refresh_from_db()
        now = timezone.now()
        elapsed = (now - challenge.issued_at).total_seconds()
        if not settings.DEBUG and kind in {LoginChallenge.Kind.SMS, LoginChallenge.Kind.REG} and challenge.expires_at > now and elapsed < 60:
            raise exceptions.Throttled(wait=60 - elapsed)
        challenge.proof = proof
        challenge.issued_at = now
        challenge.expires_at = now + CHALLENGE_TTL
        challenge.failures = 0
        challenge.consumed = False
        challenge.save(update_fields=["proof", "issued_at", "expires_at", "failures", "consumed"])
        return challenge


def start_customer_login(phone):
    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge = start_challenge(LoginChallenge.Kind.SMS, phone, digest("accounts-sms", f"{phone}:{code}"))
    try:
        send_sms_code(phone, code, challenge_id=challenge.pk)
    except AuthUnavailable:
        LoginChallenge.objects.filter(pk=challenge.pk, issued_at=challenge.issued_at).update(consumed=True)
        raise
    return challenge


def password_login(fields):
    material = fields["password"]
    if "email" in fields:
        user = User.objects.filter(email__iexact=fields["email"]).first()
    else:
        user = User.objects.filter(phone_number=fields["phone_number"]).first()
    if user is None or not user.has_usable_password():
        check_password(material, dummy_password_hash())
        return user, False
    return user, user.check_password(material) and user.is_active


def mfa_step(user, code):
    secret = settings.ADMIN_TOTP_SECRETS.get(user.email, "")
    if not secret:
        return None
    totp = pyotp.TOTP(secret)
    now = timezone.now()
    step = int(now.timestamp()) // totp.interval
    try:
        for candidate in (step, step - 1, step + 1):
            if candidate > user.last_mfa_step and constant_time_compare(totp.generate_otp(candidate), code):
                return candidate
    except (ValueError, binascii.Error):
        return None
    return None


def start_admin_login(user):
    return start_challenge(LoginChallenge.Kind.ADMIN, str(user.pk), digest("accounts-admin", user.password))


def verify_challenge(challenge_id, code, ip):
    with transaction.atomic():
        if not LoginChallenge.objects.filter(pk=challenge_id).update(id=challenge_id):
            return None
        challenge = LoginChallenge.objects.get(pk=challenge_id)
        if challenge.consumed or challenge.expires_at <= timezone.now():
            return None
        if not settings.DEBUG and challenge.failures >= MAX_FAILURES:
            return None

        if challenge.kind == LoginChallenge.Kind.SMS:
            user = None
            expected = digest("accounts-sms", f"{challenge.subject}:{code}")
            if constant_time_compare(challenge.proof, expected):
                user, _ = User.objects.get_or_create(
                    phone_number=challenge.subject,
                    defaults={"role": User.Role.CUSTOMER, "password": make_password(None)},
                )
                if user.role == User.Role.CUSTOMER and user.is_active:
                    CustomerProfile.objects.get_or_create(user=user)
                else:
                    user = None
        elif challenge.kind == LoginChallenge.Kind.ADMIN:
            user = User.objects.select_for_update().filter(pk=challenge.subject).first()
            valid = (
                user and user.is_active and user.role in ADMIN_ROLES
                and constant_time_compare(challenge.proof, digest("accounts-admin", user.password))
            )
            step = mfa_step(user, code) if valid else None
            AdminLoginAudit.objects.create(
                user=user, ip_address=ip, outcome="success" if step is not None else "invalid_mfa",
            )
            if step is None:
                user = None
            else:
                user.last_mfa_step = step
                user.save(update_fields=["last_mfa_step"])
        else:
            return None

        if user:
            challenge.consumed = True
            challenge.save(update_fields=["consumed"])
            return user
        if not settings.DEBUG:
            challenge.failures += 1
            challenge.save(update_fields=["failures"])
        return None


def issue_tokens(user):
    if not eligible_for_session(user):
        raise exceptions.AuthenticationFailed()
    user.last_login = timezone.now()
    user.save(update_fields=["last_login"])
    refresh = RefreshToken.for_user(user)
    refresh["role"] = user.role
    return {"access": str(refresh.access_token), "refresh": str(refresh)}
