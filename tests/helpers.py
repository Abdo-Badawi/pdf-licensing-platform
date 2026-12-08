from __future__ import annotations

import base64
import json
import uuid
from datetime import timedelta

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.utils import timezone

from accounts.models import User
from api.crypto import b64url_encode, canonical_json_bytes, proof_message, public_key_fingerprint
from customers.models import Customer
from licenses.models import License
from licenses.services import create_license
from partners.models import Partner


class ClientKey:
    def __init__(self):
        self.private = ec.generate_private_key(ec.SECP256R1())

    @property
    def public_b64(self) -> str:
        der = self.private.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        return base64.b64encode(der).decode("ascii")

    @property
    def fingerprint(self) -> str:
        return public_key_fingerprint(self.public_b64)

    def sign(self, message: bytes) -> str:
        signature = self.private.sign(message, ec.ECDSA(hashes.SHA256()))
        return b64url_encode(signature)


def make_user(username="admin", password="Admin!23456789", **kwargs):
    return User.objects.create_superuser(username=username, email=f"{username}@example.com", password=password, **kwargs)


def make_customer(name="Test Customer", partner=None, phone="01000000000"):
    return Customer.objects.create(name_en=name, phone=phone, partner=partner)


def make_partner(name="Partner", code="P1"):
    return Partner.objects.create(name_en=name, code=code)


def make_license(customer, *, max_devices=1, license_type=License.Type.LIFETIME, **kwargs):
    if "duration_days" in kwargs:
        kwargs["expiration_days"] = kwargs.pop("duration_days")
    if "explicit_expires_on" in kwargs:
        kwargs["expiration_date"] = kwargs.pop("explicit_expires_on")
    return create_license(
        customer=customer,
        name_en=kwargs.pop("name_en", "Test License"),
        license_type=license_type,
        max_devices=max_devices,
        **kwargs,
    )


def challenge(client, key: ClientKey, installation_id, *, algorithm="ECDSA_P256"):
    response = client.post(
        "/api/v1/auth/challenge",
        data=json.dumps(
            {
                "installation_id": str(installation_id),
                "public_key": key.public_b64,
                "algorithm": algorithm,
                "key_protection": "keystore",
            }
        ),
        content_type="application/json",
        HTTP_X_API_VERSION="1",
    )
    assert response.status_code == 200, response.content
    return response.json()


def signed_activation_body(*, key, installation_id, challenge_data, code, action="activate", request_id=None):
    body = {
        "request_id": str(request_id or uuid.uuid4()),
        "action": action,
        "activation_code": code,
        "installation_id": str(installation_id),
        "public_key": key.public_b64,
        "algorithm": "ECDSA_P256",
        "key_protection": "keystore",
        "challenge_id": challenge_data["challenge_id"],
        "nonce_signature": "placeholder",
        "app_version_name": "1.0.0",
        "app_version_code": 1,
        "device_time_utc": timezone.now().isoformat(),
        "identity_signals": [
            {"type": "android_id", "value": "abc123456789", "source": "Settings.Secure", "read_status": "ok"}
        ],
        "device_metadata": {
            "manufacturer": "Samsung",
            "model": "QM55",
            "product": "display",
            "android_release": "11",
            "android_sdk": 30,
            "build_fingerprint": "samsung/qm55",
            "display_name": "Lobby",
            "install_metadata": {},
        },
    }
    signing_body = canonical_json_bytes({**body, "nonce_signature": ""})
    message = proof_message(
        method="POST",
        path="/api/v1/activation",
        body=signing_body,
        challenge_id=challenge_data["challenge_id"],
        nonce=challenge_data["nonce"],
    )
    body["nonce_signature"] = key.sign(message)
    raw = canonical_json_bytes(body)
    return body, raw


def activate(client, key, installation_id, license_obj, *, action="activate", request_id=None):
    challenge_data = challenge(client, key, installation_id)
    body, raw = signed_activation_body(
        key=key,
        installation_id=installation_id,
        challenge_data=challenge_data,
        code=license_obj.activation_code,
        action=action,
        request_id=request_id,
    )
    response = client.post(
        "/api/v1/activation", data=raw, content_type="application/json", HTTP_X_API_VERSION="1"
    )
    return response


def signed_sync_body(*, key, installation_id, activation_id, challenge_data, last_serial=0, acks=None, update_state=None):
    body = {
        "request_id": str(uuid.uuid4()),
        "installation_id": str(installation_id),
        "activation_id": str(activation_id),
        "challenge_id": challenge_data["challenge_id"],
        "nonce_signature": "placeholder",
        "app_version_name": "1.0.0",
        "app_version_code": 1,
        "trigger": "manual",
        "device_time_utc": timezone.now().isoformat(),
        "last_applied_entitlement_serial": last_serial,
        "clock_anomaly": False,
        "changed_identity_signals": [],
        "changed_device_metadata": {},
        "notification_acks": acks or [],
        "update_state": update_state or {"installed_version_code": 1},
        "local_sync_failures": [],
    }
    signing_body = canonical_json_bytes({**body, "nonce_signature": ""})
    message = proof_message(
        method="POST",
        path="/api/v1/sync",
        body=signing_body,
        challenge_id=challenge_data["challenge_id"],
        nonce=challenge_data["nonce"],
    )
    body["nonce_signature"] = key.sign(message)
    raw = canonical_json_bytes(body)
    return body, raw


def sync(client, key, installation_id, activation_id, *, last_serial=0, acks=None, update_state=None):
    challenge_data = challenge(client, key, installation_id)
    body, raw = signed_sync_body(
        key=key,
        installation_id=installation_id,
        activation_id=activation_id,
        challenge_data=challenge_data,
        last_serial=last_serial,
        acks=acks,
        update_state=update_state,
    )
    response = client.post("/api/v1/sync", data=raw, content_type="application/json", HTTP_X_API_VERSION="1")
    return response
