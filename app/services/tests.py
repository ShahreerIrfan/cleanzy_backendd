from django.conf import settings
from rest_framework.test import APITestCase

from app.accounts.models import User
from app.accounts.services import issue_tokens


class CatalogTests(APITestCase):
    def login(self, role):
        user = User.objects.create_user(email=f"{role.lower()}@example.com", role=role)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_tokens(user)['access']}")

    def test_catalog_admin_create_edit_and_public_prices(self):
        self.login(User.Role.SUPER_ADMIN)
        headers = {"format": "json", "HTTP_ORIGIN": settings.APP_ORIGIN}
        addon = self.client.post("/api/admin/add-ons/", {
            "name": "Inside Oven", "slug": "inside-oven", "default_price": "25.00", "default_duration_minutes": 20,
        }, **headers)
        self.assertEqual(addon.status_code, 201, addon.data)
        add_on_id = addon.data["id"]
        service = {
            "name": "Deep Clean", "slug": "deep-clean", "base_price": "120.00", "duration_minutes": 180,
            "options": [{"add_on": add_on_id, "price_override": "20.00", "duration_override_minutes": 0}],
        }
        response = self.client.post("/api/admin/services/", service, **headers)
        self.assertEqual(response.status_code, 201, response.data)
        service_url = f"/api/admin/services/{response.data['id']}/"
        self.assertEqual(self.client.get("/api/services/").data[0]["options"][0]["price"], "20.00")
        self.assertEqual(self.client.get("/api/services/").data[0]["options"][0]["duration_minutes"], 0)
        self.assertEqual(self.client.patch(service_url, {"options": [{"add_on": add_on_id}] * 2}, **headers).status_code, 400)
        self.assertEqual(self.client.get("/api/services/").data[0]["options"][0]["price"], "20.00")
        updated = self.client.patch(service_url, {
            "base_price": "130.00", "options": [{"add_on": add_on_id, "price_override": None}],
        }, **headers)
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(self.client.get("/api/services/").data[0]["options"][0]["price"], "25.00")
        self.assertEqual(self.client.patch(f"/api/admin/add-ons/{add_on_id}/", {"is_active": False}, **headers).status_code, 200)
        self.assertEqual(self.client.get("/api/services/").data[0]["options"], [])
        self.assertEqual(len(self.client.get("/api/admin/services/").data[0]["options"]), 1)
        self.assertEqual(self.client.patch(service_url, {"is_active": False}, **headers).status_code, 200)
        self.assertEqual(self.client.get("/api/services/").data, [])

    def test_permissions_origin_and_strict_input(self):
        url = "/api/admin/services/"
        payload = {"name": "Standard", "slug": "standard", "base_price": "80.00", "duration_minutes": 90}
        headers = {"format": "json", "HTTP_ORIGIN": settings.APP_ORIGIN}
        self.assertEqual(self.client.get(url).status_code, 401)
        self.login(User.Role.OPERATIONS)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, payload, **headers).status_code, 403)
        self.login(User.Role.CUSTOMER)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.login(User.Role.SUPER_ADMIN)
        self.assertEqual(self.client.post(url, payload, format="json").status_code, 403)
        self.assertEqual(self.client.post(url, {**payload, "unexpected": True}, **headers).status_code, 400)
        self.assertEqual(self.client.post(url, {**payload, "duration_minutes": 0}, **headers).status_code, 400)
        self.assertEqual(self.client.post(url, {**payload, "base_price": "-1.00"}, **headers).status_code, 400)

    def test_detail_fields_auto_slug_and_category_search(self):
        self.login(User.Role.SUPER_ADMIN)
        headers = {"format": "json", "HTTP_ORIGIN": settings.APP_ORIGIN}
        payload = {
            "name": "Condo Reset",
            "base_price": "80.00",
            "duration_minutes": 60,
            "duration_max_minutes": 90,
            "summary": "Light kitchen and bath cleaning.",
            "image_url": "https://example.com/condo.webp",
            "image_alt": "Clean condo kitchen",
            "categories": ["condo"],
            "checklist": [{"title": "Kitchen", "items": ["Wipe counters"]}],
            "exclusions": ["Inside oven"],
        }
        created = self.client.post("/api/admin/services/", payload, **headers)
        self.assertEqual(created.status_code, 201, created.data)
        duplicate = self.client.post("/api/admin/services/", {**payload, "is_active": False}, **headers)
        self.assertEqual(duplicate.status_code, 201, duplicate.data)
        self.assertNotEqual(duplicate.data["slug"], created.data["slug"])
        service_id = created.data["id"]
        detail = "/api/services/condo-reset/"
        self.assertEqual(self.client.get(detail).data["checklist"], payload["checklist"])
        self.assertEqual(self.client.get(detail).data["image_url"], payload["image_url"])
        self.assertEqual(len(self.client.get("/api/services/?category=condo&search=kitchen").data), 1)
        self.assertEqual(self.client.get("/api/services/?category=commercial").data, [])
        self.assertEqual(self.client.get("/api/services/?category=invalid").status_code, 400)
        self.assertEqual(self.client.get(f"/api/services/{duplicate.data['slug']}/").status_code, 404)

        url = f"/api/admin/services/{service_id}/"
        self.assertEqual(self.client.patch(url, {"duration_minutes": 100}, **headers).status_code, 400)
        self.assertEqual(self.client.patch(url, {"image_url": "http://example.com/image.png"}, **headers).status_code, 400)
        renamed = self.client.patch(url, {"name": "Condo Reset Plus"}, **headers)
        self.assertEqual(renamed.data["slug"], "condo-reset")
        self.assertEqual(self.client.get(detail).data["name"], "Condo Reset Plus")
