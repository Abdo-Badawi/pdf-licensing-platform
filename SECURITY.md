# Security Notes

This document records the security model and operational checklist for the backend/dashboard. The Android-specific security requirements are in [`ANDROID_INTEGRATION.md`](ANDROID_INTEGRATION.md).

## 1. Assets

| Asset | Protection |
|---|---|
| Entitlement signing private key | Secret manager/env only; never Git/APK/logs; backed up encrypted; rotation supported with `kid`. |
| Activation codes | Stored plain by specification for support retrieval. Protected by least privilege (`license_codes.view/copy/export`), TLS, DB access controls, encrypted backups, no logging, audited copy/export. |
| Device identifiers / signals | Stored raw for support. Restricted by `devices.view_identifiers`; never written to application logs. |
| Dashboard credentials | Argon2id, 12+ characters, breached/common rejection, MFA optional/required per account. |
| Sessions | Server-side registry, 30 min idle, 12 h absolute (8 h Super Admin), rotation, revocation. |
| APKs | Private storage; signed short-lived download tokens; SHA-256 + signing-certificate verification. |
| Audit trail | Append-only for ordinary admins; all sensitive actions recorded. |

## 2. Threats and controls

### Code guessing / enumeration
- Codes are 20 random characters from an unambiguous 32-character alphabet (~100 bits), grouped for display.
- Exact normalized lookup only; no partial matching from the device.
- Rate limits per IP, installation, and keyed code fingerprint; generic `INVALID_CODE`; no code in logs.

### Replay / request forgery
- Single-use challenge nonce, ~120 s, bound to installation/public key/algorithm.
- Proof of possession with installation private key over method, path, body hash, challenge, nonce.
- Entitlement `serial` anti-rollback; installation `device_key_fp` binding.
- Challenge consumed atomically; idempotency on `request_id`.

### Slot abuse / copying
- `max_devices` counts Active activations under a row lock.
- Reinstall/factory reset → manual reactivation; request never frees a slot.
- Copied entitlement/app data without the Keystore private key fails proof.
- Key mismatch on an existing installation does not replace the binding.

### Scope / privilege escalation
- Permissions and partner scope are evaluated server-side on every request.
- Scoped querysets on lists/search/overview/exports and object-level checks on details.
- Partner users cannot target all customers or outside-partner objects; license creation customer choices are scoped.
- View-only accounts are blocked by a server-side write guard plus per-view permissions.
- Only Super Admin creates/edits accounts; last active Super Admin cannot be demoted/disabled.
- Cross-partner staff scopes are explicit and audited.

### Session / account
- Strong password hashing and validation; identical login errors; lockout.
- MFA TOTP + hashed single-use recovery codes; Super Admin can reset MFA (audited, step-up).
- Invitations and password resets are single-use, hashed tokens with expiration; resending invalidates old links.
- Sessions revoked on password/MFA/permission/role/account changes.
- Step-up re-authentication for sensitive actions.

### Transport / browser
- HTTPS/HSTS, secure cookies, CSRF on every dashboard mutation.
- CSP, frame deny, nosniff, referrer policy, no dashboard CORS.
- Device API excludes dashboard session middleware and never accepts dashboard credentials.
- Dashboard never accepts device proof credentials.

### Uploads / downloads
- APK type/size checks, SHA-256 computed server-side, signing cert extracted (APK v1 PKCS#7 or `apksigner`), expected cert comparison.
- APKs are not served from `MEDIA_URL`; download requires a 15-minute signed token bound to activation + release.
- Withdrawn releases/unusable activations cannot download.

### Offline/timing
- Server time is authoritative; client uses anchors, monotonic time, checkpoints, serial anti-rollback.
- Offline grace is hard; sync interval is a hint; failed sync never extends the deadline.
- No remote-instant-lock claim for offline devices.
- Rooted/modified-device and clock-manipulation residual risks are documented, not hand-waved.

## 3. Production checklist

- [ ] `DJANGO_DEBUG=False`
- [ ] `DJANGO_SECRET_KEY` from a secret manager (not the dev fallback)
- [ ] `DATABASE_URL` PostgreSQL with least-privilege DB user
- [ ] `REQUIRE_ENV_SIGNING_KEY=True` and `ENTITLEMENT_SIGNING_KEYS_JSON` populated
- [ ] Signing key backed up; loss/recovery and rotation procedure documented and tested
- [ ] Unique staging/production signing keys; matching public key shipped per build flavor
- [ ] `DJANGO_ALLOWED_HOSTS` and `DJANGO_CSRF_TRUSTED_ORIGINS` set to real hosts
- [ ] HTTPS with a chain that validates on oldest Android; HSTS enabled
- [ ] Dashboard and device API on separate hostnames; dashboard/session cookie scoped to dashboard
- [ ] `/django-admin/` restricted or disabled; optional IP allow-list for Super Admin/dashboard
- [ ] APK storage outside the web root; backups encrypted
- [ ] `EXPECTED_APK_SIGNING_CERT_SHA256` configured
- [ ] `python manage.py maintenance` scheduled every 5–15 minutes
- [ ] Backups + restore drill; logs/monitoring without codes or raw identifiers
- [ ] Rate-limit thresholds reviewed for NATed schools/offices (IP only must not block legitimate bulk activation)
- [ ] Test scope isolation/IDOR, view-only writes, MFA, step-up, exports, release denial, slot concurrency
- [ ] Session/cookie settings, CSP, security headers verified in production

## 4. Incident response

1. Revoke affected dashboard sessions and disable accounts.
2. Rotate the dashboard `SECRET_KEY` if session/invite/reset tokens may be compromised (invalidates tokens/sessions).
3. Rotate Ed25519 keys: add new `kid` + public key to app, switch active kid, keep old key for verification during transition.
4. Regenerate leaked activation codes (bindings unaffected).
5. If device credentials/keys are suspected, release/block activations and require reactivation; copied data without private keys cannot sync.
6. Preserve audit logs and review login/MFA/permission/export events.
7. For a signing-key compromise, treat all issued entitlements as potentially forgeable until the app trusts a new key only; ship an app update and plan forced migration carefully.
