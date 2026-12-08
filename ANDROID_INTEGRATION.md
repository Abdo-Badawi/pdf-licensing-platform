# Android Licensing Client — Integration Guide

**Backend contract:** `/api/v1/` · Revision 4 (normative)
**Audience:** Android engineers integrating the licensing SDK/service into the paid PDF application.
**Server:** Django + DRF, PostgreSQL, Ed25519 entitlement signing.

This document is the complete Android-side contract: every request field, every response field, what each value means, every error, the exact cryptographic proof, offline enforcement, updates, notifications, reactivation, and security requirements.

---

## 1. What the Android app must build

The licensing layer is isolated from PDF rendering and annotation. Suggested components (names are normative enough for the backend contract):

| Component | Responsibility |
|---|---|
| `InstallationKeyManager` | Creates one ECDSA P-256 key pair per installation in Android Keystore (RSA-2048 fallback on API 18–22). Private key is non-exportable. Exposes the public key (base64 DER/SPKI) and SHA-256 fingerprint. |
| `ChallengeClient` | Calls `/auth/challenge`, signs the canonical request, and attaches the proof. |
| `ActivationManager` | Collects identity signals/metadata, calls `/activation` (`activate` or `request_reactivation`), validates and stores the entitlement. |
| `EntitlementVerifier` | Verifies the Ed25519 signature, schema, `device_key_fp`, `serial`, status, expiry, and deadlines on every load. |
| `LicenseRepository` | Persists the signed entitlement, highest accepted serial, server time anchor, and policy snapshot. |
| `TrustedClock` | Maintains server-time anchor, monotonic elapsedRealtime, and persisted checkpoint across reboot/power loss. |
| `OfflinePolicyManager` | Computes the earliest lock instant from expiry and the offline enforcement deadline; locks the whole paid workspace at that instant. |
| `SyncManager` | Runs sync at activation, launch, foreground, connectivity, after boot, periodic interval, warning windows, and manual. Exponential backoff with jitter capped at 1 hour. |
| `ReminderManager` | Persists warning milestones; shows a persistent banner and only the most recent missed milestone. |
| `NotificationInbox` | Stores server messages locally and reports `received`/`read` in later sync calls. |
| `AppUpdateManager` | Downloads the APK in the background, verifies SHA-256 and the signing certificate, then opens the package installer. |
| `LicenseGate` | Blocks the PDF workspace at the exact lock instant. Activation, sync, support, and updater recovery screens remain usable. Never deletes PDFs or annotations. |
| `SecureLocalStorage` | Excludes licensing files from backup/transfer, protects against ordinary local rollback, and documents rooted-device residual risk. |

**Non-negotiables**

- `android:allowBackup="false"`, and licensing files/preferences/databases excluded from Auto Backup and device-to-device transfer.
- No private key or activation code in logs.
- The app never treats a local boolean as permission. Every workspace entry verifies the stored entitlement.
- A failed network call never renews the offline grace.
- The whole paid PDF workspace locks at the earliest deadline; autosave first, never delete user documents.
- The app must not depend on Google Play Services or Firebase.

---

## 2. Base URL and protocol

```
https://<device-api-host>/api/v1/
```

- JSON only, UTF-8, HTTPS/TLS 1.2+.
- All timestamps are ISO-8601 UTC (`2027-01-01T12:00:00Z`). The server stores timezone-aware UTC.
- Send `X-Api-Version: 1` on every request. The server rejects unsupported versions with `INCOMPATIBLE_API_VERSION`.
- Send a unique `X-Request-ID` header per HTTP attempt (UUID). The activation/sync body also contains a `request_id`; that body value is the idempotency key and is echoed in the response.
- The three Android business operations are:
  1. `POST /auth/challenge` — security preflight, single-use nonce.
  2. `POST /activation` — `activate` or `request_reactivation`.
  3. `POST /sync` — one call for license state, entitlement, time anchor, deadlines, notifications, acknowledgements, update metadata, and instructions.
- APK download is a file transfer using the short-lived URL returned by sync. It is not a fourth business operation.
- There are **no** separate Android status, notification list, identity-config, or update-check endpoints in v1.

### 2.1 Error envelope

Every failure uses:

```json
{
  "error": {
    "code": "DEVICE_LIMIT_REACHED",
    "message": "License already in use. The device limit has been reached.",
    "request_id": "c0e9c4b6-...",
    "details": { "max_devices": 1, "active_devices": 1 }
  }
}
```

`message` is localized from `Accept-Language` (`ar` or `en`). Show it only after mapping the stable `code`; never parse messages.

| Code | HTTP | Meaning | Android action |
|---|---|---|---|
| `INVALID_CODE` | 400 | Code unknown, invalidated, or intentionally generic | Show invalid code; keep activation screen. Never reveal near-valid codes. |
| `LICENSE_EXPIRED` | 403 | Absolute expiry passed | Lock workspace; keep sync/support/update screens. |
| `LICENSE_SUSPENDED` | 403 | Suspended by admin | Lock; retry sync on schedule/manual; unlock on later valid entitlement. |
| `LICENSE_REVOKED` | 403 | Permanently revoked | Lock; support instructions. |
| `DEVICE_LIMIT_REACHED` | 409 | `max_devices` Active activations used, or this installation/key already conflicts | Offer **Request reactivation**; do not loop activation. |
| `REACTIVATION_PENDING` | 409/202 | A request exists and is waiting for staff | Explain that the old slot is **not** freed; check later by retrying activation. |
| `REACTIVATION_REJECTED` | 409 | The request was rejected | Show support instructions; do not auto-retry the same installation. |
| `DEVICE_BLOCKED` / `ACTIVATION_BLOCKED` | 403 | Device blocked | Lock; contact support. |
| `ACTIVATION_RELEASED` | 403 | Activation released | Lock; the customer must activate again (new slot) or contact support. |
| `IDENTITY_CONFLICT` | reserved | Reserved for legacy servers; Revision 4 does **not** auto-match identities | Do not implement automatic matching. |
| `INVALID_CHALLENGE` | 401 | Challenge missing, expired, consumed, or bound to another installation | Request a new challenge and retry once. |
| `INVALID_PROOF` | 401 | Signature, key, algorithm, or installation mismatch | Do not retry blindly; re-create the challenge. If persistent, reinstall key/activate. |
| `RATE_LIMITED` | 429 | Per-IP/installation/code limit | Honor `Retry-After`; exponential backoff with jitter. |
| `IDEMPOTENCY_CONFLICT` | 409 | Same `request_id` with different body | Generate a fresh `request_id`. |
| `INCOMPATIBLE_API_VERSION` | 400 | Unsupported `X-Api-Version` | Show mandatory update. |
| `INVALID_REQUEST` | 400/415/413 | Schema, JSON content type, or size problem | Fix request; do not retry unchanged. |
| `INTERNAL_ERROR` | 500 | Transient server failure | Retry with backoff; keep current entitlement until its real deadline. |

**Retry rules:** transient failures (network, DNS/TLS, 5xx, 429) use exponential backoff with jitter capped at 1 hour. Authoritative denials apply the lock state. A malformed response is never permission to continue indefinitely.

---

## 3. Installation key pair

Create **one key pair per installation**:

- API 23+: ECDSA P-256 in Android Keystore, `setUserAuthenticationRequired(false)` (displays are unattended), hardware-backed where available (`key_protection = "hardware_backed"`).
- If only Keystore software keys are available: `key_protection = "keystore"`.
- API 18–22 fallback: RSA-2048, `key_protection = "software"`; document that this is weaker.
- Algorithm string sent to the server: `ECDSA_P256` or `RSA_2048`.
- Public key encoding: **standard base64 of the DER SubjectPublicKeyInfo (SPKI)** bytes. Do not send PEM.
- `device_key_fp` (server-computed) is `SHA-256` of the **base64-decoded public key bytes**, lowercase hex.

The installation is identified by a random `installation_id` UUID generated once and stored with the key. Reinstall normally creates a new UUID and key → manual reactivation. Copied app data/entitlement without the private key fails the proof and cannot sync.

Do not use Android ID or any hardware signal as an automatic identity/slot mechanism. Identity signals are diagnostic (Section 6).

---

## 4. Request proof (challenge + signature)

### 4.1 Step 1 — challenge

`POST /auth/challenge`

```json
{
  "installation_id": "8b5f2f1d-...",
  "public_key": "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE...",
  "algorithm": "ECDSA_P256",
  "key_protection": "hardware_backed"
}
```

Response `200`:

```json
{
  "challenge_id": "4d3c1b2a-...",
  "nonce": "Wl6f...base64url...",
  "expires_at": "2026-12-08T12:02:00Z",
  "server_time": "2026-12-08T12:00:00Z",
  "api_version": "1",
  "request_id": "..."
}
```

- The nonce is random, single-use, valid ~120 seconds, bound to `installation_id` + `public_key` + algorithm.
- The server does not trust the device clock for nonce expiry.
- Request a fresh challenge for every activation/sync attempt. Do not cache/reuse it.

### 4.2 Step 2 — canonical proof

Build the request body with `"nonce_signature": ""`. Canonicalize it exactly as:

- JSON object with **sorted keys**
- compact separators `,` and `:` (no spaces)
- UTF-8, `ensure_ascii=false`
- **remove/blank the `nonce_signature` field** before canonicalization (this avoids a circular signature)

Compute:

```
body_hash = lowercase_hex(SHA-256(canonical_body_with_blank_nonce_signature))
message    = "v1\n" + METHOD + "\n" + PATH + "\n" + body_hash + "\n" + challenge_id + "\n" + nonce
signature  = base64url(ECDSA-P256-SHA256(private_key, message))
             or base64url(RSA-PKCS1v15-SHA256(private_key, message))
```

`PATH` is exactly the request path without query string, e.g. `/api/v1/activation` or `/api/v1/sync`. `METHOD` is uppercase. `base64url` is URL-safe base64 **without padding**.

Place the signature in `nonce_signature` and send the full JSON body. The server re-parses, blanks `nonce_signature`, canonicalizes identically, and verifies the signature against the public key bound to the challenge. The challenge is consumed atomically.

**Kotlin sketch**

```kotlin
fun canonicalBody(body: JSONObject): ByteArray {
    val clone = JSONObject(body.toString())
    clone.put("nonce_signature", "")
    val sorted = clone.keys().asSequence().sorted().joinToString(",") { key ->
        JSONObject.quote(key) + ":" + canonicalValue(clone.get(key))
    }
    return ("{" + sorted + "}").toByteArray(Charsets.UTF_8)
}

fun canonicalValue(value: Any?): String = when (value) {
    null, JSONObject.NULL -> "null"
    is JSONObject -> value.keys().asSequence().sorted().joinToString(
        separator = ",", prefix = "{", postfix = "}"
    ) { key -> JSONObject.quote(key) + ":" + canonicalValue(value.get(key)) }
    is JSONArray -> (0 until value.length()).joinToString(
        separator = ",", prefix = "[", postfix = "]"
    ) { index -> canonicalValue(value.get(index)) }
    is String -> JSONObject.quote(value)
    is Number, is Boolean -> value.toString()
    else -> JSONObject.quote(value.toString())
}

fun signRequest(
    method: String,
    path: String,
    body: JSONObject,
    challengeId: String,
    nonce: String,
    privateKey: PrivateKey
): String {
    val canonical = canonicalBody(body)
    val hash = MessageDigest.getInstance("SHA-256").digest(canonical)
        .joinToString("") { "%02x".format(it) }
    val message = listOf("v1", method.uppercase(), path, hash, challengeId, nonce)
        .joinToString("\n")
        .toByteArray(Charsets.UTF_8)
    val signature = Signature.getInstance("SHA256withECDSA").run {
        initSign(privateKey); update(message); sign()
    }
    return Base64.encodeToString(signature, Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING)
}
```

Production code should use a JSON library with deterministic sorted output (Moshi/Gson configured, kotlinx.serialization with explicit ordering) rather than hand-building JSON strings. Test against the server before shipping.

---

## 5. Activation

`POST /activation`

### 5.1 Request

```json
{
  "request_id": "7f4c1b9e-...",
  "action": "activate",
  "activation_code": "ABCD-EFGH-JKLM-NPQR-STUV",
  "installation_id": "8b5f2f1d-...",
  "public_key": "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE...",
  "algorithm": "ECDSA_P256",
  "key_protection": "hardware_backed",
  "challenge_id": "4d3c1b2a-...",
  "nonce_signature": "MEUCIQ...",
  "app_version_name": "1.0.0",
  "app_version_code": 10000,
  "device_time_utc": "2026-12-08T12:00:05Z",
  "identity_signals": [
    {"type": "android_id", "value": "9774d56d682e549c", "source": "Settings.Secure", "read_status": "ok"},
    {"type": "hardware_serial", "value": "SN123456789", "source": "Build.getSerial", "read_status": "permission_denied"}
  ],
  "device_metadata": {
    "manufacturer": "Samsung",
    "model": "QM55B",
    "product": "qm55",
    "android_release": "11",
    "android_sdk": 30,
    "build_fingerprint": "samsung/qm55/qm55:11/...",
    "display_name": "Lobby Display",
    "install_metadata": {"first_install": true}
  },
  "reactivation_reason": "",
  "previous_activation_id": null
}
```

- `request_id` is the **idempotency key**. Repeating the exact same body returns the original result without consuming another slot or serial.
- `activation_code` is sent only over TLS and must never be logged or persisted in plain analytics.
- `device_time_utc` is **diagnostic only** in Revision 4; it does not gate activation. The app should still send its best estimate.
- `identity_signals` are informational. Revision 4 does **not** auto-match, recover, or reject based on them. Send every signal the app can read; mark `read_status` honestly.

### 5.2 Success response `200`

```json
{
  "request_id": "7f4c1b9e-...",
  "activation_id": "2c8e...",
  "license": {
    "id": "5a1...",
    "type": "lifetime",
    "status": "active",
    "starts_at": "2026-12-08T12:00:00Z",
    "expires_at": null,
    "timezone": "Africa/Cairo",
    "max_devices": 3,
    "active_devices": 1
  },
  "server_time": "2026-12-08T12:00:00Z",
  "server_time_utc": "2026-12-08T12:00:00Z",
  "entitlement": {
    "payload": "eyJhY3RpdmF0aW9uX2lkIjoi...",
    "signature": "MEUCIQ..."
  },
  "sync_policy": {
    "sync_interval_seconds": 86400,
    "offline_grace_seconds": 2592000,
    "offline_enforcement_deadline": "2027-01-07T12:00:00Z"
  },
  "warnings": {
    "sync_offsets_seconds": [604800, 259200, 86400],
    "expiry_offsets_seconds": [259200, 172800, 86400]
  },
  "instructions": {
    "sync_after_seconds": 86400,
    "foreground_min_age_seconds": 3600,
    "retry_backoff_max_seconds": 3600,
    "message": "License verified. The next sync is due within 24 hour(s)."
  }
}
```

### 5.3 Reactivation request

`POST /activation` with `"action": "request_reactivation"`.

Response `202` (not the error envelope):

```json
{
  "request_id": "...",
  "status": "pending",
  "code": "REACTIVATION_PENDING",
  "message": "Your reactivation request is pending administrator review.",
  "reactivation_request_id": "bb72...",
  "server_time": "2026-12-08T12:00:00Z",
  "license": {"id": "5a1...", "status": "active"}
}
```

- The request does **not** free a slot.
- Staff review the old/new details and either release one selected old activation and approve, or reject.
- After approval, the user retries ordinary `activate` with a fresh challenge. The new installation consumes a slot.
- The old offline installation may keep working until its last signed deadline; the dashboard warns staff about this.
- The request includes `reactivation_reason`, the new installation key, signals, metadata, app version, and optionally `previous_activation_id`.

### 5.4 Activation decision order

The backend evaluates in this order so errors do not help code guessers:

1. `INVALID_CODE` for unknown/invalidated code.
2. License `LICENSE_REVOKED` / `LICENSE_EXPIRED` / `LICENSE_SUSPENDED`.
3. Challenge/proof validation.
4. For `request_reactivation`: create or return pending request; no slot change.
5. For `activate`, inside a transaction with a row lock on the license:
   - same installation + same key already Active → reissue a fresh entitlement without consuming a slot;
   - pending reactivation → `REACTIVATION_PENDING`;
   - capacity: Active activations ≥ `max_devices` → `DEVICE_LIMIT_REACHED`;
   - otherwise create `Activation` + installation key + entitlement.
6. Reactivation approval releases only the selected old activation.

**Idempotency:** repeating the same `request_id` and body returns the stored original result. A different body with the same `request_id` returns `IDEMPOTENCY_CONFLICT`.

---

## 6. Identity signals — informational only

Send the signals the app can read. Never block activation because a signal is missing, and never decide slots from them.

Each element:

```json
{"type": "android_id", "value": "raw value", "source": "Settings.Secure", "read_status": "ok"}
```

| Signal type | Typical source | Notes |
|---|---|---|
| `android_id` | `Settings.Secure.ANDROID_ID` | Always collect if available. |
| `hardware_serial` | `Build.getSerial()` / `Build.SERIAL` | May need permission/Device Owner; placeholder values are common. |
| `system_property_serial` | `ro.serialno`, `ro.boot.serialno` | Firmware-dependent. |
| `widevine_id` | MediaDrm `PROPERTY_DEVICE_UNIQUE_ID` | L1 devices usually stable. |
| `ethernet_mac` / `wifi_mac` | `NetworkInterface` / `WifiInfo` | Randomized/hidden on newer Android. |
| `oem_sdk_id` | Manufacturer SDK | Most reliable on some interactive displays. |
| Device Owner values | `getEnrollmentSpecificId`, serial under Device Owner | Managed displays only. |
| `manual_serial` | Typed/scanned from the display label | Declared, not verified by the backend. |
| `marker_file` / `settings_marker` | App-planted random token | Survives reinstall, not factory reset. |
| `play_services_*` | Block Store / Device Recall / App Set ID | Only if Play Services exist. |
| `key_attestation` | Keystore attestation chain | Informational evidence; not an ID. |
| descriptive metadata | model/manufacturer/build/RAM/storage/screen/key protection | Support only. |

- Values are stored raw for support.
- `changed_identity_signals` in sync updates the stored list.
- Placeholder/empty values are ignored by reporting but may be stored.
- Factory reset and reinstall are handled by **manual reactivation**, not identity matching.

---

## 7. Entitlement

The response contains:

```json
"entitlement": {
  "payload": "<base64url canonical JSON>",
  "signature": "<base64url Ed25519 signature>"
}
```

Decode `payload` (base64url) to canonical JSON and verify `signature` with the embedded Ed25519 public key for `kid`. The signed payload:

```json
{
  "v": 1,
  "kid": "k1",
  "license_id": "5a1...",
  "activation_id": "2c8e...",
  "device_key_fp": "sha256-of-installation-public-key",
  "status": "active",
  "license_type": "lifetime",
  "issued_at": "2026-12-08T12:00:00Z",
  "server_time": "2026-12-08T12:00:00Z",
  "expires_at": null,
  "sync_interval_seconds": 86400,
  "offline_grace_seconds": 2592000,
  "offline_enforcement_deadline": "2027-01-07T12:00:00Z",
  "sync_warning_offsets_seconds": [604800, 259200, 86400],
  "expiry_warning_offsets_seconds": [259200, 172800, 86400],
  "serial": 7,
  "policy_version": 3,
  "timezone": "Africa/Cairo",
  "max_devices": 3
}
```

### 7.1 Verification on every load and before workspace access

1. `kid` is embedded and trusted.
2. Ed25519 signature is valid over the **exact decoded payload bytes**, not a re-serialization.
3. `device_key_fp` equals the SHA-256 fingerprint of this installation’s public key.
4. `serial` is **not lower** than the highest accepted serial (anti-rollback).
5. `issued_at` is not in the future beyond a small tolerance.
6. `status` is `active` (or `pending` only if your product allows pre-start); `expires_at` / `offline_enforcement_deadline` are still in the future per trusted time.
7. Policy fields are within sane bounds.

If any check fails: **lock the workspace** (`ENTITLEMENT_INVALID`) and require sync/activation/support; never fall back to a boolean or an older lower serial.

### 7.2 Highest serial

Persist `highest_serial` separately from the entitlement. Reject an entitlement with a lower serial even if its signature is valid (local rollback / replay). Accepting a newer serial is atomic with storing the new entitlement and anchor.

---

## 8. Offline policy and trusted time

One policy in Revision 4; there is no “Policy A/B” mode.

- `sync_interval_seconds` — how often the client should attempt sync (scheduling hint).
- `offline_grace_seconds` — hard limit since the last **successful validated sync**.
- `offline_enforcement_deadline = server_time + offline_grace_seconds` on every successful activation/sync.
- License `expires_at` is an absolute instant (or `null` for Lifetime).
- **Lock at the earliest of `expires_at` and `offline_enforcement_deadline`.** Lifetime licenses still obey offline grace.
- `sync_interval_seconds` never extends grace. Never compute deadline as interval + grace.
- A failed sync never renews the deadline.

### 8.1 Trusted time algorithm

1. **Anchor** on activation/successful sync: `(server_time, elapsedRealtime, boot_id)`.
2. Within a boot: `trusted_now = anchor.server_time + (elapsedRealtime - anchor.elapsedRealtime)`. Wall clock is ignored.
3. **Checkpoint** persist `(trusted_time, wall_clock, boot_id)` after sync, every 5 minutes while running, on pause/stop, and on `ACTION_SHUTDOWN` (best effort).
4. After power-off/reboot/power cut:
   - Sync immediately when network is up; a success replaces everything with server time.
   - Until then, if `wall_now >= checkpoint.wall_clock`:
     `trusted_now = checkpoint.trusted_time + (wall_now - checkpoint.wall_clock)`, flagged `estimated`.
   - If `wall_now < checkpoint.wall_clock` (RTC reset/rollback): `trusted_now = checkpoint.trusted_time`; raise `clock_anomaly`.
5. Trusted time never moves backward except through server sync.
6. On sync, replace anchor/checkpoint with authoritative server time.

### 8.2 Clock anomalies

If the wall clock jumps back more than 5 minutes relative to the monotonic estimate/checkpoint:

- set `clock_anomaly = true` locally,
- show a banner asking the user to connect or correct date/time,
- report `clock_anomaly: true` in the next sync.
- The backend stores the flag. The app keeps enforcing deadlines using trusted time; a successful sync re-anchors. Do not use the device clock as the source of truth.

`device_time_utc` remains diagnostic. A wrong timezone alone is not an error; a moved clock can be detected by the trusted-time model.

### 8.3 Lock behavior

At the exact lock instant:

- autosave the open document,
- preserve all local PDFs, annotations, settings, and licensing state,
- lock the entire paid PDF workspace,
- keep activation, sync, support, and mandatory updater screens available,
- never delete user data.

---

## 9. Unified sync

`POST /sync`

### 9.1 Request

```json
{
  "request_id": "0f1e2d3c-...",
  "installation_id": "8b5f2f1d-...",
  "activation_id": "2c8e...",
  "challenge_id": "9a8b...",
  "nonce_signature": "MEUCIQ...",
  "app_version_name": "1.0.0",
  "app_version_code": 10000,
  "trigger": "manual",
  "device_time_utc": "2026-12-08T13:00:00Z",
  "last_applied_entitlement_serial": 7,
  "clock_anomaly": false,
  "changed_identity_signals": [],
  "changed_device_metadata": {},
  "notification_acks": [
    {"notification_id": "3b...", "received_at": "2026-12-08T12:30:00Z", "read_at": "2026-12-08T12:31:00Z"}
  ],
  "update_state": {"installed_version_code": 10000, "downloaded_release_id": null},
  "local_sync_failures": [
    {"at": "2026-12-08T11:00:00Z", "reason": "network_timeout"}
  ]
}
```

`trigger` ∈ `launch`, `foreground`, `connectivity`, `periodic`, `after_boot`, `warning`, `manual`.

The challenge for sync is created with the **same installation_id and public key** stored on the activation. The server verifies the proof against the activation key and installation. Sync also requires `activation_id`.

### 9.2 Response `200`

```json
{
  "request_id": "0f1e2d3c-...",
  "server_time": "2026-12-08T13:00:00Z",
  "server_time_utc": "2026-12-08T13:00:00Z",
  "license": {
    "id": "5a1...",
    "type": "lifetime",
    "status": "active",
    "starts_at": "...",
    "expires_at": null,
    "timezone": "Africa/Cairo",
    "max_devices": 3,
    "active_devices": 1
  },
  "activation": {"id": "2c8e...", "status": "active"},
  "entitlement": {"payload": "...", "signature": "..."},
  "sync_policy": {
    "sync_interval_seconds": 86400,
    "offline_grace_seconds": 2592000,
    "offline_enforcement_deadline": "2027-01-07T13:00:00Z"
  },
  "warnings": {
    "sync_offsets_seconds": [604800, 259200, 86400],
    "expiry_offsets_seconds": [259200, 172800, 86400]
  },
  "notifications": [
    {
      "id": "3b...",
      "title": "Scheduled maintenance",
      "body": "The service will be unavailable tonight.",
      "title_en": "Scheduled maintenance",
      "title_ar": "صيانة مجدولة",
      "body_en": "The service will be unavailable tonight.",
      "body_ar": "ستكون الخدمة غير متاحة الليلة.",
      "priority": "high",
      "type": "maintenance",
      "created_at": "2026-12-08T10:00:00Z",
      "expires_at": "2026-12-20T00:00:00Z",
      "delivered_at": "2026-12-08T13:00:00Z"
    }
  ],
  "update": {
    "available": true,
    "release_id": "...",
    "version_name": "1.1.0",
    "version_code": 10100,
    "policy": "mandatory",
    "mandatory_now": false,
    "mandatory_after": "2026-12-31T00:00:00Z",
    "min_supported_version_code": 10000,
    "release_notes": "…",
    "release_notes_en": "…",
    "release_notes_ar": "…",
    "download_url": "https://host/api/v1/updates/<id>/download?token=...",
    "size_bytes": 12345678,
    "sha256": "hex",
    "signing_certificate_sha256": "hex",
    "install_mode_hint": "user_prompt"
  },
  "instructions": {
    "sync_after_seconds": 86400,
    "foreground_min_age_seconds": 3600,
    "retry_backoff_max_seconds": 3600,
    "message": "License verified…"
  }
}
```

`update` is `null` when no newer published release applies. `notifications` contains unread and unexpired messages; it may be empty.

### 9.3 What the app does with a sync response

1. Verify the new entitlement (Section 7) **before** resetting the local offline deadline.
2. Persist entitlement + anchor + highest serial + policy atomically.
3. Apply the new deadline (replaces the old one only on success).
4. Store notifications locally (deduplicate by ID) and show them.
5. Send `received`/`read` acknowledgements in the **next** sync, not in this request (unless you already acknowledged previously).
6. Download/update state: if an update is available, download in the background; never interrupt an active document.
7. Restart the reminder cycle from the new deadline/expiry.
8. Persist `instructions.sync_after_seconds` as the next scheduling hint; use `foreground_min_age_seconds` for launch/foreground checks.

If sync fails or the response is malformed: keep the current valid entitlement until its real deadline, do **not** reset sync time, do **not** accept unsigned policy changes, offer manual retry.

### 9.4 Sync triggers

| Trigger | Rule |
|---|---|
| After activation | Immediately. |
| App launch / foreground | If last successful sync is older than `foreground_min_age_seconds` (default 1 h). |
| After boot/power-off | Immediately when network is available; retry hourly while time is `estimated`. |
| Connectivity regained | If last sync older than 15 minutes. |
| Periodic | Every `sync_interval_seconds` (server hint) when online; in-app timer while foregrounded (displays often stay on). |
| Warning window | Retry every hour. |
| Manual “Sync now” | Always. |
| Failure | Exponential backoff with jitter, capped at 1 hour. |
| Inside reminder window | Every hour. |

The interval is only the latest moment a sync must succeed. Connecting more often is expected and free of penalty.

---

## 10. Notifications

- Server inbox only; no push/Firebase dependency.
- Sync returns unread, unexpired messages matching the device/customer scope.
- Customer-wide messages also reach devices activated after publication, until expiry.
- Store locally; deduplicate by `id`; never treat delivery as guaranteed while offline.
- Report `received_at` and `read_at` in the next sync `notification_acks`. Acknowledging in the same sync that delivered it is allowed but not required.
- Use `title`/`body` (localized by `Accept-Language`) for display; use `title_en/title_ar` for in-app language switching.
- Priority: `low`, `normal`, `high`, `urgent`.

---

## 11. Updates (sideloaded APK)

One stable release channel in v1. Sync returns metadata and a short-lived download URL.

1. Download in the background, ideally within the configured quiet window (default 02:00–05:00), without interrupting an active session.
2. Verify the downloaded file’s SHA-256 equals `sha256`.
3. Verify the APK signing certificate SHA-256 equals `signing_certificate_sha256` (and that it matches the expected release identity).
4. Open the Android package installer. On unmanaged displays, user confirmation is expected; Device Owner/MDM may allow silent install.
5. Optional releases may be deferred. Mandatory:
   - before `mandatory_after`, show a strong reminder;
   - at/after `mandatory_after`, versions below `min_supported_version_code` cannot open the workspace (`MANDATORY_UPDATE_REQUIRED`), but the updater/recovery UI stays accessible.
6. An update never renews the license, extends the deadline, or bypasses expiry.
7. A notification or arbitrary URL can never trigger installation.

Download URL token is valid for 15 minutes and is bound to the activation and release ID. Requesting it does not require a challenge; the token is the authorization. Re-sync to get a fresh URL if it expires.

---

## 12. Local state and anti-rollback

Persist securely (exclude from backup/transfer):

- installation UUID + Keystore alias,
- signed entitlement (payload + signature) + `highest_serial`,
- server-time anchor `(server_time, elapsedRealtime, boot_id)`,
- checkpoint `(trusted_time, wall_clock, boot_id)`,
- last successful sync time / `last_applied_serial`,
- notification inbox and acks,
- reminder milestones,
- downloaded update state,
- local sync failures for diagnostics.

Recommendations:

- Android Keystore keys are non-exportable where supported.
- Keep a separate monotonic counter (e.g., DataStore with a checksum, or a hardware-backed keystore-wrapped value) to detect rollback.
- Encrypt sensitive local values with a Keystore-derived key.
- Validate signature and `device_key_fp` on every workspace entry, not at startup only.
- Document residual risk: rooted devices, firmware modification, and a compromised OS are not perfectly defendable. Do not claim otherwise.

---

## 13. UX rules

- Activation screen accepts a code in any grouping/case; the server normalizes spaces/hyphens/case.
- A reactivation screen explains clearly: **“The old slot is not freed until staff approve. After approval, retry activation.”**
- Lock screen:
  - reason (expired, suspended, revoked, released, blocked, entitlement invalid, mandatory update, etc.),
  - “Sync now” / “Check again”,
  - “Open support” / contact information,
  - mandatory update button,
  - correction guidance for clock anomalies,
  - never deletes local documents.
- Warnings:
  - persistent banner during warning windows,
  - show only the most recent missed milestone, persist milestones to avoid repeated spam,
  - sync warnings count down to offline deadline; expiry warnings count down to `expires_at`.
- Sync status / last sync / next due / offline deadline should be visible in Settings or an About screen.
- Never show raw activation codes or private keys in logs, analytics, or crash reports.

---

## 14. End-to-end sequences

### 14.1 First activation

1. Generate `installation_id` + key pair.
2. Collect available identity signals + descriptive metadata.
3. `POST /auth/challenge`.
4. Build activation body, canonicalize with blank `nonce_signature`, sign.
5. `POST /activation` (`activate`).
6. Verify entitlement signature/fingerprint/serial/status/deadline.
7. Persist entitlement, anchor, highest serial, policy.
8. Open workspace and immediately `POST /sync` (fresh challenge).
9. Verify/persist new entitlement; update notifications/update state.

### 14.2 Reinstall / factory reset

1. New install generates a new `installation_id` + key pair.
2. `POST /activation` with `action=request_reactivation` (+ signals/metadata/reason).
3. Show “Pending review; old slot is not freed.”
4. Staff approves → selected old activation released.
5. Retry `activate` with a fresh challenge; consumes a slot.
6. If rejected → show support instructions; do not auto-loop.

### 14.3 Sync after power loss

1. Boot receiver/launch detects network.
2. Immediately request challenge + sync, ignoring minimum age.
3. If offline, use checkpoint-based trusted time; flag `clock_anomaly` if the wall clock went backwards.
4. On success, re-anchor server time and replace the deadline.
5. If the deadline already passed, lock at the exact instant; autosave first.

### 14.4 Mandatory update

1. Sync returns `update.policy = "mandatory"` and `mandatory_after`.
2. Download/verify in the background.
3. Before `mandatory_after`: remind.
4. At/after: block the workspace for versions below `min_supported_version_code`; keep the updater and activation/sync/support screens.
5. Update does not alter license state.

---

## 15. Server-side security relevant to Android

- Every entitlement is Ed25519-signed; the private key never leaves the backend. The app embeds at least two public keys for rotation.
- Installation requests are proof-of-possession signed with the installation key; copied app data without the private key fails.
- Activation codes are stored plain for authorized support retrieval, protected by role permissions, TLS, database access controls, and audit. Do not log them.
- Rate limits are applied per IP, per installation, and per keyed code fingerprint. Activation codes are never confirmed by partial matching.
- APK downloads require a short-lived signed token; APK checksum and signing certificate are verified on upload and by the app.
- Device API never accepts dashboard sessions; the dashboard never accepts device credentials.
- Identity signals are never used for automatic matching/slot release in Revision 4.

---

## 16. Test checklist (Android)

- Oldest supported Android version and every real display model.
- ECDSA P-256 Keystore + RSA-2048 fallback; key invalidation/rotation.
- Activation success, wrong code, slot full, suspended, revoked, expired.
- Reinstall/reactivation request; approval then activation; rejection.
- Sync success/failure; failed sync does not renew the deadline.
- Offline trial expiry and Lifetime offline deadline.
- Clock rollback, reboot, power cut, RTC reset; anomaly banner and lock.
- Entitlement signature tampering; `device_key_fp` mismatch; lower serial replay.
- Copied app data without private key (must fail).
- Notification received/read acks; later activation receives customer-wide messages.
- Update download, SHA-256 mismatch, certificate mismatch, mandatory gate, package installer.
- Device Owner silent install where available; unmanaged prompt path.
- Low-memory hardware; sideload prompt; TLS chain validation on oldest Android.

---

## 17. Reference: canonical message format

```
v1
POST
/api/v1/sync
9f2c...64-hex-sha256...
4d3c1b2a-...
Wl6f...nonce...
```

**Signature:** ECDSA P-256 with SHA-256 (DER signature, base64url no padding) or RSA-2048 PKCS#1 v1.5 with SHA-256. The server verifies with the public key bound to the challenge. The challenge is single-use; a failed proof consumes nothing until the signature verification succeeds, but the app should request a new challenge after any failure.
