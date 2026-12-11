from unittest.mock import patch

from django.conf import settings
from django.test import override_settings
from rest_framework.test import APITestCase

from .models import CleanerApplication, CleanerProfile, CleanerVerification, CustomerProfile, LoginChallenge, User
from .services import issue_tokens


@override_settings(CLEENZY_OTP_ENABLED=False)
class RegistrationTests(APITestCase):
    credentials = {
        "first_name": "Avery", "last_name": "Clark", "email": "avery@example.com", "password": "Clean!SamplePass2026",
    }

    def post(self, path, details):
        return self.client.post(path, details, format="json", HTTP_ORIGIN=settings.APP_ORIGIN)

    def as_user(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_tokens(user)['access']}")

    def test_customer_signup_is_fixed_to_customer_role(self):
        path = "/api/register/"
        self.assertEqual(self.post(path, {**self.credentials, "role": "SUPER_ADMIN"}).status_code, 400)
        self.assertEqual(self.post(path, self.credentials).status_code, 201)
        user = User.objects.get(email=self.credentials["email"])
        self.assertEqual(user.role, User.Role.CUSTOMER)
        self.assertTrue(CustomerProfile.objects.filter(user=user).exists())
        self.assertEqual(self.post(path, {**self.credentials, "email": "AVERY@EXAMPLE.COM"}).status_code, 409)
        result = self.post("/api/login/", {key: self.credentials[key] for key in ("email", "password")})
        self.assertEqual(result.data["user"]["role"], User.Role.CUSTOMER)

    @override_settings(CLEENZY_OTP_ENABLED=True)
    @patch("app.accounts.registration.send_sms_code")
    def test_customer_registration_requires_matching_phone_verification(self, send_sms):
        path = "/api/register/"
        phone = "+14165550100"
        fields = {**self.credentials, "phone_number": phone}
        self.assertEqual(self.post(path, self.credentials).status_code, 400)
        result = self.post(path, fields)
        self.assertEqual(result.status_code, 202)
        self.assertFalse(User.objects.filter(email=self.credentials["email"]).exists())
        sent_phone, code = send_sms.call_args.args
        self.assertEqual(sent_phone, phone)
        verification = {"challenge_id": result.data["challenge_id"], "code": code}
        self.assertEqual(self.post("/api/verify/", verification).status_code, 401)
        self.assertEqual(self.post(path, {**fields, **verification, "phone_number": "+14165550101"}).status_code, 401)
        self.assertEqual(self.post(path, {**fields, **verification}).status_code, 201)
        self.assertTrue(LoginChallenge.objects.get(pk=verification["challenge_id"]).consumed)
        self.assertTrue(User.objects.filter(phone_number=phone, role=User.Role.CUSTOMER).exists())
        self.assertEqual(self.post(path, {**fields, **verification}).status_code, 401)

    def test_cleaner_approval_enables_login_and_dispatch_and_suspension_revokes_access(self):
        result = self.post("/api/register/cleaner/", {
            **self.credentials, "contact_phone": "4165550100", "service_zones": ["toronto", "york"],
            "years_experience": 3, "experience": "I have cleaned residential kitchens and bathrooms.", "consent": True,
        })
        self.assertEqual(result.status_code, 201, result.data)
        application = CleanerApplication.objects.get(cleaner__user__email=self.credentials["email"])
        self.assertEqual(application.cleaner.approval_status, CleanerProfile.Status.PENDING)
        self.assertIsNone(application.cleaner.user.phone_number)
        login = {key: self.credentials[key] for key in ("email", "password")}
        self.assertEqual(self.post("/api/login/", login).status_code, 403)
        path = f"/api/admin/cleaner-applications/{application.pk}/review/"
        self.assertEqual(self.client.get("/api/admin/cleaner-applications/").status_code, 401)
        support = User.objects.create_user(email="support@example.com", role=User.Role.SUPPORT)
        self.as_user(support)
        self.assertEqual(self.client.get("/api/admin/cleaner-applications/?status=PENDING").data["count"], 1)
        self.assertEqual(self.client.get("/api/admin/cleaner-applications/?export=csv").status_code, 403)
        self.assertEqual(self.post(path, {"decision": "approve", "background_verified": True}).status_code, 403)
        admin = User.objects.create_superuser(email="owner@example.com", password="DifferentAdmin!2026")
        self.as_user(admin)
        started = self.post(path, {"decision": "start"})
        self.assertEqual(started.data["status"], "UNDER_REVIEW")
        queue = self.client.get("/api/admin/cleaner-applications/", {
            "status": "UNDER_REVIEW", "area": "york", "experience": "3-5", "search": "(416) 555-0100", "page_size": 5,
        })
        self.assertEqual(queue.status_code, 200)
        self.assertEqual(queue.data["count"], 1)
        self.assertEqual(queue.data["metrics"]["under_review"], 1)
        self.assertEqual(queue.data["metrics"]["pending"], 0)
        exported = self.client.get("/api/admin/cleaner-applications/?export=csv&area=york")
        self.assertContains(exported, self.credentials["email"])
        self.assertContains(exported, "UNDER_REVIEW")
        self.assertEqual(self.post(path, {"decision": "approve"}).status_code, 400)
        approved = self.post(path, {"decision": "approve", "background_verified": True})
        self.assertEqual(approved.status_code, 200, approved.data)
        self.assertEqual(approved.data["status"], CleanerProfile.Status.APPROVED)
        self.assertEqual(application.cleaner.dispatch.zones, ["toronto", "york"])
        self.assertEqual(application.cleaner.verifications.get().status, CleanerVerification.Status.VERIFIED)
        self.assertEqual(self.post(path, {"decision": "reject", "note": "Conflict"}).status_code, 409)
        self.client.credentials()
        signed_in = self.post("/api/login/", login)
        self.assertEqual(signed_in.status_code, 200)
        self.as_user(admin)
        self.assertEqual(self.post(path, {"decision": "suspend", "note": "Admin review"}).status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {signed_in.data['access']}")
        self.assertEqual(self.client.get("/api/me/").status_code, 401)
