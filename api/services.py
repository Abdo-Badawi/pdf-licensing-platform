from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta, timezone as dt_timezone

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import get_language

from api.crypto import public_key_fingerprint, sign_entitlement, verify_request_signature
from api.exceptions import ApiError
from api.models import ChallengeNonce, IdempotencyRecord, SyncEvent
from licenses.models import Activation, EntitlementIssuance, License
from licenses.services import refresh_expiry_status
from notifications.models import Notification, NotificationDeliveryEvent, NotificationRecipient
from platform_settings.services import get_setting
from releases.models import AppRelease


def iso(value):
    if value is None:
        return None
    return value.astimezone(dt_timezone.utc).isoformat().replace("+00:00", "Z")


def create_challenge(*, installation_id, public_key: str, algorithm: str, key_protection: str, ip: str | None):
    nonce = secrets.token_urlsafe(32)
    now = timezone.now()
    challenge = ChallengeNonce.objects.create(
        installation_id=installation_id,
        public_key=public_key,
        algorithm=algorithm,
        key_protection=key_protection,
        nonce=nonce,
        nonce_hash=hashlib.sha256(nonce.encode()).hexdigest(),
        expires_at=now + timedelta(seconds=settings.CHALLENGE_TTL_SECONDS),
        source_ip=ip,
    )
    return challenge, nonce


@transaction.atomic
def verify_and_consume_challenge(
    *,
    challenge_id,
    installation_id,
    public_key: str,
    method: str,
    path: str,
    body: bytes,
    signature: str,
    algorithm: str | None = None,
) -> ChallengeNonce:
    """Verify a request proof against the single-use nonce and consume it."""
    try:
        challenge = ChallengeNonce.objects.select_for_update().get(id=challenge_id)
    except ChallengeNonce.DoesNotExist:
        raise ApiError("INVALID_CHALLENGE", 401)
    if challenge.consumed_at is not None or challenge.expires_at <= timezone.now():
        raise ApiError("INVALID_CHALLENGE", 401)
    if challenge.installation_id != installation_id or challenge.public_key.strip() != public_key.strip():
        raise ApiError("INVALID_CHALLENGE", 401)
    if algorithm and challenge.algorithm != algorithm:
        raise ApiError("INVALID_PROOF", 401)

    from api.crypto import proof_message

    message = proof_message(
        method=method,
        path=path,
        body=body,
        challenge_id=str(challenge.id),
        nonce=challenge.nonce,
    )
    if not verify_request_signature(
        public_key_b64=public_key,
        algorithm=challenge.algorithm,
        message=message,
        signature_b64=signature,
    ):
        raise ApiError("INVALID_PROOF", 401)
    challenge.consumed_at = timezone.now()
    challenge.save(update_fields=["consumed_at"])
    return challenge


def entitlement_payload(activation: Activation, serial: int, now, kid: str) -> dict:
    license_obj = activation.license
    deadline = now + timedelta(seconds=license_obj.offline_grace_seconds)
    return {
        "v": 1,
        "kid": kid,
        "license_id": str(license_obj.id),
        "activation_id": str(activation.id),
        "device_key_fp": activation.device_key_fp,
        "status": license_obj.effective_status,
        "license_type": license_obj.license_type,
        "issued_at": iso(now),
        "server_time": iso(now),
        "expires_at": iso(license_obj.expires_at),
        "sync_interval_seconds": license_obj.sync_interval_seconds,
        "offline_grace_seconds": license_obj.offline_grace_seconds,
        "offline_enforcement_deadline": iso(deadline),
        "sync_warning_offsets_seconds": sorted(license_obj.sync_warning_offsets_seconds, reverse=True),
        "expiry_warning_offsets_seconds": sorted(license_obj.expiry_warning_offsets_seconds, reverse=True),
        "serial": serial,
        "policy_version": license_obj.policy_version,
        "timezone": license_obj.expiry_timezone,
        "max_devices": license_obj.max_devices,
    }


@transaction.atomic
def issue_entitlement(activation: Activation, *, reason: str = "sync") -> tuple[dict, str, Activation]:
    activation = Activation.objects.select_for_update().select_related("license").get(pk=activation.pk)
    license_obj = activation.license
    refresh_expiry_status(license_obj)
    if not license_obj.is_usable:
        code = {
            License.Status.EXPIRED: "LICENSE_EXPIRED",
            License.Status.SUSPENDED: "LICENSE_SUSPENDED",
            License.Status.REVOKED: "LICENSE_REVOKED",
        }.get(license_obj.status, "LICENSE_REVOKED")
        raise ApiError(code, 403)

    now = timezone.now()
    serial = activation.last_issued_serial + 1
    kid = settings.ENTITLEMENT_SIGNING_KID
    payload = entitlement_payload(activation, serial, now, kid)
    payload_b64, signature = sign_entitlement(payload, kid)

    activation.last_issued_serial = serial
    activation.last_offline_deadline = now + timedelta(seconds=license_obj.offline_grace_seconds)
    activation.last_sync_at = now
    activation.save(
        update_fields=["last_issued_serial", "last_offline_deadline", "last_sync_at", "updated_at"]
    )
    EntitlementIssuance.objects.create(
        activation=activation,
        serial=serial,
        kid=kid,
        issued_at=now,
        expires_at=license_obj.expires_at,
        offline_enforcement_deadline=activation.last_offline_deadline,
        policy_version=license_obj.policy_version,
        reason=reason,
        payload=payload,
        signature=signature,
    )
    return payload, signature, activation


def license_payload(license_obj: License) -> dict:
    return {
        "id": str(license_obj.id),
        "type": license_obj.license_type,
        "status": license_obj.effective_status,
        "starts_at": iso(license_obj.starts_at),
        "expires_at": iso(license_obj.expires_at),
        "timezone": license_obj.expiry_timezone,
        "max_devices": license_obj.max_devices,
        "active_devices": license_obj.active_activation_count,
    }


def sync_policy_payload(license_obj: License) -> dict:
    return {
        "sync_interval_seconds": license_obj.sync_interval_seconds,
        "offline_grace_seconds": license_obj.offline_grace_seconds,
        "offline_enforcement_deadline": None,
    }


def warnings_payload(license_obj: License) -> dict:
    return {
        "sync_offsets_seconds": sorted(license_obj.sync_warning_offsets_seconds, reverse=True),
        "expiry_offsets_seconds": sorted(license_obj.expiry_warning_offsets_seconds, reverse=True),
    }


def instructions_payload(license_obj: License) -> dict:
    hours = max(int(license_obj.sync_interval_seconds / 3600), 1)
    if get_language() == "ar":
        message = f"تم التحقق من الترخيص. المزامنة التالية مطلوبة خلال {hours} ساعة على الأكثر."
    else:
        message = f"License verified. The next sync is due within {hours} hour(s)."
    return {
        "sync_after_seconds": license_obj.sync_interval_seconds,
        "foreground_min_age_seconds": 3600,
        "retry_backoff_max_seconds": 3600,
        "message": message,
    }


def _notification_matches(notification: Notification, activation: Activation) -> bool:
    customer = activation.license.customer
    partner_id = str(customer.partner_id) if customer.partner_id else None
    ids = {str(item) for item in (notification.audience_ids or [])}
    if notification.audience == Notification.Audience.ALL_CUSTOMERS:
        return True
    if notification.audience == Notification.Audience.CUSTOMERS:
        return str(customer.id) in ids
    if notification.audience == Notification.Audience.PARTNER:
        return partner_id is not None and partner_id in ids
    if notification.audience == Notification.Audience.ALL_ACTIVATIONS:
        return True
    if notification.audience == Notification.Audience.ACTIVATIONS:
        return str(activation.id) in ids
    if notification.audience == Notification.Audience.PARTNER_ACTIVATIONS:
        return partner_id is not None and partner_id in ids
    return False


def notifications_for_activation(activation: Activation, *, mark_delivered: bool = True) -> list[dict]:
    now = timezone.now()
    visible = Notification.objects.filter(
        status=Notification.Status.PUBLISHED,
        publish_at__lte=now,
    ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
    results = []
    for notification in visible.order_by("-created_at"):
        if not _notification_matches(notification, activation):
            continue
        recipient, created = NotificationRecipient.objects.get_or_create(
            notification=notification, activation=activation
        )
        if recipient.read_at is not None:
            continue
        if mark_delivered and recipient.delivered_at is None:
            recipient.delivered_at = now
            recipient.save(update_fields=["delivered_at"])
            NotificationDeliveryEvent.objects.create(
                notification=notification, activation=activation, event="delivered"
            )
        results.append(
            {
                "id": str(notification.id),
                "title": notification.title_ar if get_language() == "ar" and notification.title_ar else notification.title_en,
                "body": notification.body_ar if get_language() == "ar" and notification.body_ar else notification.body_en,
                "title_en": notification.title_en,
                "title_ar": notification.title_ar,
                "body_en": notification.body_en,
                "body_ar": notification.body_ar,
                "priority": notification.priority,
                "type": notification.notification_type,
                "created_at": iso(notification.created_at),
                "expires_at": iso(notification.expires_at),
                "delivered_at": iso(recipient.delivered_at),
            }
        )
    return results


def apply_notification_acks(activation: Activation, acks: list[dict]) -> int:
    count = 0
    for ack in acks:
        notification_id = ack.get("notification_id")
        if not notification_id:
            continue
        recipient = NotificationRecipient.objects.filter(
            activation=activation, notification_id=notification_id
        ).first()
        if not recipient:
            continue
        now = timezone.now()
        fields = []
        if ack.get("received_at") and recipient.received_at is None:
            recipient.received_at = ack["received_at"] or now
            fields.append("received_at")
            NotificationDeliveryEvent.objects.create(
                notification=recipient.notification, activation=activation, event="received"
            )
        if ack.get("read_at") and recipient.read_at is None:
            recipient.read_at = ack["read_at"] or now
            fields.append("read_at")
            NotificationDeliveryEvent.objects.create(
                notification=recipient.notification, activation=activation, event="read"
            )
        if fields:
            recipient.save(update_fields=fields)
            count += 1
    return count


def download_token(activation: Activation, release: AppRelease) -> str:
    return signing.dumps(
        {"release_id": str(release.id), "activation_id": str(activation.id)},
        salt="apk-download",
        compress=True,
    )


def update_payload(activation: Activation, request, installed_version_code: int | None) -> dict | None:
    release = AppRelease.objects.filter(status=AppRelease.Status.PUBLISHED).order_by("-version_code").first()
    if not release:
        return None
    installed = installed_version_code or activation.app_version_code or 0
    if installed >= release.version_code:
        return None
    token = download_token(activation, release)
    base = request.build_absolute_uri(f"/api/v1/updates/{release.id}/download")
    return {
        "available": True,
        "release_id": str(release.id),
        "version_name": release.version_name,
        "version_code": release.version_code,
        "policy": release.policy,
        "mandatory_now": release.is_mandatory_now,
        "mandatory_after": iso(release.mandatory_after),
        "min_supported_version_code": release.min_supported_version_code,
        "release_notes": release.release_notes_ar if get_language() == "ar" and release.release_notes_ar else release.release_notes_en,
        "release_notes_en": release.release_notes_en,
        "release_notes_ar": release.release_notes_ar,
        "download_url": f"{base}?token={token}",
        "size_bytes": release.size_bytes,
        "sha256": release.sha256,
        "signing_certificate_sha256": release.signing_certificate_sha256,
        "install_mode_hint": release.install_mode_hint,
    }


def activation_response(activation: Activation, entitlement: dict, signature: str, request) -> dict:
    license_obj = activation.license
    return {
        "request_id": getattr(request, "request_id", ""),
        "activation_id": str(activation.id),
        "license": license_payload(license_obj),
        "server_time": iso(timezone.now()),
        "server_time_utc": iso(timezone.now()),
        "entitlement": {"payload": entitlement and _payload_b64(entitlement), "signature": signature},
        "sync_policy": {
            "sync_interval_seconds": license_obj.sync_interval_seconds,
            "offline_grace_seconds": license_obj.offline_grace_seconds,
            "offline_enforcement_deadline": entitlement["offline_enforcement_deadline"] if entitlement else None,
        },
        "warnings": warnings_payload(license_obj),
        "instructions": instructions_payload(license_obj),
    }


def _payload_b64(payload: dict) -> str:
    from api.crypto import b64url_encode, canonical_json_bytes

    return b64url_encode(canonical_json_bytes(payload))


def idempotency_lookup(scope: str, key: str, request_hash: str) -> IdempotencyRecord | None:
    record = IdempotencyRecord.objects.filter(scope=scope, key=key).first()
    if record:
        if record.request_hash and record.request_hash != request_hash:
            raise ApiError("IDEMPOTENCY_CONFLICT", 409)
        return record
    return None


def request_hash(body: bytes) -> str:
    return hashlib.sha256(body or b"").hexdigest()


def store_idempotency(scope: str, key: str, req_hash: str, status: int, body: dict, activation=None):
    return IdempotencyRecord.objects.create(
        scope=scope,
        key=key,
        request_hash=req_hash,
        response_status=status,
        response_body=body,
        activation=activation,
    )


def prune_sync_events(activation: Activation) -> None:
    keep = int(get_setting("sync_retention_per_activation") or settings.SYNC_RETENTION_PER_ACTIVATION)
    stale_ids = list(
        SyncEvent.objects.filter(activation=activation).order_by("-received_at").values_list("id", flat=True)[keep:]
    )
    if stale_ids:
        SyncEvent.objects.filter(id__in=stale_ids).delete()


def record_sync_event(
    *,
    activation: Activation,
    request_id: str,
    device_time,
    server_time,
    clock_anomaly: bool,
    result: str,
    error_code: str = "",
    issued_serial: int | None = None,
    deadline=None,
    last_applied_serial: int = 0,
    trigger: str = "",
    app_version_name: str = "",
    app_version_code: int | None = None,
    api_version: str = "",
    source_ip: str | None = None,
    processing_ms: int = 0,
    notifications_delivered: int = 0,
    update_offered: bool = False,
    failures_reported=None,
) -> SyncEvent:
    event = SyncEvent.objects.create(
        activation=activation,
        installation_id=activation.installation_id,
        request_id=request_id,
        device_time_utc=device_time,
        server_time=server_time,
        clock_anomaly=clock_anomaly,
        result=result,
        error_code=error_code,
        issued_serial=issued_serial,
        offline_enforcement_deadline=deadline,
        last_applied_serial=last_applied_serial,
        trigger=trigger,
        app_version_name=app_version_name,
        app_version_code=app_version_code,
        api_version=api_version,
        source_ip=source_ip,
        processing_ms=processing_ms,
        notifications_delivered=notifications_delivered,
        update_offered=update_offered,
        failures_reported=failures_reported or [],
    )
    prune_sync_events(activation)
    return event
