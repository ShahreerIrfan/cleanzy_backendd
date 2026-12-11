from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.utils import timezone
from rest_framework.test import APITestCase

from app.accounts.models import CleanerProfile, CleanerVerification, User
from app.accounts.services import issue_tokens
from app.services.models import Service

from .models import Booking, BookingAssignment, Provider, Variant


class BookingDispatchTests(APITestCase):
    def setUp(self):
        self.customer = User.objects.create_user(email="buyer@example.com", password="booking-test-123", first_name="Buyer")
        self.admin = User.objects.create_user(email="admin@example.com", role=User.Role.SUPER_ADMIN)
        self.first = self.provider("first@example.com", crew=3)
        self.second = self.provider("second@example.com", crew=2)
        service = Service.objects.create(name="Clean", slug="clean", base_price=100, duration_minutes=120,
                                         checklist=[{"title": "Kitchen", "items": ["Counters"]}])
        self.clean = Variant.objects.create(service=service, name="Condo", kind=Variant.Kind.CLEANING,
                                            price=100, payout=70, duration_minutes=120, is_active=True)
        self.move = Variant.objects.create(service=service, name="Moving", kind=Variant.Kind.MOVING,
                                            price=549, duration_minutes=180, crew_size=3, is_active=True)

    def provider(self, email, crew):
        user = User.objects.create_user(email=email, role=User.Role.CLEANER)
        profile = CleanerProfile.objects.create(user=user, approval_status=CleanerProfile.Status.APPROVED)
        CleanerVerification.objects.create(
            cleaner=profile, check_type=CleanerVerification.Check.BACKGROUND_CHECK,
            status=CleanerVerification.Status.VERIFIED,
        )
        Provider.objects.create(cleaner=profile, zones=["toronto", "york"], cleaning=True, truck=True, crew_size=crew)
        return user

    def login(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_tokens(user)['access']}")

    def post(self, path, data):
        return self.client.post(path, data, format="json", HTTP_ORIGIN=settings.APP_ORIGIN)

    def action(self, pk, action, **kwargs):
        return self.post(f"/api/bookings/{pk}/action/", {"action": action, **kwargs})

    def booking(self, variant, **extra):
        return {
            "request_key": str(uuid4()), "variant": variant.pk, "zone": "toronto",
            "address": "Private address", "scheduled_at": (timezone.now() + timedelta(days=8)).isoformat(),
            **extra,
        }

    def test_cleaning_quote_dispatch_privacy_and_completion(self):
        self.login(self.customer)
        payload = self.booking(self.clean)
        estimate = self.post("/api/bookings/quote/", payload)
        self.assertEqual(estimate.data["subtotal"], "100.00")
        request = self.post("/api/bookings/", {**payload, "expected_subtotal": "100.00"})
        self.assertEqual(request.status_code, 201, request.data)
        self.assertEqual(self.post("/api/bookings/", payload).status_code, 200)
        self.assertEqual(Booking.objects.count(), 1)
        pk = request.data["id"]
        self.assertEqual(request.data["status"], "offered")
        self.login(self.first)
        offer = self.client.get("/api/bookings/").data[0]
        self.assertNotIn("address", offer)
        self.assertNotIn("customer_name", offer)
        self.assertNotIn("subtotal", offer)
        accepted = self.action(pk, "accept")
        self.assertEqual(accepted.data["status"], "offered")
        self.assertEqual(accepted.data["offer_status"], "accepted")
        self.assertNotIn("address", accepted.data)
        self.assertEqual(self.action(pk, "assign", provider=self.first.cleaner_profile.dispatch.pk).status_code, 403)
        self.login(self.second)
        self.assertEqual(self.action(pk, "accept").data["offer_status"], "accepted")
        self.login(self.admin)
        queue = self.client.get("/api/admin/bookings/", {"queue": "attention", "search": pk})
        self.assertEqual(queue.data["total"], 1)
        self.assertEqual(len(queue.data["items"][0]["candidate_ids"]), 2)
        assigned = self.action(pk, "assign", provider=self.first.cleaner_profile.dispatch.pk)
        self.assertEqual(assigned.data["address"], "Private address")
        history = self.client.get(f"/api/admin/bookings/{pk}/history/").data
        self.assertEqual(history["events"][0]["type"], "assigned")
        self.assertEqual(len(history["assignments"]), 1)
        self.login(self.second)
        self.assertEqual(self.action(pk, "accept").status_code, 404)
        self.login(self.first)
        self.assertEqual(self.action(pk, "advance").data["status"], "en_route")
        self.assertTrue(self.action(pk, "help").data["help_requested_at"])
        self.assertEqual(self.action(pk, "advance").data["status"], "active")
        self.assertEqual(self.action(pk, "advance").status_code, 400)
        self.assertEqual(self.action(pk, "advance", completed=[0]).data["status"], "complete")
        self.assertFalse(BookingAssignment.objects.filter(booking_id=pk, ended_at__isnull=True).exists())

    def test_moving_review_approval_and_truck_crew_eligibility(self):
        self.login(self.customer)
        request = self.post("/api/bookings/", self.booking(
            self.move, destination="Drop-off", destination_zone="york", distance_km="14.00",
        ))
        self.assertEqual(request.status_code, 201, request.data)
        self.assertEqual(request.data["subtotal"], "553.00")
        self.assertEqual(request.data["status"], "review")
        pk = request.data["id"]
        self.assertEqual(self.action(pk, "release", payout="400.00").status_code, 403)
        self.login(self.admin)
        self.assertEqual(self.action(pk, "release", payout="400.00", adjustment="20.00", reason="Materials").data["status"], "approval")
        self.login(self.customer)
        self.assertEqual(self.action(pk, "approve").data["status"], "offered")
        self.login(self.second)
        self.assertEqual(self.client.get("/api/bookings/").data, [])
        self.login(self.first)
        self.assertEqual(len(self.client.get("/api/bookings/").data), 1)
        self.action(pk, "accept")
        self.login(self.admin)
        self.assertEqual(self.action(pk, "assign", provider=self.first.cleaner_profile.dispatch.pk).status_code, 200)
        self.login(self.first)
        for state in ("en_route", "active", "in_transit", "complete"):
            self.assertEqual(self.action(pk, "advance").data["status"], state)

    def test_rejects_short_notice_and_blocks_unverified_provider(self):
        CleanerVerification.objects.filter(cleaner__user=self.first).delete()
        self.login(self.customer)
        too_soon = (timezone.now() + timedelta(days=2)).isoformat()
        self.assertEqual(self.post("/api/bookings/", self.booking(self.clean, scheduled_at=too_soon)).status_code, 400)
        self.assertEqual(self.post("/api/bookings/", self.booking(self.clean, expected_subtotal="80.00")).status_code, 409)
        confirmed = self.post("/api/bookings/", self.booking(self.clean))
        self.assertEqual(confirmed.status_code, 201)
        self.login(self.first)
        self.assertEqual(self.client.get("/api/bookings/").data, [])

    def test_assignment_rechecks_overlap_and_reschedule_requires_fresh_acceptance(self):
        scheduled = timezone.now() + timedelta(days=8)
        self.login(self.customer)
        first_id, second_id = [
            self.post("/api/bookings/", self.booking(self.clean, scheduled_at=scheduled.isoformat())).data["id"]
            for _ in range(2)
        ]
        provider_id = self.first.cleaner_profile.dispatch.pk
        self.login(self.first)
        self.assertEqual(self.client.get("/api/admin/bookings/").status_code, 403)
        for pk in (first_id, second_id):
            self.assertEqual(self.action(pk, "accept").data["offer_status"], "accepted")
        self.login(self.admin)
        self.assertEqual(self.action(first_id, "assign", provider=provider_id).status_code, 200)
        self.assertEqual(self.action(second_id, "assign", provider=provider_id).status_code, 409)
        updated = self.action(first_id, "reschedule", scheduled_at=(scheduled + timedelta(days=1)).isoformat())
        self.assertEqual(updated.data["status"], "offered")
        self.assertEqual(updated.data["candidate_ids"], [])
        self.assertEqual(self.action(first_id, "assign", provider=provider_id).status_code, 409)
        self.assertEqual(self.action(second_id, "assign", provider=provider_id).status_code, 200)

    def test_dispatch_respects_service_skills_and_availability(self):
        start = timezone.now() + timedelta(days=8)
        first_provider = self.first.cleaner_profile.dispatch
        first_provider.service_skills.create(service=Service.objects.create(
            name="Other service", slug="other-service", base_price=120, duration_minutes=120,
        ))
        self.login(self.second)
        schedule = self.post("/api/provider/availability/windows/", {"windows": [{
            "starts_at": (start + timedelta(hours=1)).isoformat(),
            "ends_at": (start + timedelta(hours=3)).isoformat(),
        }]})
        self.assertEqual(schedule.status_code, 200)
        self.login(self.customer)
        pk = self.post("/api/bookings/", self.booking(self.clean, scheduled_at=start.isoformat())).data["id"]
        self.assertFalse(Booking.objects.get(pk=pk).offers.exists())
        self.login(self.second)
        self.post("/api/provider/availability/windows/", {"windows": [{
            "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(hours=3)).isoformat(),
        }]})
        self.login(self.admin)
        dispatch = self.action(pk, "dispatch")
        self.assertEqual(
            [offer["provider_id"] for offer in dispatch.data["offers"]], [self.second.cleaner_profile.dispatch.pk],
        )

    def test_admin_compact_queue_search_and_protected_detail(self):
        self.login(self.customer)
        booking_id = self.post("/api/bookings/", self.booking(self.clean)).data["id"]
        detail_url = f"/api/admin/bookings/{booking_id}/"
        self.assertEqual(self.client.get(detail_url).status_code, 403)
        self.login(self.admin)
        for search in ("#"+str(booking_id)[:8].upper(), "Private address", self.customer.email):
            queue = self.client.get("/api/admin/bookings/", {"search": search, "compact": "true", "page_size": 4})
            self.assertEqual(queue.status_code, 200)
            self.assertEqual(queue.data["total"], 1)
            item = queue.data["items"][0]
            self.assertEqual(item["id"], booking_id)
            self.assertNotIn("address", item)
            self.assertNotIn("offers", item)
        self.assertEqual(self.client.get(detail_url).data["address"], "Private address")
        support = User.objects.create_user(email="support-bookings@example.com", role=User.Role.SUPPORT)
        self.login(support)
        self.assertNotIn("address", self.client.get(detail_url).data)
        self.assertEqual(self.client.get("/api/admin/bookings/", {"search": "Private address"}).data["total"], 0)

    def test_booking_slug_edits_and_internal_notes(self):
        self.login(self.customer)
        booking = self.post("/api/bookings/", self.booking(self.clean)).data
        booking_id = booking["id"]
        slug = booking["reference"]
        self.assertTrue(slug.startswith("bk-"))
        self.assertEqual(self.action(booking_id, "add_note", note="Staff only").status_code, 403)
        self.assertEqual(self.action(booking_id, "edit_details", address="Changed").status_code, 403)
        self.login(self.admin)
        slug_detail = self.client.get(f"/api/admin/bookings/{slug}/").data
        self.assertEqual(slug_detail["id"], booking_id)
        self.assertEqual(slug_detail["reference"], slug)
        self.assertEqual(self.action(booking_id, "edit_details", address="Updated service address").status_code, 200)
        self.assertEqual(self.action(booking_id, "add_note", note="Staff only").status_code, 200)
        history = self.client.get(f"/api/admin/bookings/{booking_id}/history/").data
        self.assertEqual(history["events"][0]["reason"], "Staff only")
        self.assertEqual(self.client.get(f"/api/admin/bookings/{slug}/").data["address"], "Updated service address")
        self.assertEqual(self.action(booking_id, "cancel").status_code, 200)
        self.assertEqual(self.action(booking_id, "edit_details", address="Too late").status_code, 409)
        self.login(self.customer)
        self.assertEqual(self.client.get(f"/api/admin/bookings/{slug}/").status_code, 403)
        self.assertNotIn("Staff only", str(self.client.get("/api/bookings/").data))

    def test_direct_assignment_admin_transitions_and_inbox(self):
        self.login(self.customer)
        pk = self.post("/api/bookings/", self.booking(self.clean)).data["id"]
        provider = self.first.cleaner_profile.dispatch.pk
        self.assertEqual(self.action(pk, "assign", provider=provider, manual=True, reason="Phone confirmed").status_code, 403)
        self.login(self.admin)
        self.assertEqual(self.action(pk, "assign", provider=provider, manual=True).status_code, 400)
        self.assertEqual(self.action(pk, "assign", provider=provider).status_code, 409)
        result = self.action(pk, "assign", provider=provider, manual=True, reason="Phone confirmed")
        self.assertEqual(result.data["status"], "assigned")
        self.assertEqual(self.action(pk, "admin_status", target_status="complete", reason="Skipped").status_code, 409)
        self.assertEqual(self.action(pk, "message", recipient="cleaner", note="Please use the service entrance.").status_code, 200)
        for status in ("en_route", "active", "complete"):
            self.assertEqual(self.action(pk, "admin_status", target_status=status, reason="Confirmed with cleaner").data["status"], status)
        self.assertFalse(BookingAssignment.objects.filter(booking_id=pk, ended_at__isnull=True).exists())
        self.login(self.first)
        messages = self.client.get("/api/bookings/inbox/").data
        original = next(item for item in messages if item["body"] == "Please use the service entrance.")
        self.assertEqual(self.post("/api/bookings/inbox/", {"reply_to": original["id"], "body": "Understood."}).status_code, 200)
        result = self.post("/api/bookings/inbox/", {"read_all": True})
        self.assertTrue(all(item["read_at"] for item in result.data))
        self.login(self.second)
        self.assertNotIn("Please use the service entrance.", str(self.client.get("/api/bookings/inbox/").data))
        self.assertEqual(self.post("/api/bookings/inbox/", {"reply_to": original["id"], "body": "Unauthorized."}).status_code, 404)
        self.login(self.admin)
        self.assertIn("Understood.", str(self.client.get(f"/api/admin/bookings/{pk}/messages/").data))

    def test_requote_and_finance_records_preserve_totals(self):
        self.login(self.customer)
        pk = self.post("/api/bookings/", self.booking(self.clean)).data["id"]
        self.login(self.admin)
        revision = self.action(pk, "revise_quote", variant=self.clean.pk, add_ons=[], adjustment="10.00", reason="Additional work")
        self.assertEqual(revision.data["status"], "approval")
        self.assertEqual(revision.data["subtotal"], "110.00")
        self.login(self.customer)
        self.assertEqual(self.action(pk, "approve").data["status"], "offered")
        self.login(self.admin)
        self.assertEqual(self.action(pk, "set_tax", tax="10.00").data["finance"]["total"], "120.00")
        fields = {"transaction_kind": "payment", "transaction_reference": "cash-1", "amount": "120.00"}
        for _ in range(2):
            self.assertEqual(self.action(pk, "record_transaction", **fields).data["finance"]["paid"], "120.00")
        self.assertEqual(self.action(pk, "record_transaction", transaction_kind="refund", transaction_reference="refund-1",
                                     amount="130.00").status_code, 400)
        self.assertEqual(self.action(pk, "record_transaction", transaction_kind="refund", transaction_reference="refund-1",
                                     amount="20.00").data["finance"]["refunded"], "20.00")
        self.assertEqual(self.action(pk, "revise_quote", variant=self.clean.pk, add_ons=[], reason="Too late").status_code, 409)
