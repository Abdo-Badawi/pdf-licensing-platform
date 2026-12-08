from __future__ import annotations

import hashlib
import hmac
import time

from django.conf import settings
from django.core.cache import cache

from api.exceptions import ApiError
from platform_settings.services import get_setting


def code_fingerprint(normalized_code: str) -> str:
    """Keyed fingerprint used only for rate-limit keys; the code itself is never logged."""
    return hmac.new(settings.SECRET_KEY.encode(), normalized_code.encode(), hashlib.sha256).hexdigest()[:32]


def _hit(key: str, limit: int, window: int) -> int:
    now = int(time.time())
    bucket = now // window
    cache_key = f"rl:{key}:{bucket}"
    try:
        value = cache.incr(cache_key)
    except ValueError:
        cache.add(cache_key, 1, timeout=window + 5)
        value = cache.get(cache_key, 1)
    if value > limit:
        retry_after = window - (now % window)
        raise ApiError(
            "RATE_LIMITED",
            429,
            details={"retry_after_s": retry_after},
        )
    return value


def check_challenge_limits(ip: str | None, installation_id: str) -> None:
    if ip:
        _hit(f"challenge:ip:{ip}", int(get_setting("activation_ip_limit_per_minute") or 60), 60)
    _hit(f"challenge:inst:{installation_id}", 30, 60)


def check_activation_limits(ip: str | None, installation_id: str, normalized_code: str) -> None:
    if ip:
        _hit(f"activation:ip:{ip}", int(get_setting("activation_ip_limit_per_minute") or 60), 60)
    _hit(
        f"activation:inst:{installation_id}",
        int(get_setting("activation_installation_limit_per_hour") or 10),
        3600,
    )
    _hit(
        f"activation:code:{code_fingerprint(normalized_code)}",
        int(get_setting("activation_code_limit_per_hour") or 12),
        3600,
    )


def check_sync_limits(ip: str | None, activation_id: str) -> None:
    if ip:
        _hit(f"sync:ip:{ip}", int(get_setting("sync_ip_limit_per_minute") or 120), 60)
    _hit(f"sync:act:{activation_id}", 60, 60)
