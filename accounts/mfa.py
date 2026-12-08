from __future__ import annotations

import pyotp
from django.utils import timezone


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def totp_provisioning_uri(secret: str, email: str, issuer: str = "PDF Licensing") -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name=issuer)


def verify_totp(secret: str, code: str, valid_window: int = 1) -> bool:
    if not secret or not code:
        return False
    return bool(pyotp.TOTP(secret).verify(str(code).strip().replace(" ", ""), valid_window=valid_window))


def utc_now_iso() -> str:
    return timezone.now().isoformat().replace("+00:00", "Z")
