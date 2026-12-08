# PDF Licensing Platform — Backend & Dashboard

An independent licensing and device-management platform for a paid Android PDF application used on interactive displays. Implements **Revision 4** of the backend specification: one offline policy, three Android business operations, signed entitlements, bilingual data, granular permissions, partner isolation, audit, notifications, sideloaded APK releases, and a server-rendered dashboard with Arabic/English RTL.

- **Backend:** Python 3.12+ / Django 5.2 / Django REST Framework
- **Database:** PostgreSQL in production (SQLite fallback for local development)
- **Dashboard:** Django templates, responsive, Arabic + English, full RTL
- **Signing:** Ed25519 entitlements (private key server-only)
- **Android contract:** [`ANDROID_INTEGRATION.md`](ANDROID_INTEGRATION.md)
- **Security model & checklist:** [`SECURITY.md`](SECURITY.md)
- **Distribution:** sideloaded APKs with SHA-256 + signing-certificate verification

---

## 1. What is implemented

### Android API v1 (exactly three business operations)

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/auth/challenge` | Single-use nonce, short-lived, bound to installation + public key. |
| `POST /api/v1/activation` | `activate` or `request_reactivation`; issues a signed entitlement. |
| `POST /api/v1/sync` | Unified license/entitlement/time/notifications/update/instructions response. |

Plus `GET /api/v1/updates/{release_id}/download?token=…` for APK file transfer and `GET /api/v1/health`.

- One offline policy: `sync_interval_seconds` (hint) + `offline_grace_seconds` (hard limit).
- `offline_enforcement_deadline = server_time + offline_grace` on every successful sync; failed sync never renews.
- License expiry is absolute UTC, end of day in the license’s timezone (default `Africa/Cairo`), calendar arithmetic with month clamping.
- Installation key proof (ECDSA P-256 / RSA-2048), Ed25519 entitlement, SHA-256 device-key fingerprint.
- Idempotency keys, single-use challenge nonces, rate limits by IP/installation/keyed code fingerprint.
- Identity signals stored raw for support only; **no automatic matching/recovery** in Revision 4.
- Manual reactivation queue: request does not free a slot; approval releases only the selected old activation.
- Server-side inbox notifications with received/read acknowledgements.
- One stable APK release channel, mandatory-after gate, short-lived download tokens.

### Dashboard

- Overview with scoped statistics, expiring licenses, overdue syncs, recent activity.
- Partners → Customers → Licenses → Activations hierarchy with roll-ups.
- License generator: type/duration, customer, max devices, start policy, timezone, sync interval, offline grace, warning offsets, notes; live preview.
- License lifecycle: edit, extend, policy, suspend/resume, revoke, regenerate code, replace license.
- Code permissions split (`view`, `copy`, `export`) and audited copy/export.
- Devices/activations: metadata, raw signals (permission), entitlements, last two syncs, clock anomaly, block, release.
- Reactivation requests: approve with old activation selection, reject, history.
- Notifications: compose bilingual, audience targeting including partner/all customers, scheduling, expiry, recipients/delivery/read states.
- App Releases: upload, checksum, signing certificate, draft/publish/withdraw, mandatory date.
- Accounts & granular permissions, partner scopes, invitations, MFA, sessions, login history.
- Audit logs and CSV exports (permission-checked, step-up protected).
- System settings: defaults, rate limits, APK expected certificate, signing public key.
- Full Arabic/English UI with `dir="rtl"`, bilingual model fields, localized choice labels.
- Bilingual stored data: `*_en` / `*_ar` on partners, customers, licenses, notifications, releases.

### Security implemented

- Argon2id password hashing, minimum 12 chars, common/breached password rejection.
- Server-side sessions, 30-minute idle, 12-hour absolute (8-hour Super Admin), session registry and forced logout.
- Session revocation on password/MFA/permission/role/account changes.
- CSRF on dashboard forms; secure/HttpOnly/SameSite cookies in production.
- CSP, HSTS (production), `X-Frame-Options: DENY`, nosniff, referrer policy.
- Step-up re-authentication for account/permission changes, release/block, replace, exports, settings.
- Login/MFA rate limiting and lockout; generic login errors.
- Server-enforced granular permissions and partner-scoped querysets/object checks (IDOR tests included).
- Last active Super Admin protection; accounts disabled not deleted.
- Activation codes plain (per spec) but restricted by role, never logged, audited on copy/export.
- APK upload checksum + signing-cert extraction (APK v1 PKCS#7 or `apksigner`), expected-identity enforcement.
- Device API ignores dashboard sessions; dashboard ignores device proofs.
- All sensitive actions audited with actor/IP/user agent/before/after.

---

## 2. Quick start (development)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

copy .env.example .env    # Windows
# cp .env.example .env    # Linux/macOS

python manage.py migrate
python manage.py createcachetable
python manage.py seed_platform
python manage.py create_admin --username admin --email admin@example.com
python manage.py runserver
```

Open `http://localhost:8000/accounts/login/`.

- Press Enter at the password prompt, or pass `--password` (12+ characters). Add `--require-mfa` to force MFA enrollment.
- `seed_platform` inserts all granular permissions, role templates, and default system settings. It is idempotent.
- Local development uses SQLite if `DATABASE_URL` is empty. Production should set PostgreSQL.
- The Ed25519 key is generated at `secrets/entitlement_ed25519.pem` in development if no environment key exists. **Never commit it.** In production provide keys via `ENTITLEMENT_SIGNING_KEYS_JSON`.

### Print Android public keys

```bash
python manage.py print_public_keys
# k1: <raw Ed25519 public key, base64>
```

Embed these in the Android app (`kid` → public key). At least two keys should be embedded for rotation.

### Scheduled maintenance (cron / systemd timer)

```bash
python manage.py maintenance
```

Expires licenses, publishes scheduled notifications, expires old notifications, deletes stale challenges/idempotency rows/unmatched activation attempts, revokes stale sessions. Run every 5–15 minutes. No Redis or Celery is required (Revision 4).

---

## 3. Environment configuration

Copy `.env.example`. Important values:

| Variable | Purpose |
|---|---|
| `DJANGO_SECRET_KEY` | Required in production; signs sessions, MFA encryption, download tokens, rate-limit fingerprints. |
| `DJANGO_DEBUG` | `False` in production. |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hostnames. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Full `https://` dashboard origin(s). |
| `DATABASE_URL` | `postgres://user:pass@host:5432/dbname` (or SQLite for local). |
| `DASHBOARD_HOST` | Dashboard host used in emails. |
| `ENTITLEMENT_SIGNING_KEYS_JSON` | JSON map `{"k1":"-----BEGIN PRIVATE KEY-----\n..."}`. Never in Git. |
| `ENTITLEMENT_SIGNING_KID` | Active key id (default `k1`). |
| `REQUIRE_ENV_SIGNING_KEY` | `True` in production to forbid key-file fallback. |
| `EXPECTED_APK_SIGNING_CERT_SHA256` | Expected APK signing certificate fingerprint (lowercase hex). |
| `DEFAULT_EXPIRY_TIMEZONE` | Default `Africa/Cairo`. |
| `DJANGO_HSTS_SECONDS` | HSTS max-age (default 1 year when `DEBUG=False`). |
| `EMAIL_*` | SMTP for invitations/password resets; console backend locally. |

Generate a signing key pair example (one-time, store securely):

```bash
python - <<'PY'
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives import serialization
key = ed25519.Ed25519PrivateKey.generate()
print(key.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode())
PY
```

Put it into a secret manager or `ENTITLEMENT_SIGNING_KEYS_JSON`, back it up, and document the loss-recovery procedure. Use separate staging and production keys.

---

## 4. Database and PostgreSQL

Production `DATABASE_URL` example:

```env
DATABASE_URL=postgres://pdflic:strong-password@127.0.0.1:5432/pdflicensing
DB_CONN_MAX_AGE=60
```

```bash
python manage.py migrate
python manage.py createcachetable
python manage.py seed_platform
python manage.py collectstatic --noinput
```

- All business timestamps are UTC (`USE_TZ=True`).
- License expiry is stored as an absolute UTC instant; display converts to the user or license timezone.
- Keep APKs on private storage (`MEDIA_ROOT/apks/`), never in the database or public web root.
- Back up PostgreSQL and media (APKs) separately. Encrypt backups because codes/identifiers are stored raw by specification.
- Test a restore before launch.

---

## 5. Production deployment (Nginx + Gunicorn)

Reference files in [`deploy/`](deploy/):

- `deploy/gunicorn.conf.py` — workers, timeouts, logging.
- `deploy/nginx.conf` — dashboard host and device API host, TLS, security headers, upload limits.
- `deploy/pdf-licensing.service` — systemd unit.
- `deploy/backup.sh` — PostgreSQL dump + media archive example.

```bash
# system packages
sudo apt install python3-venv postgresql nginx
# app
python -m venv /srv/pdf-licensing/.venv
/srv/pdf-licensing/.venv/bin/pip install -r requirements.txt
# env, migrate, collectstatic, seed, create admin, systemd, nginx...
```

### Host separation

The specification requires the device API and dashboard on different hostnames:

- `licensing.example.com` → dashboard.
- `api.licensing.example.com` → `/api/v1/`.
- Point both at the same Django app (or separate deployments) but keep sessions/CSRF cookies scoped to the dashboard host. The device API never reads session authentication.
- Optional: IP allow-list on the dashboard/Super Admin host. Restrict `/django-admin/` or disable it in production.
- Use TLS 1.2+ with a chain that validates on the oldest Android version. Some old Android builds lack newer roots; test on real displays or ship a network-security-config trust anchor.

### Signing-key rotation

1. Generate a new Ed25519 key with a new `kid`.
2. Add it to `ENTITLEMENT_SIGNING_KEYS_JSON` while keeping the old key.
3. Embed the new public key in the next Android build.
4. After sufficient adoption, switch `ENTITLEMENT_SIGNING_KID`.
5. Keep the old key available to verify/reissue until all devices have updated.
6. Back up keys and document compromise response.

### Health and monitoring

- `GET /api/v1/health` returns `{"status":"ok","time":…,"api_version":"1"}`.
- Monitor activation success/failure, sync success rate, identity conflicts (n/a in v4 automatic matching), clock anomalies, APK download failures, 429/5xx rates, queue of pending reactivation requests.
- Never send activation codes or raw identity values to external logs/APM.

---

## 6. Tests

```bash
python manage.py test tests -v 1
```

Coverage includes:

- Activation, entitlement signature verification, sync serial renewal and deadline renewal.
- Failed sync does not renew the deadline; suspended/released/blocked denials.
- Device limit, reactivation request not freeing a slot, approval then activation.
- Idempotent retries and single-use challenges.
- Installation key mismatch / copied data cannot replace an installation.
- Notifications delivery, acknowledgement, later-activated devices.
- Update metadata and signed APK download.
- Expiry calendar rules (Cairo DST, month clamp, leap year), lifetime.
- Partner scope isolation, view-only permission enforcement, code visibility permission, last Super Admin protection, step-up requirement, Arabic RTL switch.
- Sync history bounded to two rows.

> On Windows PowerShell, Django test warnings are printed to stderr and can make the shell report exit code 1 even when tests pass. Check for `OK` in the output.

---

## 7. Project layout

```
config/                 Django project settings/URLs
accounts/               Users, granular permissions, sessions, MFA, invitations
partners/               Partner hierarchy
customers/              Customer records + CSV import/export
licenses/               License, Activation, InstallationKey, ReactivationRequest, entitlements
notifications/          Server inbox, recipients, acks
releases/               APK releases + signature/checksum verification
audit/                  Append-only audit log
platform_settings/      SystemSetting + defaults
api/                    Android API, crypto, rate limits, sync orchestration, maintenance
dashboard/              Server-rendered dashboard views/forms/templates/tags
templates/              Bilingual templates (RTL-aware)
static/                 Design system CSS + small JS
locale/ar/              Arabic translations
deploy/                 Nginx, Gunicorn, systemd, backup examples
tests/                  API, calendar, permission, and service tests
ANDROID_INTEGRATION.md  Complete Android contract
```

---

## 8. Revision 4 compliance notes

- No Policy A/B split, no interval+grace deadline, no optional no-sync mode.
- No automatic identity matching, factory-reset recovery, or identity-conflict rejection.
- No hashed/HMAC/encrypted activation-code storage; codes are retrievable plain text with unique indexes, role permissions, audit, and no logging.
- No separate Android status/notification/update-check endpoints.
- No React/Redis/Celery; server-rendered dashboard and DB-backed cache.
- Identity signals are informational; max_devices counts Active activations; reactivation is manual.
- Warning offsets are editable and delivered in the entitlement/sync response.
- Offline grace default 30 days; sync interval default 24 hours; start at first activation; max devices default 1; timezone `Africa/Cairo`.

Residual risks are explicit: rooted devices, modified firmware, compromised OS, and displays that are never online cannot be made tamper-proof. The platform applies practical defense in depth and does not claim perfect enforcement.

**Phase 0 (hardware verification)** remains an operational prerequisite before production rollout: measure every identity provider, Keystore behavior, TLS chain validation, clock/RTC behavior, and sideload update behavior on the actual display models. The backend stores identity signals generically and never depends on a particular one.
