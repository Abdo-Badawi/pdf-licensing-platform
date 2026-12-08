from __future__ import annotations

from datetime import timedelta

from django.test import Client, TestCase
from django.utils import timezone
from django.utils.translation import override

from accounts.models import Permission, User, UserPermission
from accounts.permissions import ensure_permissions
from customers.models import Customer
from licenses.models import License
from licenses.services import create_license
from tests.helpers import make_customer, make_license, make_partner, make_user


def grant(user, *codes):
    for code in codes:
        UserPermission.objects.create(user=user, permission=Permission.objects.get(code=code))
    return user


class ScopeAndPermissionTests(TestCase):
    def setUp(self):
        ensure_permissions()
        self.admin = make_user()
        self.partner_a = make_partner("Partner A", "PA")
        self.partner_b = make_partner("Partner B", "PB")
        self.customer_a = make_customer("Customer A", partner=self.partner_a, phone="01000000001")
        self.customer_b = make_customer("Customer B", partner=self.partner_b, phone="01000000002")
        self.license_a = make_license(self.customer_a, max_devices=2)
        self.license_b = make_license(self.customer_b, max_devices=2)
        self.client = Client()

    def test_scoped_staff_cannot_read_other_partner(self):
        staff = User.objects.create_user(username="staff", email="staff@example.com", password="Staff!23456789")
        grant(staff, "customers.view", "licenses.view")
        staff.partner_scopes.create(partner=self.partner_a)
        self.client.force_login(staff)

        response = self.client.get(f"/customers/{self.customer_b.id}/")
        self.assertEqual(response.status_code, 403)
        response = self.client.get(f"/licenses/{self.license_b.id}/")
        self.assertEqual(response.status_code, 403)
        response = self.client.get("/customers/")
        self.assertContains(response, "Customer A")
        self.assertNotContains(response, "Customer B")

    def test_view_only_account_cannot_post(self):
        viewer = User.objects.create_user(username="viewer", email="viewer@example.com", password="Viewer!23456789")
        grant(viewer, "customers.view", "licenses.view")
        self.client.force_login(viewer)
        response = self.client.post(
            "/customers/new/",
            {"name_en": "Should Not Exist", "phone": "01234567890", "partner": "", "status": "active"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(Customer.objects.filter(name_en="Should Not Exist").exists())

    def test_partner_user_cannot_see_activation_code_or_other_scope(self):
        partner_user = User.objects.create_user(
            username="partneruser",
            email="partner@example.com",
            password="Partner!23456789",
            account_type=User.AccountType.PARTNER,
            partner=self.partner_a,
        )
        grant(partner_user, "customers.view", "licenses.view", "devices.view")
        self.client.force_login(partner_user)

        response = self.client.get(f"/licenses/{self.license_a.id}/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.license_a.activation_code.encode(), response.content)
        response = self.client.get(f"/customers/{self.customer_b.id}/")
        self.assertEqual(response.status_code, 403)
        response = self.client.get("/licenses/")
        self.assertContains(response, "Customer A")
        self.assertNotContains(response, "Customer B")

    def test_last_super_admin_cannot_disable_self(self):
        self.admin.last_stepup_at = timezone.now()
        self.admin.save(update_fields=["last_stepup_at"])
        self.client.force_login(self.admin)
        response = self.client.post(f"/accounts/users/{self.admin.id}/toggle/")
        self.assertEqual(response.status_code, 302)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_license_code_requires_explicit_permission(self):
        staff = User.objects.create_user(username="staff2", email="staff2@example.com", password="Staff!23456789")
        grant(staff, "licenses.view")
        self.client.force_login(staff)
        response = self.client.get(f"/licenses/{self.license_a.id}/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(self.license_a.activation_code.encode(), response.content)
        # With code permission the full code is visible.
        grant(staff, "license_codes.view")
        response = self.client.get(f"/licenses/{self.license_a.id}/")
        self.assertContains(response, self.license_a.activation_code)

    def test_arabic_language_switch_and_bilingual_data(self):
        with override("ar"):
            self.assertEqual(self.partner_a.name_localized, "Partner A")  # falls back when Arabic is empty
        self.partner_a.name_ar = "الشريك أ"
        self.partner_a.save(update_fields=["name_ar"])
        with override("ar"):
            self.assertEqual(self.partner_a.name_localized, "الشريك أ")
        self.client.force_login(self.admin)
        self.client.get("/i18n/setlang/?language=ar&next=/")
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'dir="rtl"')

    def test_scoped_staff_cannot_create_partner_or_unscoped_customer(self):
        staff = User.objects.create_user(username="scoped", email="scoped@example.com", password="Staff!23456789")
        grant(staff, "partners.create", "customers.create", "customers.view")
        staff.partner_scopes.create(partner=self.partner_a)
        staff.last_stepup_at = timezone.now()
        staff.save(update_fields=["last_stepup_at"])
        self.client.force_login(staff)

        response = self.client.get("/partners/new/")
        self.assertEqual(response.status_code, 403)

        # With a single partner scope the partner is forced, so a blank partner
        # cannot create a direct (out-of-scope) customer.
        response = self.client.post(
            "/customers/new/",
            {"name_en": "Forced Scope Customer", "phone": "01234567891", "partner": "", "status": "active"},
        )
        self.assertEqual(response.status_code, 302)
        forced = Customer.objects.get(name_en="Forced Scope Customer")
        self.assertEqual(forced.partner_id, self.partner_a.id)

        response = self.client.post(
            "/customers/new/",
            {"name_en": "Scoped Customer", "phone": "01234567892", "partner": str(self.partner_a.id), "status": "active"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Customer.objects.filter(name_en="Scoped Customer", partner=self.partner_a).exists())

    def test_mfa_page_renders_standalone_auth_shell(self):
        self.admin.mfa_enabled = True
        self.admin.set_mfa_secret("JBSWY3DPEHPK3PXP")
        self.admin.save()
        self.client.force_login(self.admin)
        session = self.client.session
        session["_mfa_verified"] = False
        session.save()
        response = self.client.get("/accounts/mfa/")
        self.assertEqual(response.status_code, 200, getattr(response, "url", ""))
        self.assertContains(response, "auth-shell")
        self.assertContains(response, "Two-factor authentication")

    def test_step_up_is_required_for_sensitive_account_page(self):
        self.admin.last_stepup_at = None
        self.admin.save(update_fields=["last_stepup_at"])
        self.client.force_login(self.admin)
        response = self.client.get("/accounts/users/new/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/step-up/", response.url)

    def test_anonymous_protected_route_redirects_to_login(self):
        response = self.client.get("/licenses/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_step_up_resumes_a_post_action(self):
        self.admin.last_stepup_at = None
        self.admin.save(update_fields=["last_stepup_at"])
        self.client.force_login(self.admin)
        target = f"/licenses/{self.license_a.id}/revoke/"
        response = self.client.post(target)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/step-up/", response.url)
        response = self.client.post(
            "/accounts/step-up/",
            {"password": "Admin!23456789", "next": target},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "data-autosubmit")
        continue_url = response.context["action"]
        response = self.client.post(continue_url)
        self.assertEqual(response.status_code, 302)
        self.license_a.refresh_from_db()
        self.assertEqual(self.license_a.status, License.Status.REVOKED)

    def test_license_edit_rejects_zero_devices(self):
        self.admin.last_stepup_at = timezone.now()
        self.admin.save(update_fields=["last_stepup_at"])
        self.client.force_login(self.admin)
        response = self.client.post(
            f"/licenses/{self.license_a.id}/edit/",
            {
                "name_en": self.license_a.name_en,
                "name_ar": self.license_a.name_ar,
                "max_devices": 0,
                "notes_en": "",
                "notes_ar": "",
                "expiry_timezone": self.license_a.expiry_timezone,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.license_a.refresh_from_db()
        self.assertGreaterEqual(self.license_a.max_devices, 1)
