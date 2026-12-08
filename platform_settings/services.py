from __future__ import annotations

from django.conf import settings as django_settings

from platform_settings.models import SystemSetting


DEFAULT_SETTINGS: dict = {
    "default_expiry_timezone": django_settings.DEFAULT_EXPIRY_TIMEZONE,
    "default_sync_interval_seconds": django_settings.DEFAULT_SYNC_INTERVAL_SECONDS,
    "default_offline_grace_seconds": django_settings.DEFAULT_OFFLINE_GRACE_SECONDS,
    "default_sync_warning_offsets": list(django_settings.DEFAULT_SYNC_WARNING_OFFSETS),
    "default_expiry_warning_offsets": list(django_settings.DEFAULT_EXPIRY_WARNING_OFFSETS),
    "default_max_devices": django_settings.DEFAULT_MAX_DEVICES,
    "stale_sync_days": django_settings.DEFAULT_STALE_SYNC_DAYS,
    "sync_retention_per_activation": django_settings.SYNC_RETENTION_PER_ACTIVATION,
    "expected_apk_signing_cert_sha256": django_settings.EXPECTED_APK_SIGNING_CERT_SHA256,
    "update_quiet_window_start": "02:00",
    "update_quiet_window_end": "05:00",
    "login_max_failures": django_settings.LOGIN_MAX_FAILURES,
    "login_lockout_seconds": django_settings.LOGIN_LOCKOUT_SECONDS,
    "activation_ip_limit_per_minute": 60,
    "activation_installation_limit_per_hour": 10,
    "activation_code_limit_per_hour": 12,
    "sync_ip_limit_per_minute": 120,
    "registration_open": True,
}


def get_setting(key: str):
    if key in DEFAULT_SETTINGS:
        record = SystemSetting.objects.filter(key=key).first()
        if record is not None:
            return record.value
        return DEFAULT_SETTINGS[key]
    record = SystemSetting.objects.filter(key=key).first()
    return record.value if record else None


def set_setting(key: str, value, actor=None) -> SystemSetting:
    record, _ = SystemSetting.objects.update_or_create(
        key=key,
        defaults={"value": value, "updated_by": actor},
    )
    return record


def all_settings() -> dict:
    values = dict(DEFAULT_SETTINGS)
    for record in SystemSetting.objects.all():
        values[record.key] = record.value
    return values
