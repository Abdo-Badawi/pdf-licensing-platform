from __future__ import annotations

import base64
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    padding_needed = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding_needed)


def canonical_json_bytes(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def public_key_fingerprint(public_key_b64: str) -> str:
    """SHA-256 of the installation public key bytes (base64-decoded when possible)."""
    raw = public_key_b64.strip()
    try:
        decoded = base64.b64decode(raw, validate=True)
    except Exception:
        decoded = raw.encode("utf-8")
    return hashlib.sha256(decoded).hexdigest()


def canonical_signing_body(raw_body: bytes) -> bytes:
    """Canonical request body used for proof signatures.

    The nonce_signature field is blanked before canonical JSON serialization so
    the client can sign the request without a circular dependency. Both sides
    must use sorted keys, compact separators, and UTF-8 without ASCII escaping.
    """
    try:
        data = json.loads((raw_body or b"{}").decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return b"{}"
    if not isinstance(data, dict):
        return b"{}"
    data["nonce_signature"] = ""
    return canonical_json_bytes(data)


def proof_message(*, method: str, path: str, body: bytes, challenge_id: str, nonce: str) -> bytes:
    body_hash = hashlib.sha256(body or b"").hexdigest()
    return "\n".join(["v1", method.upper(), path, body_hash, challenge_id, nonce]).encode("utf-8")


@lru_cache(maxsize=1)
def load_signing_keys() -> dict[str, ed25519.Ed25519PrivateKey]:
    """Load Ed25519 private keys. Production keys come from a secret store/env."""
    raw = settings.ENTITLEMENT_SIGNING_KEYS_JSON.strip()
    keys: dict[str, ed25519.Ed25519PrivateKey] = {}
    if raw:
        try:
            mapping = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ImproperlyConfigured("ENTITLEMENT_SIGNING_KEYS_JSON is not valid JSON") from exc
        for kid, pem in mapping.items():
            keys[kid] = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
        if settings.ENTITLEMENT_SIGNING_KID not in keys:
            raise ImproperlyConfigured("The active ENTITLEMENT_SIGNING_KID is missing from the key registry")
        return keys

    if settings.REQUIRE_ENV_SIGNING_KEY and not settings.DEBUG:
        raise ImproperlyConfigured("Ed25519 signing keys must be provided through the environment")

    path: Path = settings.ENTITLEMENT_SIGNING_KEY_FILE
    if not path.exists():
        # Tests use an in-memory key; development may create a local key file.
        # Production must provide keys through the environment.
        if getattr(settings, "TESTING", False):
            keys[settings.ENTITLEMENT_SIGNING_KID] = ed25519.Ed25519PrivateKey.generate()
            return keys
        if not settings.DEBUG:
            raise ImproperlyConfigured(f"Signing key file not found: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        private_key = ed25519.Ed25519PrivateKey.generate()
        pem = private_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        path.write_bytes(pem)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    private_key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    keys[settings.ENTITLEMENT_SIGNING_KID] = private_key
    return keys


def active_private_key() -> ed25519.Ed25519PrivateKey:
    return load_signing_keys()[settings.ENTITLEMENT_SIGNING_KID]


def public_key_b64_for_kid(kid: str | None = None) -> str:
    kid = kid or settings.ENTITLEMENT_SIGNING_KID
    private_key = load_signing_keys()[kid]
    raw = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return base64.b64encode(raw).decode("ascii")


def sign_entitlement(payload: dict, kid: str | None = None) -> tuple[str, str]:
    kid = kid or settings.ENTITLEMENT_SIGNING_KID
    signature = load_signing_keys()[kid].sign(canonical_json_bytes(payload))
    return b64url_encode(canonical_json_bytes(payload)), b64url_encode(signature)


def verify_entitlement(payload_b64: str, signature_b64: str, kid: str | None = None) -> dict:
    kid = kid or settings.ENTITLEMENT_SIGNING_KID
    key = load_signing_keys()[kid].public_key()
    payload_bytes = b64url_decode(payload_b64)
    key.verify(b64url_decode(signature_b64), payload_bytes)
    return json.loads(payload_bytes.decode("utf-8"))


def load_client_public_key(public_key_b64: str, algorithm: str):
    raw = public_key_b64.strip()
    if raw.startswith("-----BEGIN"):
        key = serialization.load_pem_public_key(raw.encode("utf-8"))
        return key
    data = base64.b64decode(raw, validate=True)
    return serialization.load_der_public_key(data)


def verify_request_signature(
    *, public_key_b64: str, algorithm: str, message: bytes, signature_b64: str
) -> bool:
    try:
        key = load_client_public_key(public_key_b64, algorithm)
        signature = b64url_decode(signature_b64)
        if algorithm == "ECDSA_P256":
            if not isinstance(key, ec.EllipticCurvePublicKey):
                return False
            key.verify(signature, message, ec.ECDSA(hashes.SHA256()))
        elif algorithm == "RSA_2048":
            if not isinstance(key, rsa.RSAPublicKey):
                return False
            key.verify(signature, message, padding.PKCS1v15(), hashes.SHA256())
        else:
            return False
        return True
    except (InvalidSignature, ValueError, TypeError, UnicodeDecodeError):
        return False
