from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from licenses.models import (
    Activation,
    License,
    ReactivationRequest,
    generate_activation_code,
    normalize_activation_code,
)


def resolve_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name or settings.DEFAULT_EXPIRY_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("Africa/Cairo")


def add_months(value: date, months: int) -> date:
    """Calendar arithmetic with clamping to the last valid day of the target month."""
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def end_of_day_utc(day: date, timezone_name: str) -> datetime:
    tz = resolve_timezone(timezone_name)
    local_end = datetime.combine(day, time(23, 59, 59), tzinfo=tz)
    return local_end.astimezone(ZoneInfo("UTC"))


def compute_expiry(license_obj: License, start: datetime) -> datetime | None:
    """Compute the absolute expiry instant once, from the license calendar rules."""
    if license_obj.license_type == License.Type.LIFETIME:
        return None

    timezone_name = license_obj.expiry_timezone or settings.DEFAULT_EXPIRY_TIMEZONE
    start_local = start.astimezone(resolve_timezone(timezone_name)).date()

    if license_obj.license_type == License.Type.CUSTOM:
        if license_obj.explicit_expires_on:
            return end_of_day_utc(license_obj.explicit_expires_on, timezone_name)
        days = max(int(license_obj.duration_days or 0), 1)
        return end_of_day_utc(start_local + timedelta(days=days), timezone_name)

    months = 1 if license_obj.license_type == License.Type.MONTHLY else 12
    target_day = add_months(start_local, months)
    return end_of_day_utc(target_day, timezone_name)


def start_license_if_needed(license_obj: License, now: datetime | None = None) -> License:
    """Start a pending license exactly once and persist its absolute expiry."""
    now = now or timezone.now()
    if license_obj.starts_at is not None:
        return license_obj
    license_obj.starts_at = now
    if license_obj.license_type != License.Type.LIFETIME:
        license_obj.expires_at = compute_expiry(license_obj, now)
    license_obj.status = License.Status.ACTIVE
    license_obj.policy_version += 1
    license_obj.save(update_fields=["starts_at", "expires_at", "status", "policy_version", "updated_at"])
    return license_obj


def set_explicit_start(license_obj: License, start: datetime) -> None:
    license_obj.starts_at = start
    license_obj.expires_at = compute_expiry(license_obj, start)
    license_obj.save(update_fields=["starts_at", "expires_at", "updated_at"])


def refresh_expiry_status(license_obj: License, save: bool = True) -> bool:
    if (
        license_obj.expires_at
        and license_obj.expires_at <= timezone.now()
        and license_obj.status not in {License.Status.REVOKED, License.Status.SUSPENDED, License.Status.EXPIRED}
    ):
        license_obj.status = License.Status.EXPIRED
        if save:
            license_obj.save(update_fields=["status", "updated_at"])
        return True
    return False


@transaction.atomic
def create_license(
    *,
    customer,
    name_en: str,
    name_ar: str = "",
    license_type: str,
    max_devices: int,
    expiration_days: int | None = None,
    expiration_date: date | None = None,
    start_policy: str = License.StartPolicy.FIRST_ACTIVATION,
    explicit_start_at: datetime | None = None,
    expiry_timezone: str = settings.DEFAULT_EXPIRY_TIMEZONE,
    sync_interval_seconds: int = settings.DEFAULT_SYNC_INTERVAL_SECONDS,
    offline_grace_seconds: int = settings.DEFAULT_OFFLINE_GRACE_SECONDS,
    sync_warning_offsets=None,
    expiry_warning_offsets=None,
    notes_en: str = "",
    notes_ar: str = "",
    created_by=None,
    replaces_license=None,
    external_order_id: str = "",
) -> License:
    for _ in range(10):
        code = generate_activation_code()
        if not License.objects.filter(activation_code_normalized=normalize_activation_code(code)).exists():
            break
    else:  # pragma: no cover - statistically impossible
        raise RuntimeError("Could not generate a unique activation code")

    license_obj = License(
        name_en=name_en,
        name_ar=name_ar,
        activation_code=code,
        activation_code_normalized=normalize_activation_code(code),
        customer=customer,
        license_type=license_type,
        duration_days=expiration_days,
        explicit_expires_on=expiration_date,
        start_policy=start_policy,
        expiry_timezone=expiry_timezone,
        max_devices=max_devices,
        sync_interval_seconds=sync_interval_seconds,
        offline_grace_seconds=offline_grace_seconds,
        sync_warning_offsets_seconds=list(
            sync_warning_offsets if sync_warning_offsets is not None else settings.DEFAULT_SYNC_WARNING_OFFSETS
        ),
        expiry_warning_offsets_seconds=list(
            expiry_warning_offsets if expiry_warning_offsets is not None else settings.DEFAULT_EXPIRY_WARNING_OFFSETS
        ),
        notes_en=notes_en,
        notes_ar=notes_ar,
        created_by=created_by,
        replaces_license=replaces_license,
        external_order_id=external_order_id,
        status=License.Status.PENDING,
    )
    if start_policy == License.StartPolicy.EXPLICIT and explicit_start_at:
        license_obj.starts_at = explicit_start_at
        license_obj.expires_at = compute_expiry(license_obj, explicit_start_at)
    license_obj.save()
    return license_obj


@transaction.atomic
def extend_license(license_obj: License, new_expires_at: datetime, actor=None) -> License:
    license_obj.expires_at = new_expires_at
    if license_obj.status == License.Status.EXPIRED and new_expires_at > timezone.now():
        license_obj.status = License.Status.ACTIVE
    license_obj.policy_version += 1
    license_obj.save(update_fields=["expires_at", "status", "policy_version", "updated_at"])
    return license_obj


@transaction.atomic
def replace_license(license_obj: License, *, max_devices: int, created_by=None) -> License:
    """Create a replacement license that keeps the original expiry and policy."""
    replacement = create_license(
        customer=license_obj.customer,
        name_en=f"{license_obj.name_en} (replacement)",
        name_ar=f"{license_obj.name_ar or license_obj.name_en} (بديل)",
        license_type=license_obj.license_type,
        max_devices=max_devices,
        expiration_days=license_obj.duration_days,
        expiration_date=license_obj.explicit_expires_on,
        start_policy=license_obj.start_policy,
        expiry_timezone=license_obj.expiry_timezone,
        sync_interval_seconds=license_obj.sync_interval_seconds,
        offline_grace_seconds=license_obj.offline_grace_seconds,
        sync_warning_offsets=license_obj.sync_warning_offsets_seconds,
        expiry_warning_offsets=license_obj.expiry_warning_offsets_seconds,
        notes_en=license_obj.notes_en,
        notes_ar=license_obj.notes_ar,
        created_by=created_by,
        replaces_license=license_obj,
    )
    # Keep the original absolute expiry rather than recomputing it.
    replacement.starts_at = license_obj.starts_at or timezone.now()
    replacement.expires_at = license_obj.expires_at
    replacement.status = License.Status.PENDING
    replacement.save(update_fields=["starts_at", "expires_at", "status", "updated_at"])
    return replacement


@transaction.atomic
def release_activation(activation: Activation, *, actor=None, reason: str = "") -> Activation:
    """Release an Active activation. Slots free immediately; history is preserved."""
    if activation.status != Activation.Status.ACTIVE:
        return activation
    activation.status = Activation.Status.RELEASED
    activation.released_at = timezone.now()
    activation.release_reason = reason[:200]
    activation.released_by = actor
    activation.save(update_fields=["status", "released_at", "release_reason", "released_by", "updated_at"])
    return activation


@transaction.atomic
def approve_reactivation(
    request: ReactivationRequest,
    *,
    old_activation: Activation,
    actor=None,
    notes: str = "",
) -> ReactivationRequest:
    if request.status != ReactivationRequest.Status.PENDING:
        raise ValueError("This request has already been reviewed")
    if old_activation.license_id != request.license_id:
        raise ValueError("The selected activation does not belong to this license")
    release_activation(old_activation, actor=actor, reason="Reactivation approved")
    request.status = ReactivationRequest.Status.APPROVED
    request.old_activation = old_activation
    request.reviewed_by = actor
    request.reviewed_at = timezone.now()
    request.review_notes = notes
    request.save(update_fields=["status", "old_activation", "reviewed_by", "reviewed_at", "review_notes"])
    return request


@transaction.atomic
def reject_reactivation(request: ReactivationRequest, *, actor=None, notes: str = "") -> ReactivationRequest:
    request.status = ReactivationRequest.Status.REJECTED
    request.reviewed_by = actor
    request.reviewed_at = timezone.now()
    request.review_notes = notes
    request.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_notes"])
    return request
