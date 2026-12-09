from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pyotp
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken

from .models import AdminLoginAudit, CleanerProfile, LoginChallenge, RateWindow, User

ORIGIN = "http://localhost:3000"
ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "initial-testing-passphrase-7Z"
TOTP_SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PHONE = "+14165551234"


@override_settings(APP_ORIGIN=ORIGIN, CLEENZY_OTP_ENABLED=True, ADMIN_TOTP_SECRETS={ADMIN_EMAIL: TOTP_SECRET})
class AuthTests(APITestCase):
    def post(self, route, data, **headers):
        return self.client.post(f"/api/{route}/", data, format="json", **headers)

    @patch("app.accounts.services.send_sms_code")
    def test_customer_otp_cooldown_one_time_code_and_self(self, send_sms):
        challenge = self.post("login", {"phone_number": "4165551234"})
        self.assertEqual(challenge.status_code, 202, challenge.data)
        blocked = self.post("login", {"phone_number": PHONE})
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Retry-After", blocked)
        self.assertEqual(send_sms.call_count, 1)
        code = send_sms.call_args.args[1]
        payload = {"challenge_id": challenge.data["challenge_id"], "code": code}
        logged_in = self.post("verify", payload)
        self.assertEqual(logged_in.status_code, 200, logged_in.data)
        self.assertEqual(logged_in.data["user"]["role"], User.Role.CUSTOMER)
        self.assertTrue(User.objects.get(phone_number=PHONE).customer_profile)
        self.assertFalse(User.objects.get(phone_number=PHONE).has_usable_password())
        self.assertEqual(self.post("verify", payload).status_code, 401)
        access = AccessToken(logged_in.data["access"])
        self.assertEqual(access["exp"] - access["iat"], 900)
        headers = {"HTTP_AUTHORIZATION": f"Bearer {logged_in.data['access']}"}
        self.assertEqual(self.client.get("/api/me/", **headers).data["phone_number"], PHONE)
        self.assertEqual(self.client.get("/api/admin/session/", **headers).status_code, 403)

    @patch("app.accounts.services.send_sms_code")
    def test_verification_attempt_limit(self, send_sms):
        result = self.post("login", {"phone_number": PHONE})
        correct = send_sms.call_args.args[1]
        payload = {"challenge_id": result.data["challenge_id"], "code": "000000" if correct != "000000" else "000001"}
        for _ in range(5):
            self.assertEqual(self.post("verify", payload).status_code, 401)
        payload["code"] = correct
        result = self.post("verify", payload)
        self.assertEqual(result.status_code, 429)
        self.assertIn("Retry-After", result)
        self.assertFalse(User.objects.exists())

    @patch("app.accounts.services.send_sms_code")
    @override_settings(DEBUG=True)
    def test_development_allows_immediate_retry(self, send_sms):
        user = User.objects.create_superuser(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
        headers = {"HTTP_ORIGIN": ORIGIN}
        for _ in range(6):
            rejected = self.post("login", {"email": user.email, "password": "wrong-password"}, **headers)
            self.assertEqual(rejected.status_code, 401)
        accepted = self.post("login", {"email": user.email, "password": ADMIN_PASSWORD}, **headers)
        self.assertEqual(accepted.status_code, 202)

        self.post("login", {"phone_number": PHONE})
        resend = self.post("login", {"phone_number": PHONE})
        self.assertEqual(resend.status_code, 202)
        self.assertEqual(resend.data["resend_after"], 0)
        code = send_sms.call_args.args[1]
        payload = {"challenge_id": resend.data["challenge_id"], "code": "000000" if code != "000000" else "000001"}
        for _ in range(6):
            self.assertEqual(self.post("verify", payload).status_code, 401)
        self.assertEqual(self.post("verify", {**payload, "code": code}).status_code, 200)
        self.assertFalse(RateWindow.objects.exists())

    @patch("app.accounts.services.send_sms_code")
    def test_expired_sms_code_does_not_create_an_account(self, send_sms):
        result = self.post("login", {"phone_number": PHONE})
        challenge_id = result.data["challenge_id"]
        LoginChallenge.objects.filter(pk=challenge_id).update(
            expires_at=timezone.now() - timedelta(seconds=1),
        )
        code = send_sms.call_args.args[1]
        self.assertEqual(self.post("verify", {"challenge_id": challenge_id, "code": code}).status_code, 401)
        self.assertFalse(User.objects.exists())

    def test_cleaner_approval_and_refresh_rotation(self):
        user = User.objects.create_user(phone_number=PHONE, password=ADMIN_PASSWORD, role=User.Role.CLEANER)
        profile = CleanerProfile.objects.create(user=user)
        fields = {"phone_number": PHONE, "password": ADMIN_PASSWORD}
        self.assertEqual(self.post("login", fields).status_code, 403)
        profile.approval_status = CleanerProfile.Status.APPROVED
        profile.save()
        result = self.post("login", fields)
        self.assertEqual(result.status_code, 200, result.data)
        old = {"refresh": result.data["refresh"]}
        rotated = self.post("refresh", old)
        self.assertEqual(rotated.status_code, 200, rotated.data)
        self.assertEqual(self.post("refresh", old).status_code, 401)
        self.assertEqual(self.post("logout", {"refresh": rotated.data["refresh"]}).status_code, 204)
        self.assertEqual(self.post("refresh", {"refresh": rotated.data["refresh"]}).status_code, 401)
        profile.approval_status = CleanerProfile.Status.SUSPENDED
        profile.save()
        headers = {"HTTP_AUTHORIZATION": f"Bearer {result.data['access']}"}
        self.assertEqual(self.client.get("/api/me/", **headers).status_code, 401)

    def test_admin_mfa_origin_and_replay(self):
        user = User.objects.create_superuser(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
        fields = {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
        self.assertEqual(self.post("login", fields).status_code, 403)
        headers = {"HTTP_ORIGIN": ORIGIN}
        challenge = self.post("login", fields, **headers)
        self.assertEqual(challenge.status_code, 202, challenge.data)
        self.assertNotIn("access", challenge.data)
        code = pyotp.TOTP(TOTP_SECRET).now()
        payload = {"challenge_id": challenge.data["challenge_id"], "code": code}
        self.assertEqual(self.post("verify", payload, HTTP_ORIGIN="https://wrong.example").status_code, 403)
        result = self.post("verify", payload, **headers)
        self.assertEqual(result.status_code, 200, result.data)
        token_headers = {"HTTP_AUTHORIZATION": f"Bearer {result.data['access']}"}
        self.assertEqual(self.client.get("/api/admin/session/", **token_headers).status_code, 200)
        self.assertTrue(AdminLoginAudit.objects.filter(user=user, outcome="success").exists())
        refresh = self.post("refresh", {"refresh": result.data["refresh"]}, **headers)
        self.assertEqual(refresh.status_code, 200, refresh.data)
        new = self.post("login", fields, **headers)
        payload["challenge_id"] = new.data["challenge_id"]
        self.assertEqual(self.post("verify", payload, **headers).status_code, 401)

    @override_settings(CLEENZY_OTP_ENABLED=False, ADMIN_TOTP_SECRETS={})
    def test_otp_disabled_issues_admin_session_after_password(self):
        user = User.objects.create_superuser(email=ADMIN_EMAIL, password=ADMIN_PASSWORD)
        response = self.post("login", {"email": user.email, "password": ADMIN_PASSWORD}, HTTP_ORIGIN=ORIGIN)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["user"]["role"], User.Role.SUPER_ADMIN)
        self.assertEqual(self.post("login", {"phone_number": PHONE}).status_code, 401)
        self.assertEqual(self.post("verify", {}).status_code, 404)
        self.assertFalse(LoginChallenge.objects.exists())

    def test_request_security(self):
        result = self.client.get("/api/login/")
        self.assertEqual(result.status_code, 405)
        self.assertIn("POST", result["Allow"])
        self.assertEqual(result["Cache-Control"], "no-store, no-cache, must-revalidate")
        self.assertEqual(self.client.post("/api/login/", {"phone_number": PHONE}).status_code, 415)
        large = self.client.post("/api/login/", b" " * 10240, content_type="application/json")
        self.assertEqual(large.status_code, 413)
        mass_assignment = self.post("login", {"phone_number": PHONE, "role": "SUPER_ADMIN"})
        self.assertEqual(mass_assignment.status_code, 400)
        self.assertEqual(mass_assignment.data, {"error": "Invalid request."})
        self.assertEqual(self.post("login", {"phone_number": PHONE}, HTTP_REFERER="https://wrong.example/login").status_code, 403)
        self.assertEqual(self.client.get("/api/me/").status_code, 401)
        self.assertFalse(User.objects.exists())

    @patch.dict("os.environ", {"CLEENZY_ADMIN_EMAIL": ADMIN_EMAIL, "CLEENZY_ADMIN_PASSWORD": ADMIN_PASSWORD})
    def test_env_admin_bootstrap_checks_collisions_and_is_idempotent(self):
        existing = User.objects.create_user(email=ADMIN_EMAIL)
        with self.assertRaises(CommandError):
            call_command("bootstrap_admin", stdout=StringIO())
        existing.delete()
        call_command("bootstrap_admin", stdout=StringIO())
        user = User.objects.get(email=ADMIN_EMAIL)
        self.assertEqual(user.role, User.Role.SUPER_ADMIN)
        self.assertTrue(user.check_password(ADMIN_PASSWORD))
        self.assertIn("m=19456,t=2,p=1", user.password)
        call_command("bootstrap_admin", stdout=StringIO())
        user.refresh_from_db()
        self.assertEqual(User.objects.count(), 1)
        self.assertTrue(user.check_password(ADMIN_PASSWORD))
