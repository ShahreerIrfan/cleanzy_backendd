import json
from io import BytesIO
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image
from rest_framework.test import APITestCase

from app.accounts.models import User
from app.accounts.services import issue_tokens

from .models import ServiceCategory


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
            "description": '<p data-extra="extra">Light <strong>cleaning</strong></p><script>ignored</script>',

            "category": ServiceCategory.objects.get(slug="condo").pk,
            "checklist": [{"title": "Kitchen", "items": ["Wipe counters"]}],
        }
        created = self.client.post("/api/admin/services/", payload, **headers)
        self.assertEqual(created.status_code, 201, created.data)
        duplicate = self.client.post("/api/admin/services/", {**payload, "is_active": False}, **headers)
        self.assertEqual(duplicate.status_code, 201, duplicate.data)
        self.assertNotEqual(duplicate.data["slug"], created.data["slug"])
        service_id = created.data["id"]
        detail = "/api/services/condo-reset/"
        self.assertEqual(self.client.get(detail).data["description"], "<p>Light <strong>cleaning</strong></p>")
        self.assertEqual(created.data["description"], "<p>Light <strong>cleaning</strong></p>")
        self.assertEqual(self.client.get(detail).data["checklist"], payload["checklist"])
        self.assertEqual(self.client.get(detail).data["category"]["slug"], "condo")
        self.assertEqual(len(self.client.get("/api/services/?category=condo&search=kitchen").data), 1)
        self.assertEqual(self.client.get("/api/services/?category=commercial").data, [])
        self.assertEqual(self.client.get("/api/services/?category=invalid").status_code, 400)
        self.assertEqual(self.client.get(f"/api/services/{duplicate.data['slug']}/").status_code, 404)

        url = f"/api/admin/services/{service_id}/"
        self.assertEqual(self.client.patch(url, {"duration_minutes": 100}, **headers).status_code, 400)
        renamed = self.client.patch(url, {"name": "Condo Reset Plus"}, **headers)
        self.assertEqual(renamed.data["slug"], "condo-reset")
        self.assertEqual(self.client.get(detail).data["name"], "Condo Reset Plus")

    def test_category_management_and_cover_upload(self):
        self.login(User.Role.SUPER_ADMIN)
        origin = {"HTTP_ORIGIN": settings.APP_ORIGIN}
        category = self.client.post("/api/admin/service-categories/", {"name": "Move specialists"}, format="json", **origin)
        self.assertEqual(category.status_code, 201, category.data)
        category_id = category.data["id"]
        payload = {"name": "Pack and Move", "category": category_id, "base_price": "149", "duration_minutes": 180}
        original = BytesIO()
        Image.new("RGB", (100, 60), "blue").save(original, "PNG")

        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            invalid = self.client.post("/api/admin/services/", {
                "payload": json.dumps(payload), "image": SimpleUploadedFile("cover.png", b"not an image"),
            }, format="multipart", **origin)
            self.assertEqual(invalid.status_code, 400)
            response = self.client.post("/api/admin/services/", {
                "payload": json.dumps(payload), "image": SimpleUploadedFile("cover.png", original.getvalue()),
            }, format="multipart", **origin)
            self.assertEqual(response.status_code, 201, response.data)
            self.assertIn("/media/services/", response.data["image_url"])
            self.assertTrue(response.data["image_url"].endswith(".webp"))
            self.assertEqual(response.data["image_alt"], "Pack and Move")
            url = f"/api/admin/services/{response.data['id']}/"
            with self.captureOnCommitCallbacks(execute=True):
                removed = self.client.patch(url, {"remove_image": True}, format="json", **origin)
            self.assertEqual(removed.data["image_url"], "")
            self.client.patch(f"/api/admin/service-categories/{category_id}/", {"is_active": False}, format="json", **origin)
            self.assertEqual(self.client.get("/api/services/pack-and-move/").status_code, 404)

    def test_service_gallery_limit_public_visibility_and_removal(self):
        self.login(User.Role.SUPER_ADMIN)
        origin = {"HTTP_ORIGIN": settings.APP_ORIGIN}
        payload = {"name": "Gallery clean", "base_price": "100.00", "duration_minutes": 120}
        original = BytesIO()
        Image.new("RGB", (100, 60), "green").save(original, "PNG")

        def photos(count):
            return [SimpleUploadedFile(f"photo-{i}.png", original.getvalue()) for i in range(count)]

        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            created = self.client.post("/api/admin/services/", {
                "payload": json.dumps(payload), "gallery": photos(6),
            }, format="multipart", **origin)
            self.assertEqual(created.status_code, 201, created.data)
            self.assertEqual(len(created.data["gallery"]), 6)
            first, second = created.data["gallery"][:2]
            url = f"/api/admin/services/{created.data['id']}/"
            public = "/api/services/gallery-clean/"
            self.assertEqual(self.client.get(public).data["gallery"], created.data["gallery"])
            too_many = self.client.patch(url, {"payload": "{}", "gallery": photos(1)}, format="multipart", **origin)
            self.assertEqual(too_many.status_code, 400)
            alien = self.client.patch(url, {"remove_gallery": [first["id"] + 1000]}, format="json", **origin)
            self.assertEqual(alien.status_code, 400)
            with self.captureOnCommitCallbacks(execute=True):
                replaced = self.client.patch(url, {
                    "payload": json.dumps({"remove_gallery": [first["id"]]}), "gallery": photos(1),
                }, format="multipart", **origin)
            self.assertEqual(replaced.status_code, 200, replaced.data)
            self.assertEqual(len(replaced.data["gallery"]), 6)
            self.assertEqual(replaced.data["gallery"][0], second)
            self.assertNotIn(first, replaced.data["gallery"])
