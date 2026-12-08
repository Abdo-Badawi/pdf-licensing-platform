from __future__ import annotations

import time
from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.db import transaction
from django.http import FileResponse
from django.utils import timezone
from django.utils.translation import gettext as _
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from api.crypto import canonical_signing_body, load_client_public_key, public_key_fingerprint, sign_entitlement
from api.exceptions import ApiError, request_id_for
from api.models import ActivationAttempt
from api.rate_limit import (
    check_activation_limits,
    check_challenge_limits,
    check_sync_limits,
)
from api.serializers import ActivationSerializer, ChallengeSerializer, SyncSerializer
from api.services import (
    _payload_b64,
    activation_response,
    apply_notification_acks,
    create_challenge,
    entitlement_payload,
    idempotency_lookup,
    instructions_payload,
    issue_entitlement,
    iso,
    license_payload,
    notifications_for_activation,
    record_sync_event,
    request_hash,
    store_idempotency,
    update_payload,
    verify_and_consume_challenge,
    warnings_payload,
)
from audit.services import log_action
from licenses.models import (
    Activation,
    InstallationKey,
    License,
    ReactivationRequest,
    normalize_activation_code,
)
from licenses.services import refresh_expiry_status, start_license_if_needed


def client_ip(request) -> str | None:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def read_body(request) -> bytes:
    from django.core.exceptions import RequestDataTooBig

    try:
        body = request.body
    except RequestDataTooBig:
        raise ApiError("INVALID_REQUEST", 413, details={"reason": "body_too_large"})
    if len(body) > settings.API_MAX_BODY_BYTES:
        raise ApiError("INVALID_REQUEST", 413, details={"reason": "body_too_large"})
    return body


class PlatformAPIView(APIView):
    authentication_classes = []
    permission_classes = []

    def initial(self, request, *args, **kwargs):
        requested_version = (request.headers.get("X-Api-Version") or settings.API_VERSION).strip()
        if requested_version not in settings.SUPPORTED_API_VERSIONS:
            raise ApiError(
                "INCOMPATIBLE_API_VERSION",
                400,
                details={"supported": sorted(settings.SUPPORTED_API_VERSIONS)},
            )
        request.api_version = requested_version
        request.request_id = request_id_for(request)
        # Only body-bearing methods need a JSON content type. Bodyless GETs
        # (notably APK downloads) must work from browsers/OkHttp/curl without
        # forcing a synthetic Content-Type header.
        if request.method in {"POST", "PUT", "PATCH"} and request.content_type:
            if "application/json" not in request.content_type:
                raise ApiError("INVALID_REQUEST", 415, details={"reason": "json_required"})
        super().initial(request, *args, **kwargs)


class ChallengeView(PlatformAPIView):
    def post(self, request):
        serializer = ChallengeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        ip = client_ip(request)
        check_challenge_limits(ip, str(data["installation_id"]))
        try:
            load_client_public_key(data["public_key"], data["algorithm"])
        except Exception:
            raise ApiError("INVALID_PROOF", 400, details={"reason": "public_key_unreadable"})
        challenge, nonce = create_challenge(
            installation_id=data["installation_id"],
            public_key=data["public_key"],
            algorithm=data["algorithm"],
            key_protection=data["key_protection"],
            ip=ip,
        )
        return Response(
            {
                "challenge_id": str(challenge.id),
                "nonce": nonce,
                "expires_at": iso(challenge.expires_at),
                "server_time": iso(timezone.now()),
                "api_version": settings.API_VERSION,
                "request_id": request.request_id,
            }
        )


def _record_attempt(request, *, license_obj, result, activation=None, action="", request_id=""):
    ActivationAttempt.objects.create(
        request_id=request_id[:80],
        code_hint="",
        license=license_obj,
        result_code=result,
        activation=activation,
        source_ip=client_ip(request),
        app_version_name=request.data.get("app_version_name", "")[:40] if hasattr(request, "data") else "",
        app_version_code=request.data.get("app_version_code") if hasattr(request, "data") else None,
        identity_signal_count=len(request.data.get("identity_signals") or []) if hasattr(request, "data") else 0,
        action=action,
    )
    # Unmatched attempts are retained for 30 days only; matched attempts keep the last two.
    if activation is None:
        ActivationAttempt.objects.filter(
            activation__isnull=True, received_at__lt=timezone.now() - timedelta(days=30)
        ).delete()
    else:
        stale = list(
            ActivationAttempt.objects.filter(activation=activation)
            .order_by("-received_at")
            .values_list("id", flat=True)[2:]
        )
        if stale:
            ActivationAttempt.objects.filter(id__in=stale).delete()


class ActivationView(PlatformAPIView):
    def post(self, request):
        raw_body = read_body(request)
        serializer = ActivationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        request.request_id = str(data["request_id"])
        req_hash = request_hash(raw_body)

        duplicate = idempotency_lookup("activation", request.request_id, req_hash)
        if duplicate:
            return Response(duplicate.response_body, status=duplicate.response_status)

        normalized_code = normalize_activation_code(data["activation_code"])
        if not normalized_code:
            raise ApiError("INVALID_CODE", 400)
        ip = client_ip(request)
        check_activation_limits(ip, str(data["installation_id"]), normalized_code)

        license_obj = (
            License.objects.select_related("customer", "customer__partner")
            .filter(activation_code_normalized=normalized_code)
            .first()
        )
        if license_obj is None:
            _record_attempt(request, license_obj=None, result="INVALID_CODE", action=data["action"])
            raise ApiError("INVALID_CODE", 400)

        refresh_expiry_status(license_obj)
        if license_obj.status == License.Status.REVOKED:
            _record_attempt(request, license_obj=license_obj, result="LICENSE_REVOKED", action=data["action"])
            raise ApiError("LICENSE_REVOKED", 403)
        if license_obj.status == License.Status.SUSPENDED:
            _record_attempt(request, license_obj=license_obj, result="LICENSE_SUSPENDED", action=data["action"])
            raise ApiError("LICENSE_SUSPENDED", 403)
        if license_obj.status == License.Status.EXPIRED or license_obj.is_expired:
            _record_attempt(request, license_obj=license_obj, result="LICENSE_EXPIRED", action=data["action"])
            raise ApiError("LICENSE_EXPIRED", 403)

        try:
            verify_and_consume_challenge(
                challenge_id=data["challenge_id"],
                installation_id=data["installation_id"],
                public_key=data["public_key"],
                method=request.method,
                path=request.path,
                body=canonical_signing_body(raw_body),
                signature=data["nonce_signature"],
                algorithm=data["algorithm"],
            )
        except ApiError as exc:
            _record_attempt(request, license_obj=license_obj, result=exc.code, action=data["action"])
            raise

        if data["action"] == "request_reactivation":
            return self._request_reactivation(request, data, license_obj)

        try:
            response_body, activation = self._activate(request, data, license_obj)
        except ApiError as exc:
            _record_attempt(
                request,
                license_obj=license_obj,
                result=exc.code,
                action="activate",
                request_id=request.request_id,
            )
            raise
        _record_attempt(
            request,
            license_obj=license_obj,
            result="OK",
            activation=activation,
            action="activate",
            request_id=request.request_id,
        )
        with transaction.atomic():
            store_idempotency(
                "activation", request.request_id, req_hash, 200, response_body, activation=activation
            )
        log_action(
            actor=None,
            action="activation.succeeded",
            entity_type="activation",
            entity_id=str(activation.id),
            summary=f"Activation for license {license_obj.id}",
            partner=license_obj.customer.partner,
            after={"installation_id": str(activation.installation_id), "license_id": str(license_obj.id)},
        )
        return Response(response_body, status=200)

    def _request_reactivation(self, request, data, license_obj):
        metadata = data.get("device_metadata") or {}
        old_activation = None
        if data.get("previous_activation_id"):
            old_activation = Activation.objects.filter(
                id=data["previous_activation_id"], license=license_obj
            ).first()
        payload = {
            "reason": data.get("reactivation_reason", ""),
            "identity_signals": data.get("identity_signals", []),
            "device_metadata": metadata,
            "app_version_name": data.get("app_version_name", ""),
            "app_version_code": data.get("app_version_code"),
            "previous_activation_id": str(old_activation.id) if old_activation else None,
        }
        with transaction.atomic():
            existing = (
                ReactivationRequest.objects.select_for_update()
                .filter(
                    license=license_obj,
                    requested_installation_id=data["installation_id"],
                    status=ReactivationRequest.Status.PENDING,
                )
                .first()
            )
            if existing is None:
                rejected = ReactivationRequest.objects.filter(
                    license=license_obj,
                    requested_installation_id=data["installation_id"],
                    status=ReactivationRequest.Status.REJECTED,
                ).exists()
                if rejected:
                    _record_attempt(
                        request,
                        license_obj=license_obj,
                        result="REACTIVATION_REJECTED",
                        action="request_reactivation",
                        request_id=request.request_id,
                    )
                    raise ApiError("REACTIVATION_REJECTED", 409)
            if existing:
                req = existing
            else:
                req = ReactivationRequest.objects.create(
                    license=license_obj,
                    old_activation=old_activation,
                    requested_installation_id=data["installation_id"],
                    requested_data=payload,
                    source_ip=client_ip(request),
                )
        _record_attempt(
            request,
            license_obj=license_obj,
            result="REACTIVATION_PENDING",
            action="request_reactivation",
            request_id=request.request_id,
        )
        log_action(
            actor=None,
            action="reactivation.requested",
            entity_type="reactivation_request",
            entity_id=str(req.id),
            summary=f"Reactivation requested for license {license_obj.id}",
            partner=license_obj.customer.partner,
            after={"installation_id": str(data["installation_id"])},
        )
        body = {
            "request_id": request.request_id,
            "status": "pending",
            "code": "REACTIVATION_PENDING",
            "message": _("Your reactivation request is pending administrator review."),
            "reactivation_request_id": str(req.id),
            "server_time": iso(timezone.now()),
            "license": {"id": str(license_obj.id), "status": license_obj.effective_status},
        }
        with transaction.atomic():
            store_idempotency(
                "activation",
                request.request_id,
                request_hash(request.body),
                202,
                body,
            )
        return Response(body, status=202)

    def _activate(self, request, data, license_obj) -> tuple[dict, Activation]:
        fingerprint = public_key_fingerprint(data["public_key"])
        ip = client_ip(request)
        metadata = data.get("device_metadata") or {}

        with transaction.atomic():
            locked_license = License.objects.select_for_update().select_related("customer").get(pk=license_obj.pk)
            refresh_expiry_status(locked_license)
            if not locked_license.is_usable:
                code = {
                    License.Status.EXPIRED: "LICENSE_EXPIRED",
                    License.Status.SUSPENDED: "LICENSE_SUSPENDED",
                    License.Status.REVOKED: "LICENSE_REVOKED",
                }.get(locked_license.status, "LICENSE_REVOKED")
                raise ApiError(code, 403)

            existing = (
                Activation.objects.select_for_update()
                .filter(
                    license=locked_license,
                    installation_id=data["installation_id"],
                    status=Activation.Status.ACTIVE,
                )
                .first()
            )
            if existing:
                if existing.device_key_fp != fingerprint:
                    raise ApiError(
                        "DEVICE_LIMIT_REACHED",
                        409,
                        details={"reason": "installation_key_mismatch"},
                    )
                if existing.is_blocked:
                    raise ApiError("DEVICE_BLOCKED", 403, details={"reason": "device_blocked"})
                payload, signature, existing = issue_entitlement(existing, reason="reissue")
                return activation_response(existing, payload, signature, request), existing

            pending = ReactivationRequest.objects.filter(
                license=locked_license,
                requested_installation_id=data["installation_id"],
                status=ReactivationRequest.Status.PENDING,
            ).first()
            if pending:
                raise ApiError("REACTIVATION_PENDING", 409, details={"request_id": str(pending.id)})
            approved = ReactivationRequest.objects.filter(
                license=locked_license,
                requested_installation_id=data["installation_id"],
                status=ReactivationRequest.Status.APPROVED,
            ).first()

            active_count = Activation.objects.select_for_update().filter(
                license=locked_license, status=Activation.Status.ACTIVE
            ).count()
            if active_count >= locked_license.max_devices:
                raise ApiError(
                    "DEVICE_LIMIT_REACHED",
                    409,
                    details={"max_devices": locked_license.max_devices, "active_devices": active_count},
                )

            if locked_license.starts_at is None:
                locked_license = start_license_if_needed(locked_license)
            elif locked_license.status == License.Status.PENDING:
                locked_license.status = License.Status.ACTIVE
                locked_license.save(update_fields=["status", "updated_at"])
            refresh_expiry_status(locked_license)
            if not locked_license.is_usable:
                raise ApiError("LICENSE_EXPIRED", 403)

            activation = Activation.objects.create(
                license=locked_license,
                installation_id=data["installation_id"],
                public_key=data["public_key"],
                algorithm=data["algorithm"],
                key_protection=data["key_protection"],
                device_key_fp=fingerprint,
                display_name=metadata.get("display_name", "")[:200],
                manufacturer=metadata.get("manufacturer", "")[:120],
                model=metadata.get("model", "")[:120],
                product=metadata.get("product", "")[:120],
                android_release=metadata.get("android_release", "")[:40],
                android_sdk=metadata.get("android_sdk"),
                build_fingerprint=metadata.get("build_fingerprint", "")[:300],
                app_version_name=data.get("app_version_name", "")[:40],
                app_version_code=data.get("app_version_code"),
                install_metadata=metadata.get("install_metadata", {}),
                identity_signals=data.get("identity_signals", []),
                last_seen_ip=ip,
            )
            InstallationKey.objects.create(
                activation=activation,
                public_key=data["public_key"],
                algorithm=data["algorithm"],
                key_protection=data["key_protection"],
                device_key_fp=fingerprint,
            )
            if approved:
                approved.resulting_activation = activation
                approved.save(update_fields=["resulting_activation"])

            payload, signature, activation = issue_entitlement(activation, reason="activation")
            return activation_response(activation, payload, signature, request), activation


class SyncView(PlatformAPIView):
    def post(self, request):
        raw_body = read_body(request)
        serializer = SyncSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        request.request_id = str(data["request_id"])
        req_hash = request_hash(raw_body)
        duplicate = idempotency_lookup("sync", request.request_id, req_hash)
        if duplicate:
            return Response(duplicate.response_body, status=duplicate.response_status)

        ip = client_ip(request)
        check_sync_limits(ip, str(data["activation_id"]))
        started = time.monotonic()

        activation = (
            Activation.objects.select_related("license", "license__customer", "license__customer__partner")
            .filter(id=data["activation_id"])
            .first()
        )
        if activation is None or activation.installation_id != data["installation_id"]:
            raise ApiError("INVALID_PROOF", 401)

        device_time = data.get("device_time_utc")
        try:
            verify_and_consume_challenge(
                challenge_id=data["challenge_id"],
                installation_id=data["installation_id"],
                public_key=activation.public_key,
                method=request.method,
                path=request.path,
                body=canonical_signing_body(raw_body),
                signature=data["nonce_signature"],
            )

            if activation.status == Activation.Status.RELEASED:
                raise ApiError("ACTIVATION_RELEASED", 403)
            if activation.is_blocked:
                raise ApiError("ACTIVATION_BLOCKED", 403)
            refresh_expiry_status(activation.license)
            if not activation.license.is_usable:
                code = {
                    License.Status.EXPIRED: "LICENSE_EXPIRED",
                    License.Status.SUSPENDED: "LICENSE_SUSPENDED",
                    License.Status.REVOKED: "LICENSE_REVOKED",
                }.get(activation.license.status, "LICENSE_REVOKED")
                raise ApiError(code, 403)

            apply_notification_acks(activation, data.get("notification_acks") or [])

            payload, signature, activation = issue_entitlement(activation, reason="sync")

            metadata = data.get("changed_device_metadata") or {}
            changed_signals = data.get("changed_identity_signals") or []
            update_fields = [
                "last_device_time",
                "clock_anomaly",
                "last_applied_serial",
                "app_version_name",
                "app_version_code",
                "last_seen_ip",
                "updated_at",
            ]
            activation.last_device_time = device_time
            activation.clock_anomaly = bool(data.get("clock_anomaly"))
            activation.last_applied_serial = data.get("last_applied_entitlement_serial") or 0
            activation.app_version_name = data.get("app_version_name", activation.app_version_name)[:40]
            activation.app_version_code = data.get("app_version_code") or activation.app_version_code
            activation.last_seen_ip = ip
            if changed_signals:
                merged = {item.get("type"): item for item in (activation.identity_signals or []) if item.get("type")}
                for item in changed_signals:
                    merged[item.get("type")] = item
                activation.identity_signals = list(merged.values())
                update_fields.append("identity_signals")
            if metadata:
                for field in ("manufacturer", "model", "product", "android_release", "build_fingerprint", "display_name"):
                    if metadata.get(field):
                        setattr(activation, field, str(metadata[field])[:200])
                        update_fields.append(field)
                if metadata.get("android_sdk"):
                    activation.android_sdk = metadata["android_sdk"]
                    update_fields.append("android_sdk")
            activation.save(update_fields=list(set(update_fields)))

            notifications = notifications_for_activation(activation)
            update = update_payload(
                activation, request, (data.get("update_state") or {}).get("installed_version_code")
            )

            response_body = {
                "request_id": request.request_id,
                "server_time": iso(timezone.now()),
                "server_time_utc": iso(timezone.now()),
                "license": license_payload(activation.license),
                "activation": {"id": str(activation.id), "status": activation.status},
                "entitlement": {"payload": _payload_b64(payload), "signature": signature},
                "sync_policy": {
                    "sync_interval_seconds": activation.license.sync_interval_seconds,
                    "offline_grace_seconds": activation.license.offline_grace_seconds,
                    "offline_enforcement_deadline": payload["offline_enforcement_deadline"],
                },
                "warnings": warnings_payload(activation.license),
                "notifications": notifications,
                "update": update,
                "instructions": instructions_payload(activation.license),
            }

            record_sync_event(
                activation=activation,
                request_id=request.request_id,
                device_time=device_time,
                server_time=timezone.now(),
                clock_anomaly=bool(data.get("clock_anomaly")),
                result="ok",
                issued_serial=payload["serial"],
                deadline=activation.last_offline_deadline,
                last_applied_serial=data.get("last_applied_entitlement_serial") or 0,
                trigger=data.get("trigger", ""),
                app_version_name=data.get("app_version_name", ""),
                app_version_code=data.get("app_version_code"),
                api_version=request.api_version,
                source_ip=ip,
                processing_ms=int((time.monotonic() - started) * 1000),
                notifications_delivered=len(notifications),
                update_offered=bool(update),
                failures_reported=data.get("local_sync_failures") or [],
            )
            with transaction.atomic():
                store_idempotency(
                    "sync", request.request_id, req_hash, 200, response_body, activation=activation
                )
            return Response(response_body, status=200)
        except ApiError as exc:
            record_sync_event(
                activation=activation,
                request_id=request.request_id,
                device_time=device_time,
                server_time=timezone.now(),
                clock_anomaly=bool(data.get("clock_anomaly")),
                result="denied" if 400 <= exc.http_status < 500 else "error",
                error_code=exc.code,
                last_applied_serial=data.get("last_applied_entitlement_serial") or 0,
                trigger=data.get("trigger", ""),
                app_version_name=data.get("app_version_name", ""),
                app_version_code=data.get("app_version_code"),
                api_version=request.api_version,
                source_ip=ip,
                processing_ms=int((time.monotonic() - started) * 1000),
                failures_reported=data.get("local_sync_failures") or [],
            )
            raise


class UpdateDownloadView(PlatformAPIView):
    def get(self, request, release_id):
        token = request.query_params.get("token", "")
        try:
            payload = signing.loads(token, salt="apk-download", max_age=900)
        except signing.BadSignature:
            raise ApiError("INVALID_PROOF", 401, details={"reason": "download_token_invalid"})
        if str(payload.get("release_id")) != str(release_id):
            raise ApiError("INVALID_PROOF", 401)
        activation = (
            Activation.objects.select_related("license")
            .filter(id=payload.get("activation_id"), status=Activation.Status.ACTIVE)
            .first()
        )
        if activation is None or not activation.license.is_usable or activation.is_blocked:
            raise ApiError("ACTIVATION_RELEASED", 403)
        from releases.models import AppRelease

        release = AppRelease.objects.filter(id=release_id, status=AppRelease.Status.PUBLISHED).first()
        if release is None:
            raise ApiError("INVALID_REQUEST", 404)
        log_action(
            actor=None,
            action="update.downloaded",
            entity_type="release",
            entity_id=str(release.id),
            summary=f"APK {release.version_name} downloaded by activation {activation.id}",
            partner=activation.license.customer.partner,
        )
        response = FileResponse(
            release.apk_file.open("rb"),
            as_attachment=True,
            filename=release.download_filename,
            content_type="application/vnd.android.package-archive",
        )
        response["X-Checksum-SHA256"] = release.sha256
        return response


class HealthView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request):
        return Response({"status": "ok", "time": iso(timezone.now()), "api_version": settings.API_VERSION})
