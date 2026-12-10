from rest_framework.test import APITestCase

from app.accounts.models import CleanerProfile, User
from app.accounts.services import issue_tokens


class AdminOverviewTests(APITestCase):
    def test_counts_are_live_and_require_a_portal_role(self):
        customer = User.objects.create_user(phone_number="+14165550101")
        admin = User.objects.create_user(email="ops@example.com", role=User.Role.OPERATIONS)
        online = User.objects.create_user(email="online@example.com", role=User.Role.CLEANER)
        pending = User.objects.create_user(email="pending@example.com", role=User.Role.CLEANER)
        profile = CleanerProfile.objects.create(
            user=online, approval_status=CleanerProfile.Status.APPROVED, is_online=True,
        )
        CleanerProfile.objects.create(user=pending, is_online=True)
        path = "/api/admin/dashboard/overview/"

        self.assertEqual(self.client.get(path).status_code, 401)
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + issue_tokens(customer)["access"])
        self.assertEqual(self.client.get(path).status_code, 403)
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + issue_tokens(admin)["access"])
        initial = self.client.get(path).json()
        self.assertEqual(initial["customers"], 1)
        self.assertEqual(initial["active_cleaners"], 1)
        self.assertEqual(initial["total_bookings"], 0)
        self.assertEqual(initial["recent_bookings"], [])
        profile.is_online = False
        profile.save(update_fields=["is_online"])
        self.assertEqual(self.client.get(path).json()["active_cleaners"], 0)
