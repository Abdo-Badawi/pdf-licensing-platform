from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs7


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cert_fingerprint_from_v1(apk_path: Path) -> str | None:
    try:
        with zipfile.ZipFile(apk_path) as archive:
            candidates = [
                name
                for name in archive.namelist()
                if name.upper().startswith("META-INF/")
                and name.upper().endswith((".RSA", ".DSA", ".EC"))
            ]
            for name in candidates:
                data = archive.read(name)
                certs = pkcs7.load_der_pkcs7_certificates(data)
                if certs:
                    return hashlib.sha256(certs[0].public_bytes(encoding=serialization.Encoding.DER)).hexdigest()
    except Exception:
        return None
    return None


def _cert_fingerprint_from_apksigner(apk_path: Path) -> str | None:
    executable = shutil.which("apksigner")
    if not executable:
        # Common Android SDK locations, including ANDROID_HOME/ANDROID_SDK_ROOT.
        sdk_roots = [
            os.getenv("ANDROID_HOME"),
            os.getenv("ANDROID_SDK_ROOT"),
            str(Path.home() / "AppData" / "Local" / "Android" / "Sdk"),
            str(Path.home() / "Android" / "Sdk"),
        ]
        candidates = []
        for root in [item for item in sdk_roots if item]:
            build_tools = Path(root) / "build-tools"
            if build_tools.exists():
                candidates.extend(sorted(build_tools.glob("*/apksigner*"), reverse=True))
        for candidate in candidates:
            if candidate.is_file():
                executable = str(candidate)
                break
    if not executable:
        return None
    command = [executable, "verify", "--print-certs", str(apk_path)]
    if os.name == "nt" and executable.lower().endswith(".bat"):
        command = ["cmd", "/c"] + command
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        for line in result.stdout.splitlines():
            if "SHA-256 digest" in line and "certificate" in line.lower():
                value = line.split(":", 1)[-1].strip().replace(":", "").lower()
                if len(value) == 64:
                    return value
    except Exception:
        return None
    return None


def signing_certificate_sha256(apk_path: Path) -> str | None:
    return _cert_fingerprint_from_v1(apk_path) or _cert_fingerprint_from_apksigner(apk_path)
