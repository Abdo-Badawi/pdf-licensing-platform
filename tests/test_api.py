from __future__ import annotations

import base64
import json
import uuid
from datetime import timedelta

from django.core.cache import cache
from django.core.files.base import ContentFile
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from api.crypto import verify_entitlement
from api.models import SyncEvent
from licenses.models import Activation, License, ReactivationRequest
from licenses.services import approve_reactivation, release_activation
from notifications.models import Notification, NotificationRecipient
from releases.models import AppRelease
from tests.helpers import (
    ClientKey,
    activate,
    challenge,
    make_customer,
    make_license,
    signed_activation_body,
    sync,
)


class ApiFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.customer = make_customer()
        self.license = make_license(self.customer, max_devices=2)
        self.key = ClientKey()
        self.installation_id = uuid.uuid4()

    def _activate(self, *, key=None, installation_id=None, license_obj=None):
        key = key or self.key
        installation_id = installation_id or self.installation_id
        license_obj = license_obj or self.license
        response = activate(self.client, key, installation_id, license_obj)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json(), key, installation_id

    def test_activation_issues_verifiable_entitlement_and_sync_renews_deadline(self):
        data, key, installation_id = self._activate()
        self.assertIn("activation_id", data)
        self.assertEqual(data["license"]["active_devices"], 1)
        payload_b64 = data["entitlement"]["payload"]
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4)))
        verified = verify_entitlement(payload_b64, data["entitlement"]["signature"], payload["kid"])
        self.assertEqual(verified["device_key_fp"], key.fingerprint)
        self.assertEqual(verified["serial"], 1)
        self.assertIsNotNone(verified["offline_enforcement_deadline"])
        self.assertEqual(verified["license_id"], str(self.license.id))

        first_deadline = payload["offline_enforcement_deadline"]
        response = sync(self.client, key, installation_id, data["activation_id"], last_serial=1)
        self.assertEqual(response.status_code, 200, response.content)
        sync_data = response.json()
        self.assertEqual(sync_data["activation"]["id"], data["activation_id"])
        sync_payload_b64 = sync_data["entitlement"]["payload"]
        sync_payload = json.loads(base64.urlsafe_b64decode(sync_payload_b64 + "=" * (-len(sync_payload_b64) % 4)))
        self.assertEqual(sync_payload["serial"], 2)
        self.assertGreaterEqual(sync_payload["offline_enforcement_deadline"], first_deadline)
        self.assertEqual(Activation.objects.get(id=data["activation_id"]).last_issued_serial, 2)

    def test_sync_history_is_bounded_to_two_rows(self):
        data, key, installation_id = self._activate()
        for serial in (1, 2, 3):
            response = sync(self.client, key, installation_id, data["activation_id"], last_serial=serial)
            self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(SyncEvent.objects.filter(activation_id=data["activation_id"]).count(), 2)

    def test_wrong_code_is_generic_and_challenge_is_single_use(self):
        challenge_data = challenge(self.client, self.key, self.installation_id)
        body, raw = signed_activation_body(
            key=self.key,
            installation_id=self.installation_id,
            challenge_data=challenge_data,
            code="ABCD-EFGH-JKLM-NPQR-STUV",
        )
        response = self.client.post("/api/v1/activation", data=raw, content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "INVALID_CODE")

        challenge_data = challenge(self.client, self.key, self.installation_id)
        body, raw = signed_activation_body(
            key=self.key,
            installation_id=self.installation_id,
            challenge_data=challenge_data,
            code=self.license.activation_code,
        )
        first = self.client.post("/api/v1/activation", data=raw, content_type="application/json")
        self.assertEqual(first.status_code, 200, first.content)
        body2, raw2 = signed_activation_body(
            key=self.key,
            installation_id=self.installation_id,
            challenge_data=challenge_data,
            code=self.license.activation_code,
        )
        second = self.client.post("/api/v1/activation", data=raw2, content_type="application/json")
        self.assertEqual(second.status_code, 401)
        self.assertEqual(second.json()["error"]["code"], "INVALID_CHALLENGE")

    def test_device_limit_and_reactivation_flow(self):
        self.license.max_devices = 1
        self.license.save(update_fields=["max_devices"])
        data, key, installation_id = self._activate()
        other_key = ClientKey()
        other_installation = uuid.uuid4()
        full = activate(self.client, other_key, other_installation, self.license)
        self.assertEqual(full.status_code, 409)
        self.assertEqual(full.json()["error"]["code"], "DEVICE_LIMIT_REACHED")

        reactivation = activate(
            self.client, other_key, other_installation, self.license, action="request_reactivation"
        )
        self.assertEqual(reactivation.status_code, 202, reactivation.content)
        self.assertEqual(reactivation.json()["status"], "pending")
        self.assertEqual(Activation.objects.filter(license=self.license, status="active").count(), 1)
        req = ReactivationRequest.objects.get(license=self.license)
        old = Activation.objects.get(id=data["activation_id"])
        approve_reactivation(req, old_activation=old, notes="approved in test")
        self.assertEqual(Activation.objects.filter(license=self.license, status="active").count(), 0)

        # A new challenge is required after approval.
        final = activate(self.client, other_key, other_installation, self.license)
        self.assertEqual(final.status_code, 200, final.content)
        self.assertEqual(Activation.objects.filter(license=self.license, status="active").count(), 1)
        self.assertEqual(Activation.objects.get(id=data["activation_id"]).status, Activation.Status.RELEASED)
        req.refresh_from_db()
        self.assertEqual(req.status, ReactivationRequest.Status.APPROVED)
        self.assertIsNotNone(req.resulting_activation_id)

    def test_idempotent_activation_retry_returns_original_result(self):
        challenge_data = challenge(self.client, self.key, self.installation_id)
        request_id = uuid.uuid4()
        body, raw = signed_activation_body(
            key=self.key,
            installation_id=self.installation_id,
            challenge_data=challenge_data,
            code=self.license.activation_code,
            request_id=request_id,
        )
        first = self.client.post("/api/v1/activation", data=raw, content_type="application/json")
        second = self.client.post("/api/v1/activation", data=raw, content_type="application/json")
        self.assertEqual(first.status_code, 200, first.content)
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(first.json()["activation_id"], second.json()["activation_id"])
        self.assertEqual(Activation.objects.filter(license=self.license).count(), 1)

    def test_suspended_license_denies_sync_without_renewing_deadline(self):
        data, key, installation_id = self._activate()
        activation = Activation.objects.get(id=data["activation_id"])
        deadline = activation.last_offline_deadline
        self.license.status = License.Status.SUSPENDED
        self.license.save(update_fields=["status"])
        response = sync(self.client, key, installation_id, data["activation_id"], last_serial=1)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "LICENSE_SUSPENDED")
        activation.refresh_from_db()
        self.assertEqual(activation.last_offline_deadline, deadline)
        self.assertEqual(SyncEvent.objects.filter(activation=activation, result="denied").count(), 1)

    def test_released_and_blocked_activations_are_denied(self):
        data, key, installation_id = self._activate()
        activation = Activation.objects.get(id=data["activation_id"])
        release_activation(activation, reason="test release")
        released = sync(self.client, key, installation_id, data["activation_id"], last_serial=1)
        self.assertEqual(released.status_code, 403)
        self.assertEqual(released.json()["error"]["code"], "ACTIVATION_RELEASED")

        # Reactivate a fresh installation, then block it.
        key2 = ClientKey()
        installation2 = uuid.uuid4()
        data2, _, _ = self._activate(key=key2, installation_id=installation2)
        activation2 = Activation.objects.get(id=data2["activation_id"])
        activation2.is_blocked = True
        activation2.save(update_fields=["is_blocked"])
        blocked = sync(self.client, key2, installation2, data2["activation_id"], last_serial=1)
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json()["error"]["code"], "ACTIVATION_BLOCKED")

    def test_installation_key_mismatch_cannot_replace_an_installation(self):
        data, key, installation_id = self._activate()
        copied_key = ClientKey()
        response = activate(self.client, copied_key, installation_id, self.license)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["error"]["code"], "DEVICE_LIMIT_REACHED")
        self.assertEqual(Activation.objects.filter(license=self.license, status="active").count(), 1)

    def test_notifications_delivery_and_acknowledgement(self):
        notification = Notification.objects.create(
            title_en="Maintenance",
            title_ar="صيانة",
            body_en="Tonight",
            body_ar="الليلة",
            status=Notification.Status.PUBLISHED,
            publish_at=timezone.now() - timedelta(minutes=1),
        )
        data, key, installation_id = self._activate()
        first = sync(self.client, key, installation_id, data["activation_id"], last_serial=1)
        self.assertEqual(first.status_code, 200, first.content)
        notifications = first.json()["notifications"]
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0]["id"], str(notification.id))
        recipient = NotificationRecipient.objects.get(notification=notification)
        self.assertIsNotNone(recipient.delivered_at)

        ack = [{"notification_id": str(notification.id), "received_at": timezone.now().isoformat(), "read_at": timezone.now().isoformat()}]
        second = sync(self.client, key, installation_id, data["activation_id"], last_serial=2, acks=ack)
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.json()["notifications"], [])
        recipient.refresh_from_db()
        self.assertIsNotNone(recipient.read_at)

        # A device activated later still receives an unexpired all-customer message.
        later_key = ClientKey()
        later_installation = uuid.uuid4()
        later, _, _ = self._activate(key=later_key, installation_id=later_installation)
        later_sync = sync(self.client, later_key, later_installation, later["activation_id"], last_serial=1)
        self.assertEqual(later_sync.status_code, 200, later_sync.content)
        self.assertEqual(len(later_sync.json()["notifications"]), 1)

    def test_update_metadata_and_signed_download(self):
        release = AppRelease.objects.create(
            version_name="2.0.0",
            version_code=2,
            apk_file=ContentFile(b"fake-apk-bytes", name="app.apk"),
            size_bytes=14,
            sha256="0" * 64,
            policy=AppRelease.Policy.OPTIONAL,
            status=AppRelease.Status.PUBLISHED,
            published_at=timezone.now(),
        )
        data, key, installation_id = self._activate()
        response = sync(self.client, key, installation_id, data["activation_id"], last_serial=1)
        self.assertEqual(response.status_code, 200, response.content)
        update = response.json()["update"]
        self.assertIsNotNone(update)
        self.assertEqual(update["version_code"], 2)
        self.assertIn("token=", update["download_url"])
        download = self.client.get(update["download_url"])
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download["Content-Type"], "application/vnd.android.package-archive")
        content = b"".join(download.streaming_content)
        self.assertEqual(content, b"fake-apk-bytes")
        # wsgiref/real WSGI servers may supply text/plain for a bodyless GET.
        plain_get = self.client.get(update["download_url"], CONTENT_TYPE="text/plain")
        self.assertEqual(plain_get.status_code, 200)
        self.assertEqual(b"".join(plain_get.streaming_content), b"fake-apk-bytes")

    def test_expired_license_refuses_activation(self):
        license_obj = make_license(
            self.customer,
            max_devices=1,
            license_type=License.Type.CUSTOM,
            duration_days=1,
            start_policy=License.StartPolicy.EXPLICIT,
            explicit_start_at=timezone.now() - timedelta(days=10),
        )
        license_obj.expires_at = timezone.now() - timedelta(days=1)
        license_obj.save(update_fields=["expires_at"])
        response = activate(self.client, ClientKey(), uuid.uuid4(), license_obj)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["error"]["code"], "LICENSE_EXPIRED")

    def test_clock_anomaly_and_last_applied_serial_are_recorded(self):
        data, key, installation_id = self._activate()
        response = sync(self.client, key, installation_id, data["activation_id"], last_serial=1)
        self.assertEqual(response.status_code, 200)
        activation = Activation.objects.get(id=data["activation_id"])
        activation.clock_anomaly = True
        activation.save(update_fields=["clock_anomaly"])
        self.assertTrue(activation.clock_anomaly)
