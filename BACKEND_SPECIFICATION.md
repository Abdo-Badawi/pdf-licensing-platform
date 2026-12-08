# PDF Licensing Platform — Backend & Dashboard Specification

**Revision 4 | Standalone implementation specification**

Complete for the backend/dashboard agent. It includes the shared contract, backend requirements, integration requirements, decision log, and authoritative Revision 4 amendments. It does not require the Android document or chat history.

# PDF Application Licensing Platform

## Implementation Specification, Revision 3

**Status:** Implementation baseline. Section numbers are identical across the full specification and the two split deliverables, so cross-references always resolve.

------------------------------------------------------------------------

# PART 0 --- COMMON FOUNDATION (shared by every deliverable)

## 1. Project Overview

Build an independent licensing and device-management platform for a paid Android PDF application deployed mainly on interactive displays.

Two deliverables:

1.  **Backend and Admin Dashboard** (Part A): customers, licenses, device bindings, notifications, application releases, administrators, settings, audit.
2.  **Android Licensing Client** integrated into the PDF app (Part B): activation, device identification, signed local entitlement, offline enforcement, reminders, notifications, updates, full-app lock.

The licensing platform is independent of PDF rendering and annotation. The app talks to the backend only through the contract in Section 2.

### 1.1 Core principles

-   The whole PDF application is paid. There is no free mode after expiry or lock.
-   Displays belong to customers, and customers optionally belong to partners (4.1). A license authorizes one or more physical displays. The administrator sets `max_devices` per license.
-   Reinstalling the app on an already-bound display recovers the existing binding and does not consume a slot. A factory reset is also recognized automatically when a hardware identity signal (serial number, Widevine ID) survives it (2.2).
-   The activation code is visible to authorized administrators and stored in plain form (5.2). Device identifiers (`ANDROID_ID`, serial) are stored raw (6.1). Both are protected by access control, not by hashing.
-   Each license has its own subscription duration **and** its own periodic-synchronization policy, both chosen at generation time.
-   A license ends on an **absolute date calculated by the server** (by default the end of that day in `Africa/Cairo`, configurable per license), not by counting running hours. The app compares that date with a trusted time estimate anchored to server time, and a display whose clock is wrong beyond the license's tolerance (default 1 hour) is **locked immediately until the user corrects it** (2.4).
-   Bindings issued under a license with no periodic synchronization (Policy B) can never be released.
-   The backend is the authority for license state. The app verifies server-signed entitlements locally and enforces them offline.
-   The platform cannot be tamper-proof on rooted or modified devices. It applies practical defense in depth.

### 1.2 Terminology

| Term | Meaning |
|---|---|
| **Partner** | An organization that sells, installs, or manages displays. Optional parent of customers. |
| **Customer** | An organization or person that owns displays; has one or more licenses and screens. |
| **Device** | One physical display, with a stable internal `device_id`, identified by its stored identity signals (2.2). |
| **Identity signal** | A raw value read from the display, such as `android_id`, `hardware_serial`, `widevine_id`. |
| **Device binding** | A Device inside a License. Has `binding_id` and status Active or Released. Each Active binding occupies one slot. |
| **Slot** | One unit of `max_devices` capacity. |
| **Installation** | One installed copy of the app, with random `installation_id` and its own key pair. Replaced on reinstall. |
| **Entitlement** | Signed, server-issued statement of what a binding may do and until when. |
| **Enforcement deadline** | The exact UTC instant after which the app locks unless it receives a newer entitlement. `null` under Policy B. |
| **Trusted time** | The app's best estimate of the current time, derived from the last server time (2.4). |
| **Clock tolerance** | Maximum difference allowed between the display clock and the server clock (`clock_tolerance_s`, default 3600 s, per license). |

### 1.3 Phase 0 --- hardware verification (prerequisite for both sides)

Before the API contract is frozen, build a small throwaway test app that implements **every identity provider in the catalog (2.2)**, signed with the **production signing identity**, and run it on the real displays (every model and Android version in use). Record:

-   Which Android versions and models exist, and the target minimum API level.
-   **Every identity signal in the catalog (2.2)**, on every model and version: whether it can be read (with and without permission prompts, and with Device Owner if available), the values returned, placeholder or shared values, stability across uninstall/reinstall, app update, reboot, and OTA, behavior after a factory reset, and **uniqueness across 3 to 5 units of the same model** (units flashed from one image may collide). Pay special attention to `android_id`, `hardware_serial`, `widevine_id`, `ethernet_mac`, system-property serials, and any manufacturer SDK or API.
-   Whether the manufacturer provides a serial list, a label or QR on each display, or a vendor SDK.
-   Whether Device Owner provisioning is possible and used.
-   Android Keystore: available algorithms and key behavior per version; viability of the software-key fallback.
-   Ed25519 verification through the chosen library on the oldest target version.
-   TLS validation of the production certificate chain on the oldest target version.
-   Clock and power behavior: RTC persistence after power loss, NTP availability, behavior on time changes, reboots, and power cuts; whether `ACTION_SHUTDOWN` and `BOOT_COMPLETED` are delivered on these displays.
-   Sideload update flow: install permission prompt, and whether no-prompt updates work (21.3).

**Output:** a hardware report. It fixes the minimum API level, the mode (`off`, `observe`, `match`) of every identity signal (6.4), the matching preset, the key strategy, per-model exceptions, and the supported update modes. The pilot can continue the analysis on production data through the identity analysis report (6.4), because every signal in `observe` mode is stored.

### 1.4 Document map

-   **Full specification:** every section.
-   **Backend and Dashboard specification:** Parts 0, A, and C-subset. Android behavior needed by the backend is stated in Section 2.
-   **Android specification:** Parts 0, B, and C-subset. Everything the app needs from the backend is stated in Section 2.

Section 2 is the single source of truth for the contract. If anything elsewhere disagrees with Section 2, Section 2 wins.

A reference to a section that is not included in your file points to the other deliverable and is informational only: everything you must implement is already stated in Section 2 and in your own part.

------------------------------------------------------------------------

## 2. Shared Technical Contract

### 2.1 Cryptography reference

| Primitive | Where it is used | Why |
|---|---|---|
| **Ed25519** | The backend signs every entitlement; the app verifies it with an embedded **public** key. | Entitlements are stored on the display where a customer could edit them. A signature makes any change detectable, and nobody can forge one without the private key held only on the server. It does not hide the data. |
| **ECDSA P-256** | The installation key pair, kept in Android Keystore (API 23+). The app signs each request with it. | Proves that a request comes from the same installation that activated. Also binds an entitlement to one installation through its public-key fingerprint. |
| **RSA-2048** | Installation key on API 18 to 22, where Keystore has no ECDSA. | Compatibility fallback. |
| **SHA-256** | Fingerprint of the installation public key (`device_key_fp`); checksum of downloaded APKs. | Integrity and identification. |
| **TLS 1.2+** | Every API call and download. | Transport security. |

Ed25519 is not available in the platform `Signature` API on older Android versions, so the app bundles a vetted library (for example Tink, BouncyCastle, or a libsodium binding).

### 2.2 Device identity signals and matching

The platform must recognize the **same physical display** across app uninstall/reinstall and, where possible, across factory reset, and must never treat two different displays as one. Because no single identifier works on every display, the catalog below documents **all the options**, and they can be used individually or together. **The catalog is a reference list, not a build list**: see "What gets implemented" below. The administrator chooses later which options are used.

**What gets implemented.** Only part of the catalog is built.

1.  **Backend (generic, built once):** signals are stored as `(type, value)` pairs, so one implementation of modes, the matching algorithm, presets, the allow-list, and the analysis report works for every signal type, including types added later. It does not need new code per signal.
2.  **Phase 0 test app (throwaway, not shipped):** implements **every** provider in the catalog, only to measure them on the real displays (1.3).
3.  **Production Android app:** implements the provider interface (`DeviceIdentityProvider`) and **only `android_id` plus the signals marked "Yes" in the table below**. Adding a provider later is a small change shipped in an app update; the backend already accepts it.

**Selected signals** (decision pending; fill in after Phase 0, then implementation of those providers starts):

| Signal | Implement in the production app? | Initial mode | Notes |
|---|---|---|---|
| `android_id` | Yes | `match` | Always implemented |
| `hardware_serial` | To be decided | `observe` | |
| `system_property_serial` | To be decided | `observe` | |
| `widevine_id` | To be decided | `observe` | |
| `ethernet_mac` / `wifi_mac` | To be decided | `observe` | |
| `oem_sdk_id` | To be decided | `observe` | Needs vendor SDK |
| Device Owner values (`device_owner_serial`, `enrollment_specific_id`) | To be decided | `observe` | Needs provisioning |
| `manual_serial` (with allow-list) | To be decided | `observe` | |
| `marker_file` / `settings_marker` | To be decided | `observe` | |
| `play_services_*` | To be decided | `observe` | Only if displays have Google Play Services |
| `key_attestation` | To be decided | `observe` | Supporting evidence only |

A signal type may be set to `observe` or `match` on the server before any app version implements it; it simply has no data until then.

**Signal modes** (per signal type, a server setting):

| Mode | Meaning |
|---|---|
| `off` | Not collected |
| `observe` | Collected and stored, never used to decide anything. Used to evaluate a signal on real data before relying on it. |
| `match` | Collected, stored, and used for matching |

Default: `android_id` is `match`; every other signal is `observe`. Nothing else changes in the app when a mode changes: the server tells the app what to collect through the identity configuration (2.7).

**Signal classes:**

-   `hardware`: tied to the hardware; expected to survive factory reset.
-   `resettable`: expected to change on factory reset (`android_id`).
-   `marker`: a random value planted by the app; survives uninstall, not factory reset.
-   `managed`: available only on Device Owner / MDM-managed displays.
-   `declared`: typed or scanned by a person; not verifiable by itself.
-   `informational`: descriptive only, never used to match.

**Catalog of signals.** All values are sent and stored raw.

| Signal | Class | How it is read | Survives reinstall | Survives factory reset | Availability and caveats |
|---|---|---|---|---|---|
| `android_id` | resettable | `Settings.Secure.ANDROID_ID` | Yes (same signing key and user) | No | All versions. On Android 8+ depends on the signing key. May duplicate on cloned images. |
| `hardware_serial` | hardware | `Build.getSerial()` / `Build.SERIAL` | Yes | Yes | Android 7 and below: readable. 8 to 9: needs `READ_PHONE_STATE`. 10+: only Device Owner or privileged apps. Placeholder values are common. |
| `system_property_serial` | hardware | System properties such as `ro.serialno`, `ro.boot.serialno` | Yes | Yes | Access is restricted on newer versions and on some firmware; test per model. |
| `widevine_id` | hardware | MediaDrm, `PROPERTY_DEVICE_UNIQUE_ID` | Yes | Usually, on hardware-backed (L1) devices | Not on every device; L3 devices may change or share it. |
| `ethernet_mac` | hardware | `/sys/class/net/eth0/address` or `NetworkInterface` | Yes | Yes | Hidden from normal apps on Android 10 and 11+; often readable on older versions and custom firmware. Cloned MACs exist. |
| `wifi_mac` | hardware | `WifiInfo` or `NetworkInterface` | Yes | Yes | Normal apps get a randomized or fixed fake value on Android 10+. Managed displays can read the real one (`DevicePolicyManager.getWifiMacAddress`). |
| `bluetooth_mac` | hardware | `BluetoothAdapter` | n/a | n/a | Hidden from normal apps; listed only for completeness. |
| `imei` / `meid` | hardware | `TelephonyManager` | Yes | Yes | Only displays with a modem; restricted to privileged or Device Owner apps on Android 10+. |
| `oem_sdk_id` | hardware | Manufacturer SDK or API (serial, MAC, UUID, board ID) | Per vendor | Per vendor | Needs the vendor SDK; often the most reliable option on interactive displays. |
| `enrollment_specific_id` | managed | `DevicePolicyManager.getEnrollmentSpecificId()` (Android 12+) | Yes | Per enrollment | Device Owner / managed only; verify behavior in Phase 0. |
| `device_owner_serial` | managed | `Build.getSerial()` under Device Owner with `READ_PHONE_STATE` | Yes | Yes | Requires provisioning at factory reset. |
| `manual_serial` | declared | The installer types the serial or scans the QR printed on the display, at activation. Optional **allow-list** of serials imported from the manufacturer. | Yes | Yes (same label) | Depends on a person; typos; not verifiable alone. Strong when combined with an allow-list. |
| `marker_file` | marker | Random token stored in shared storage by the app | Yes, if not deleted | No | Scoped-storage limits on Android 11+; a user or file manager can delete it. |
| `settings_marker` | marker | Random token in `Settings.System` (needs the `WRITE_SETTINGS` grant) | Yes | No | Needs a special permission; can be removed. |
| `play_services_*` | marker / hardware | Block Store token, Play Integrity Device Recall, App Set ID | Varies | Block Store and Recall may survive | Only on displays with Google Play Services, which are not assumed. |
| `key_attestation` | informational | Android Keystore key attestation chain, verified on the server | n/a | n/a | Not an ID. Proves hardware-backed keys, verified-boot state, security level, and patch level; helps detect emulators and modified firmware. |
| Descriptive data | informational | Model, manufacturer, brand, board, build fingerprint, Android version, RAM, storage, screen size, `key_protection` | n/a | n/a | For support only. |

Signals **not to use**: advertising ID (user-resettable, needs Google Play Services), public IP address, and anything that changes on reinstall.

**Validity rules.**

-   A value is ignored if it matches the placeholder blocklist (empty, `unknown`, `0`, `0123456789ABCDEF`, `02:00:00:00:00:00`, all identical characters, length below 6, and others added from Phase 0).
-   A `(type, value)` seen on more than one Device is marked `colliding` and excluded from matching (alert to administrators).
-   Signals in `observe` mode never take part in matching, but still feed collision detection and the analysis report.

**Matching settings:**

-   `identity.min_matching_signals` (default 1): how many `match`-mode signals must agree.
-   `identity.require_all_present` (default false): when true, every `match` signal present on both sides must agree, and any difference (even in a resettable signal) disqualifies. This makes factory-reset recovery impossible by design.

**Matching algorithm (normative; run on every activation).**

1.  Collect the valid signals of the request that are in `match` mode.
2.  Find **candidate** Devices: those storing at least one equal `(type, value)`.
3.  For each candidate compute:
    -   `matched`: signals equal on both sides;
    -   `contradicted`: `hardware` or `managed` signals present on both sides with different values;
    -   `changed`: `resettable`, `marker`, or `declared` signals present on both sides with different values (expected after reinstall or reset). With `require_all_present`, `changed` counts as `contradicted`.
4.  A candidate is **eligible** if the `matched` count is at least `identity.min_matching_signals` and `contradicted` is empty.
5.  Exactly one eligible candidate **D**: it is the display. Record an `IdentityEvent` for every changed signal (for example `ANDROID_ID_CHANGED`), store the new values, and note `HARDWARE_SIGNAL_MISSING` if D has a hardware signal the request lacks. If a new value for D already exists on another Device, mark that `(type, value)` `colliding` and alert.
6.  More than one eligible candidate, or candidates that match but are disqualified by a contradiction (probable cloned image): return `IDENTITY_CONFLICT`.
7.  Candidates that match fewer signals than `identity.min_matching_signals` and have no contradiction: create a new Device and raise a `PARTIAL_MATCH` alert.
8.  No candidate: create a new Device.
9.  In every case store all received signal values (all modes except `off`) with first and last seen times.

`IDENTITY_CONFLICT` is never resolved automatically: the activation is refused with a support message, and a dashboard alert opens (6.4).

**Presets** (the dashboard applies a preset and the administrator can then fine-tune it):

| Preset | Signals in `match` | `min_matching_signals` | Effect |
|---|---|---|---|
| A. Android ID only | `android_id` | 1 | Reinstall recovered; factory reset needs the administrator |
| B. Any signal (default once Phase 0 enables hardware signals) | `android_id` plus reliable hardware signals | 1 | Reinstall and factory reset recovered automatically when any hardware signal survives |
| C. Two of N | All reliable signals | 2 | Harder to take over a binding by spoofing one value; a reset display is recovered only if two signals survive |
| D. Strict | All reliable signals | all | Any difference creates a new Device; no reset recovery |
| E. Allow-list | `manual_serial` plus any others | 1 | Only pre-registered serials may activate; best against code sharing |

**Consequences.**

-   With a working hardware (or declared) signal in `match` mode, a factory-reset display is recognized automatically and recovers its binding with the same code, with no administrator action and no slot consumed. This also works for Policy B bindings, because it is recovery, not release.
-   With only `android_id`, a factory-reset display looks new. Policy A: the administrator releases the old binding, then the customer activates with the same code. Policy B: release is forbidden, so the administrator issues a replacement license (5.7).

### 2.3 License and synchronization policy semantics

-   **Subscription** (`expires_at`, absolute UTC, or lifetime) and **periodic synchronization** are independent and both set per license when it is generated.
-   **Policy A (periodic sync required):** the server gives each binding an `enforcement_deadline = (last successful sync time) + interval + grace`, signed into every entitlement. The deadline is a **limit**: connecting earlier is allowed and expected, and every successful sync renews the deadline.
-   **Policy B (no periodic sync required):** `enforcement_deadline = null`. The app still syncs whenever online. Expiry is enforced locally. **Release is forbidden** for these bindings (6.3).
-   **Reminders** are offsets before a deadline: sync reminders before the enforcement deadline (default 3, 2, 1 days), expiry reminders before `expires_at` (default 7, 3, 2, 1 days).
-   **Lock reasons:** `LICENSE_EXPIRED`, `LICENSE_SUSPENDED`, `LICENSE_REVOKED`, `DEVICE_BINDING_INVALID`, `SYNC_DEADLINE_EXCEEDED`, `ENTITLEMENT_INVALID`, `MANDATORY_UPDATE_REQUIRED`, `CLOCK_INCORRECT`, and `CLOCK_ANOMALY`.
-   Lock happens **at the exact instant**, even while a document is open (autosave first, nothing is deleted).

### 2.4 Time model and clock verification

**Principles.**

-   A license is an **absolute date**, not a running-time counter. `expires_at` is calculated once by the server (5.3). How many hours a day the display is on is irrelevant.
-   The **server is the only time authority**. Comparisons use UTC instants, so the time-zone setting of a display does not matter by itself. The time zone matters only for display and for defining "end of day": each license has an `expiry_timezone` (default `Africa/Cairo`), always resolved through the time-zone database, never a fixed offset (Egypt applies daylight saving).
-   The display clock is **untrusted input**. It is used to detect a wrong clock and to force correction, never as the source of truth.

**Clock verification on the server.** On activation and on every sync the app sends `device_time_utc`. The server computes `skew = device_time_utc - server_time` at the moment of receipt and compares `|skew|` with the license's `clock_tolerance_s` (default 3600 seconds). The tolerance can be set per license when it is generated or changed later, and has a global default, because displays in other countries may have less reliable clocks. The result is returned as `clock_check = {status: ok | incorrect, skew_s, tolerance_s}`.

-   **Activation:** `incorrect` refuses the activation with `CLOCK_INCORRECT`. No binding is created. The app tells the user to correct date and time and try again.
-   **Sync:** the server still issues the entitlement (the trusted-time anchor comes from server time and stays valid), but with `incorrect` the app **locks immediately** with `CLOCK_INCORRECT` (after `clock_fix_grace_s`, default 0). It unlocks only when a later sync returns `status = ok`. The lock screen has a button that opens Date and Time settings and a "Check again" button that performs a sync.
-   A wrong time zone alone does not change the UTC instant and is not an error. If the user "fixed" the displayed hour by moving the clock instead of the time zone, the instant is wrong and is detected.

**Trusted time on the display between syncs.**

1.  **Anchor.** At each successful sync, and at activation, the app stores `anchor = (server_time, elapsedRealtime, boot identifier)`.
2.  **Within one boot session:** `trusted_now = anchor.server_time + (elapsedRealtime - anchor.elapsedRealtime)`. The wall clock is ignored, so changing the date in settings has no effect.
3.  **Checkpoint.** The app persists `checkpoint = (trusted_time, wall_clock, boot identifier)`: after every sync, every 5 minutes while running, on pause and stop, and on `ACTION_SHUTDOWN` (best effort; a power cut loses at most the last few minutes, which step 4 recovers through the wall-clock difference).
4.  **After a power-off, power cut, or reboot** (displays are not on 24 hours a day):
    -   Attempt a **sync immediately** when the network comes up (2.8). A successful sync replaces everything with exact server time.
    -   Until then, estimate from the checkpoint: if `wall_now >= checkpoint.wall_clock`, then `trusted_now = checkpoint.trusted_time + (wall_now - checkpoint.wall_clock)`, flagged `estimated`. Only the **difference** between two RTC readings is used, so the time the display was switched off is counted, and a constant error in the display clock (within tolerance) cancels out.
    -   If `wall_now < checkpoint.wall_clock` (RTC reset or moved back): `trusted_now = checkpoint.trusted_time` (the off-time cannot be counted), and a `clock_anomaly` is raised.
5.  **Trusted time never moves backward** except through a server sync. Setting the clock back cannot extend a license.
6.  **Sync** replaces the anchor and checkpoint with the authoritative server time, corrects any inaccuracy accumulated while offline, and runs the clock check.

**Offline clock anomalies.** If after a power-off the wall clock is below the checkpoint's wall clock by more than 5 minutes, or during a session the wall clock diverges from the monotonic estimate by more than 5 minutes, the app sets `clock_anomaly`, shows a banner asking the user to connect to the Internet or correct the date, and reports it at the next sync. The app must get a successful sync, or see a corrected wall clock (at or above the checkpoint's wall clock), within `anomaly_grace_s` of trusted runtime (default 48 hours). After that it locks with `CLOCK_ANOMALY`. This bounds what a display with a dead RTC battery can gain while it is offline.

**Residual risk (accepted).** A display that is never online, runs Policy B, and has its clock reset by hand after every power-off loses the time it spent powered off. A successful sync always restores exact accounting, and Policy A deadlines force a sync regularly. Rooted devices and firmware tampering are not defended against.

**Clock policy fields** (per license, signed into the entitlement as `clock_policy`): `clock_tolerance_s` (default 3600), `clock_fix_grace_s` (default 0 = lock immediately), `anomaly_grace_s` (default 172800). Each also has a global default in settings.

### 2.5 Entitlement format

A canonical, versioned payload, signed with Ed25519:

| Field | Meaning |
|---|---|
| `v`, `kid` | Schema version; ID of the signing key |
| `license_id`, `binding_id` | Identity of the license and binding |
| `device_key_fp` | SHA-256 of the current installation public key |
| `status`, `license_type` | State and type |
| `issued_at` | Server UTC |
| `expires_at` | UTC (end of the license day in its `expiry_timezone`) or `null` for lifetime |
| `sync_policy` | `periodic_required`, `interval_s`, `grace_s` |
| `enforcement_deadline` | UTC or `null` |
| `clock_policy` | `clock_tolerance_s`, `clock_fix_grace_s`, `anomaly_grace_s` |
| `serial` | Monotonic per binding |
| `policy_version` | Version of the policy snapshot |

Client verification (every load): valid signature for `kid`; `device_key_fp` equals the fingerprint of the app's own installation key; `serial` not lower than the highest accepted; `issued_at` not in the future beyond the tolerance. The app embeds at least two public keys to allow rotation.

### 2.6 Device authentication

Display clocks can be wrong, so requests do not depend on client timestamps.

1.  `POST /api/v1/auth/challenge` returns a single-use random nonce valid for about 2 minutes.
2.  The app signs a canonical string (nonce, HTTP method, path, SHA-256 of the body) with its installation private key.
3.  The server verifies it against the installation public key and consumes the nonce.

Activation uses a **proof-of-possession** signature, because the key is not yet registered.

### 2.7 API contract

Base path `/api/v1/`. JSON over HTTPS. Random UUIDs for all external IDs. Clients send an `X-Api-Version` header; the server answers `INCOMPATIBLE_API_VERSION` when it can no longer serve that version.

**`POST /api/v1/activation`**

Request: activation code; `identity_signals` (a map of every signal the identity configuration asked for, from the catalog in 2.2); descriptive device metadata; `installation_id`; installation public key, algorithm, and `key_protection`; proof-of-possession signature; app version; `device_time_utc`.

Decision procedure (normative, evaluated in this order so error codes do not help code guessers):

| # | Condition | Result |
|---|---|---|
| 1 | Code not found (or invalidated) | `INVALID_CODE` (generic message) |
| 2 | License Revoked / Expired / Suspended | `LICENSE_REVOKED`, `LICENSE_EXPIRED`, `LICENSE_SUSPENDED` (also for recovery) |
| 2a | Device clock differs from server time by more than the license's `clock_tolerance_s` (2.4) | `CLOCK_INCORRECT` |
| 3 | Identity matching (2.2) finds a conflict | `IDENTITY_CONFLICT` |
| 4 | Matched Device is blocked | `DEVICE_BLOCKED` |
| 5a | Device has an Active binding **under this license** | **Recovery**: keep `device_id` and `binding_id`, replace the installation and key, issue a fresh entitlement, write a `RecoveryEvent` and audit record. Allowed even when the license is over its limit. |
| 5b | Device has an Active binding **under another license** | `DEVICE_BOUND_TO_OTHER_LICENSE` (app text: "Device already registered"). The administrator must release it first (impossible for Policy B). |
| 6 | Device (new or released earlier) has no Active binding | **New activation**: in a transaction with a row lock on the license, if Active bindings at least `max_devices` then `DEVICE_LIMIT_REACHED`, otherwise create the binding. A previous Released binding is kept as history. |

Recovery limits: if one binding has more than a configurable number of recoveries in a rolling window (default 3 in 30 days), return `RECOVERY_REVIEW_REQUIRED` until an administrator approves, and raise an alert. An alert is also raised when the replaced installation had synced within the previous 24 hours.

Response on success: signed entitlement, `server_time`, `clock_check`, effective sync policy, `sync_hints` (2.8), and initial notifications/update data.

**`GET /api/v1/identity-config`** (unauthenticated, cacheable for 24 hours): returns for each signal type its `mode` (`off`, `observe`, `match`), whether the app may show a permission prompt to read it, and whether the activation screen must ask for a `manual_serial`. The app collects exactly what this lists.

**`POST /api/v1/sync`** (authenticated, 2.6)

Request: binding ID, app version, highest applied entitlement `serial`, `device_time_utc` (always, so the server can run the clock check in 2.4), `clock_anomaly` flag, notification acknowledgements, changed identity signals (only when a value changed), the sync `trigger` (`launch`, `foreground`, `connectivity`, `periodic`, `after_boot`, `reminder_retry`, `manual`), the last few local sync failures (time and reason), client metadata.

Server: verify installation, Active binding, not blocked, license state; compute effective state; issue a new signed entitlement with a new `serial` and renewed `enforcement_deadline`; return `server_time`, `clock_check`, `sync_hints`, pending notifications, update info, and instructions. It records `last_sync_issued_at`, and later `last_applied_serial` when the client reports it. The **last two** sync calls of each device are kept in the `SyncEvent` log (6.2); older ones are deleted so the data does not grow.

**Other device-facing endpoints:** `GET /api/v1/license/status`; `GET /api/v1/notifications`, `POST /api/v1/notifications/{id}/received`, `POST /api/v1/notifications/{id}/read`; `GET /api/v1/updates/check`; `GET /api/v1/updates/{release_id}/download` (authorized or short-lived URL). Notifications and updates may be folded into sync responses.

**Administrative endpoints** (permission- and scope-checked, object-level) cover partners, customers, accounts and permissions, licenses (generate, edit, extend, suspend, resume, revoke, regenerate code, replace), devices (block, release, resolve conflicts), notifications, releases, statistics, administrators, and settings.

**Error codes:** `INVALID_CODE`, `LICENSE_EXPIRED`, `LICENSE_SUSPENDED`, `LICENSE_REVOKED`, `DEVICE_LIMIT_REACHED`, `DEVICE_BLOCKED`, `DEVICE_BOUND_TO_OTHER_LICENSE`, `IDENTITY_CONFLICT`, `CLOCK_INCORRECT`, `RECOVERY_REVIEW_REQUIRED`, `BINDING_RELEASED`, `INVALID_CREDENTIAL`, `POLICY_B_RELEASE_FORBIDDEN`, `UPDATE_REQUIRED`, `RATE_LIMITED`, `INCOMPATIBLE_API_VERSION`.

### 2.8 Synchronization triggers and frequency

The 30-day (or custom) interval is only the **latest** moment by which a sync must succeed. The app connects much more often. Whenever the display is online, one sync call checks the license, re-issues the entitlement, and fetches notifications and update information together.

Defaults, tunable by the server through `sync_hints` in every response (so no app update is needed to change them):

| Trigger | Rule |
|---|---|
| After activation | Immediately |
| App launch or return to foreground | If the last successful sync is older than `foreground_min_age_s` (default 1 hour) |
| **After a power-off or reboot** (first launch or `BOOT_COMPLETED`) | As soon as the network is up, ignoring the minimum age; retry hourly until it succeeds while the time is `estimated` |
| Connectivity regained | If the last successful sync is older than 15 minutes |
| Periodic | Background job every `periodic_interval_s` (default 12 hours) when online, plus an in-app timer every 6 hours while in the foreground (displays often stay on in the foreground and background jobs may be restricted) |
| Inside a reminder window | Retry every hour |
| Manual "Sync now" | Always |
| Failure | Exponential backoff with jitter, capped at 1 hour |

### 2.9 Update contract

A release has: version name and code, SHA-256 checksum, release notes, `policy` (optional or mandatory), `min_supported_version_code`, `mandatory_after` (UTC), `install_mode_hint` (`user_prompt` or `silent_when_possible`), and download information.

-   Before `mandatory_after`, a mandatory release is a strong reminder. At `mandatory_after`, versions below `min_supported_version_code` lock with `MANDATORY_UPDATE_REQUIRED`.
-   The app downloads in the background and does not interrupt an active session; it installs after user confirmation, in a configured quiet window, or silently when the platform allows it (21.3).

### 2.10 Notification contract

Notifications live on the server. A device receives unread and unexpired ones in its sync response, stores them locally, and reports `received` and `read`. Customer-targeted and all-customer notifications also reach devices activated after publication until the notification expires. Nothing is promised while a device is offline.

------------------------------------------------------------------------

# PART A --- BACKEND AND ADMIN DASHBOARD

## 3. Technology Stack and Architecture

| Layer | Technology | Responsibility |
|---|---|---|
| Framework | Python + Django | Domain logic, administration, authentication |
| API | Django REST Framework | Android and dashboard API |
| Database | PostgreSQL | Persistent data |
| Admin UI (first release) | Customized Django Admin or Django-rendered dashboard | Internal administration |
| Optional UI | React/TypeScript | Richer dashboard later |
| Background jobs | Celery + Redis or equivalent | Scheduled notifications, expiry processing, maintenance |
| Web server | Nginx + Gunicorn | HTTPS reverse proxy, application server |
| Storage | Private storage or S3-compatible | APK releases |
| Signing | Ed25519 | Entitlement signatures (2.1) |

Keep business logic in reusable service modules, not in views or admin actions. Suggested apps: `accounts`, `partners`, `customers`, `licenses`, `devices`, `sync`, `notifications`, `releases`, `audit`, `settings`, `api`. API namespace `/api/v1/`.

## 4. Partners and Customer Management

### 4.1 Business model

-   **Partner:** an organization that sells, installs, or manages displays (for example a reseller or distributor). A partner is optional for a customer.
-   **Customer:** an organization or person that owns displays. A customer belongs to at most one partner (or is a direct customer with no partner). It can have several licenses and several displays.
-   **License:** belongs to one customer and authorizes `max_devices` displays.
-   **Device (screen):** a physical display bound to a license. Through the license it belongs to a customer, and through the customer to a partner.

Hierarchy: `Partner -> Customers -> Licenses -> Devices`. A partner's screens are all devices of all its customers. Lists and counts roll up in both directions: partner pages show customers and screens, customer pages show licenses and screens, and a device page shows its license, customer, and partner.

Moving a customer to another partner is an audited action. From that moment the customer's licenses and devices appear under the new partner in every view and report, and the audit log keeps the previous partner.

### 4.2 Partners

Fields: Partner ID, name, short unique code, contact person, phone, email, country, city, address, status (active or archived), notes, created and updated times.

Operations: create, edit, search, filter, archive, import from CSV, export. Archiving never deletes customers; it blocks new customers under that partner and disables that partner's portal logins.

**Partner detail page** tabs: Profile; Customers (with license and screen counts); **Screens** (every device of the partner's customers, grouped by customer, with status, license, last sync); Licenses; Portal users (accounts linked to this partner, see 9.2); Notifications; Activity. Quick actions: add customer, generate license, send a notification to the partner's customers or screens, add a portal user.

### 4.3 Customers

Required: Customer ID (generated), name, phone (normalized international format where possible), status (active or archived), created and updated times.

Optional: partner, email, organization or company name, contact person, country, city, address, internal notes, tags.

Operations:

-   Add one customer through a form; edit.
-   **Import many customers from CSV** with a validation preview. Duplicate detection (same phone, or same name under the same partner) raises a warning and never merges silently.
-   Export; search (name, phone, ID, partner); filter (partner, status, license status, tags, country).
-   Assign or move to a partner (audited); archive.

Prefer archiving over deletion so history stays consistent.

### 4.4 Customer profile page

Tabs: Profile summary; Licenses (name, status, type, expiry, devices used/max, sync policy, actions); **Screens** (all devices under the customer, grouped by license, with name, ID, activation date, last sync, app version, status); Notifications; Activity. Quick actions: send notification, create license, archive.

## 5. License Management and Generator

### 5.1 License data model

-   License ID, license name, customer.
-   `activation_code` (plain, unique, see 5.2).
-   License type: Lifetime, Subscription, Custom duration; duration configuration; start policy.
-   `starts_at`, `expires_at` (UTC, absolute, or null for lifetime).
-   `max_devices`; derived active device count.
-   Status: Pending, Active, Suspended, Revoked, Expired.
-   **Synchronization policy** (5.5): `periodic_required`, `interval_days`, `grace_days`.
-   `sync_reminder_offsets` and `expiry_reminder_offsets` (5.6).
-   `expiry_timezone` (default `Africa/Cairo`).
-   **Clock policy** (5.9): `clock_tolerance_s`, `clock_fix_grace_s`, `anomaly_grace_s`.
-   `replaces_license_id` (nullable).
-   Created by, created and updated timestamps, notes, optional external order ID.

### 5.2 Activation code handling

-   Generate random codes of at least 20 characters from an unambiguous alphabet, shown in groups. Never sequential or derived from other data.
-   The code is stored **in plain form** with a unique index, and is **visible in the dashboard** (license list, license detail, customer profile) to roles holding `view_license_codes` (Super Admin, License Manager, Support Agent by default). Full-code search is supported. This lets support re-send a lost code without extra steps.
-   Because codes are plain, protect the database: encrypted backups, restricted DB access, no codes in logs, TLS everywhere, exports limited to authorized roles. This risk is accepted by the business.
-   Copying or exporting a code writes an audit entry. Viewing does not need extra confirmation.
-   Optional **Regenerate code** action: issues a new code and invalidates the old one, for cases where a code leaked. Bindings are unaffected, because they belong to the license.
-   Activation attempts are rate limited (12.1). Codes are never confirmable by partial matching from the device side.

### 5.3 License types and duration

Lifetime, 1, 2, 3, 6, 12 months, and custom. Start policy: at creation or at first successful activation (default: **first activation**).

Calendar rule (normative):

-   `expires_at` is computed **once**, by the server, when the license starts, and stored as an absolute UTC timestamp. It is never recomputed from device usage.
-   The expiry is always the **end of a calendar day (23:59:59) in the license's `expiry_timezone`** (default `Africa/Cairo`, resolved through the time-zone database because Egypt applies daylight saving). Example: an expiry date of 1/8/2027 means 2027-08-01 23:59:59 Cairo time, stored as the matching UTC instant.
-   N months means the same day-of-month, N calendar months later, clamped to the last day of the target month (31 Jan + 1 month = 28 Feb in a non-leap year), then end of that day. One year is 12 months. Custom duration is whole days or an explicit date.
-   The expiry time zone can be changed per license for displays in other countries. The dashboard displays dates in the administrator's configured time zone and also shows the license's own.

### 5.4 Device limit

The administrator picks `max_devices` at generation. The backend enforces it atomically (row lock on the license).

-   Increasing it makes capacity available immediately.
-   Recovery of an existing Active binding is always allowed, even over the limit, because it uses no slot.
-   Reducing below the Active count (Policy A only): mark the license over-limit, block new activations, never auto-remove devices, and let the administrator release chosen bindings.
-   **Policy B licenses cannot be reduced below the Active count**, because those bindings cannot be released.

### 5.5 Synchronization policy (chosen per license at generation)

**Policy A: periodic synchronization required.** Interval (7, 15, 30 days or custom) and grace (0, 3, 7 days or custom). The server computes `enforcement_deadline = last successful sync + interval + grace` for each binding and signs it into every entitlement. Default: interval 30, grace 0. The 3-day reminder countdown (days 27, 28, 29) is inside the 30 days; use grace for extra days.

**Policy B: no periodic synchronization.** `enforcement_deadline = null`. The device still syncs whenever online. Consequences the dashboard must state clearly when this option is chosen:

-   Suspension and revocation reach the device only when it next connects.
-   **Bindings under Policy B can never be released**, because an offline device cannot be locked remotely and a release would let one code run on two displays.
-   A lost or damaged display needs a **replacement license** with a new code (5.7). A factory-reset display is recovered automatically only if a hardware signal identifies it (2.2).
-   `max_devices` cannot be reduced below the Active count.
-   Blocking is allowed but takes effect only at the device's next sync and on future activation attempts.

**Changing the policy later:** the change reaches a device at its next sync. A binding counts as Policy B for the no-release rule while its last issued entitlement has `periodic_required = false`; after a switch to A, releasing becomes possible only once the device has synced and received an A entitlement.

### 5.6 Reminder policies

Two independent configurations, global defaults with per-license override:

-   **Sync reminders:** offsets before the enforcement deadline, default 3, 2, 1 days.
-   **Expiry reminders:** offsets before `expires_at`, default 7, 3, 2, 1 days.

The server delivers the offsets inside the signed entitlement/sync response; the app generates the reminders locally (17).

### 5.7 License lifecycle actions

Generate; view; edit name and notes; extend or change expiry; change `max_devices` (5.4); change sync policy, interval, or grace (5.5); change clock policy (5.9); suspend, resume, revoke; regenerate code (optional); release a binding (Policy A only, 6.3); view activation and sync history.

**Replace License:** creates a new license with a new code, linked by `replaces_license_id`. It copies customer, type, sync policy, reminder settings, expiry time zone, and clock policy, keeps the original `expires_at`, and takes an administrator-chosen `max_devices` (default 1). The original license and bindings stay untouched; the administrator may then suspend or revoke the original (effective on the old device only at its next sync). Audited.

All sensitive changes are audited.

### 5.8 License Generator UI

Sections: **Customer** (select or create inline); **License details** (name, type, duration or expiry, start policy, notes); **Device allowance** (`max_devices` with explanation); **Subscription and synchronization** (duration, and the toggle "Require periodic Internet synchronization" with interval, grace, and reminder schedule; if disabled, show the Policy B warning from 5.5); **Clock policy and expiry time zone** (advanced; defaults 1 hour tolerance, immediate lock, `Africa/Cairo`); **Review and create** (summary; show the generated code, copy button; export/print for authorized roles).

### 5.9 Clock policy

Three values per license, each with a global default in system settings:

| Field | Default | Meaning |
|---|---|---|
| `clock_tolerance_s` | 3600 | Largest allowed difference between display clock and server clock |
| `clock_fix_grace_s` | 0 | Time between detecting a wrong clock at sync and locking (0 = lock immediately) |
| `anomaly_grace_s` | 172800 | Offline runtime allowed with a suspect clock before locking |

The policy can be set at generation and edited at any time. A change reaches a device at its next sync through the signed entitlement. The dashboard shows per display the last reported device time, the skew, and the result of the last clock check (2.4).

## 6. Device Management

### 6.1 Identity data

Identity signals are stored **raw**, never hashed (2.2). **Every signal received in `observe` or `match` mode is stored**, so the administrator can compare options on real data and switch a signal to `match` later without re-collecting. The dashboard shows them to roles with `view_device_identifiers` (Super Admin, License Manager; Support Agent optional). Signal values are not written to application logs. The catalog, modes, matching algorithm, validity rules, blocklist, presets, and conflict handling are in 2.2.

### 6.2 Entities and fields

-   **Device:** `device_id`, `is_blocked`, model, manufacturer, Android version, first seen, last seen.
-   **DeviceIdentitySignal:** device, type (any signal of the catalog in 2.2), class, raw value, first seen, last seen, status (`active`, `colliding`, `ignored`), mode when first observed.
-   **IdentityEvent:** device, type (`SIGNAL_CHANGED` such as `ANDROID_ID_CHANGED`, `HARDWARE_SIGNAL_MISSING`, `CONFLICT`, `SIGNAL_COLLISION`, `PARTIAL_MATCH`), details, timestamp.
-   **DeviceBinding:** `binding_id`, device, license, customer, status (Active or Released), activation time, release time and reason, last successful sync, last issued entitlement serial, **last issued enforcement deadline**, last applied serial, app version, optional display name.
-   **DeviceInstallation:** `installation_id`, public key, algorithm, `key_protection` (`hardware` or `software`), created and replaced times; one current per binding.
-   **RecoveryEvent:** binding, old and new installation, time, source IP, whether the replaced installation had synced in the last 24 hours, outcome.
-   **DeviceSyncState:** last sync time, last reported `device_time_utc`, **clock skew** (device time minus server time), last `clock_check` result, `clock_anomaly` flag, app version.
-   **SyncEvent** (**only the last two sync requests per device are kept**, as a rolling pair; the oldest row is deleted in the same transaction as the insert, so the table never exceeds two rows per device). Fields: `received_at` (server UTC), binding and device, installation, `device_time_utc`, `skew_s`, `clock_check` status, `result` (`ok`, `denied`, `error`), error or denial code, issued entitlement `serial` and `enforcement_deadline`, `last_applied_serial` reported by the client, `trigger`, app version code, API version, source IP, request ID, processing time, number of notifications delivered, whether an update was offered, and the last local failures the client reported (time and reason).
-   **ActivationAttempt:** `received_at`, code ID and hint, license, result code, matched or created Device, signals received, `device_time_utc` and skew, source IP, app version. Retention: the last two attempts per device; attempts that matched no device (wrong codes) are kept for 30 days only and then deleted, so brute-force traffic cannot grow the table.
-   Other history stays complete because its volume is low: `AuditLog`, `RecoveryEvent`, `IdentityEvent`, license and binding history.

UI status labels: Active, Released, Blocked (derived). The installation key is an installation credential; the physical display is identified by its signals.

### 6.3 Device operations

-   List, search (device ID, display name, customer, license, any identity value), filter by status.
-   Device detail: identity signals with history, identity events, bindings, installations, clock skew, enforcement deadline, and a **Sync history** panel showing the **last two syncs** from `SyncEvent` (time, trigger, result, device time, skew, clock check, entitlement serial and deadline issued, app version, IP, errors). License detail shows the matching recent activation attempts.
-   **Release a binding (administrator only, manual):** Policy A bindings only. Policy B returns `POLICY_B_RELEASE_FORBIDDEN` and the button is disabled with an explanation. The confirmation dialog shows the **last issued enforcement deadline**: if the old display is alive and offline, it keeps working until then. The slot frees immediately; the old installation gets `BINDING_RELEASED` at its next sync. A released display that activates again is a new activation and consumes a slot.
-   **Factory reset:** if a hardware signal survives, recovery is automatic (2.2). Otherwise the display appears as new: for Policy A, release the old binding, then activate again with the same code; for Policy B, issue a replacement license.
-   **Block** a Device: refused at activation for any license and denied at next sync.
-   Reassign between licenses only by release (Policy A) and new activation.
-   Flag bindings with no contact for a configurable period (stale slots).
-   **Clock flags:** show the skew and last `clock_check` result for every display; list displays currently failing the check (`CLOCK_INCORRECT`) or reporting `clock_anomaly`, and include them in the overview.

### 6.4 Identity conflicts and settings

-   **Conflicts queue** (Devices page): lists `IDENTITY_CONFLICT` and `SIGNAL_COLLISION` cases with the competing Devices and values. Actions: mark a signal as ignored (stop using it for matching), mark a signal as colliding, or contact the customer. Conflicts are never resolved automatically.
-   **Settings** (`identity.*`): the **mode** (`off`, `observe`, `match`) of every signal type in the catalog (2.2; types the app does not implement yet can be set in advance and simply have no data), `identity.min_matching_signals`, `identity.require_all_present`, a preset selector (A to E), the placeholder blocklist, minimum length, the manual-serial allow-list (CSV import), recovery limit and window, stale-binding threshold, default clock policy (tolerance, fix grace, anomaly grace), default expiry time zone.
-   **Identity analysis report:** for each signal type and each model and Android version: coverage (share of devices that reported a valid value), placeholder rate, duplicates across devices, stability (how often the value changed after a reinstall or update), and, for resets recognized by another signal, how often the value survived. The report drives the decision to move a signal from `observe` to `match`.

## 7. Notification Management

Audiences: one customer, selected customers, all customers, **all customers of a partner**, one device, selected devices, **all screens of a partner**. Customer and all-customer messages reach every Active device of those customers, **including devices activated after publication** until the message expires; the backend creates the recipient record at activation or at the device's first sync. Device-targeted messages go to the selected devices only.

Fields: ID, title, body, type (announcement, maintenance, important update, subscription reminder, license status, custom), priority, audience, created by, created time, optional schedule, optional expiry, status (Draft, Scheduled, Published, Cancelled, Expired).

Delivery: server inbox is the source of truth (2.10). Push is optional later and never replaces it; the product must not require Firebase or Google Play Services.

UI: list (title, audience, type, priority, time, sender, status, delivered count, read count); compose (audience picker, search, title, body, type, priority, send now or schedule, expiry, preview, confirmation before sending to all customers); detail with per-recipient delivery and read state.

## 8. Application Release Management

Distribution is **only by APK from the project's server (sideload)**. Releases have: version name and code, APK, size, SHA-256, release notes, `min_supported_version_code`, policy (Optional or Mandatory), **`mandatory_after`**, `install_mode_hint`, status (Draft, Published, Withdrawn), rollout target.

Operations: upload, draft, publish, withdraw, history, set mandatory with a date, set minimum supported version, target all devices or a rollout group. The backend computes the SHA-256 on upload and verifies the APK signing certificate matches the expected release identity. APKs are stored privately; downloads are authenticated or short-lived. A notification or arbitrary URL can never trigger installation.

## 9. Dashboard Information Architecture

### 9.1 Navigation and pages

Navigation (each item shown only if the account has permission for it): Overview, **Partners**, Customers, Licenses, Devices (with Conflicts queue), Notifications, App Releases, Expiring Licenses, Activity Logs, Accounts and Roles (Super Admin only), System Settings. Every page respects the account's data scope (9.2).

**Overview:** cards for total customers, active, pending, expiring soon, expired, suspended or revoked licenses, registered devices, recently synced devices, devices overdue for sync; lists for expiring licenses, overdue devices, recovery and identity alerts, clock-skew flags, recent activity and notifications; quick actions. Every figure comes from the database with a defined time window.

**Customers:** table with name, phone, ID, status, license count, active devices, created date; bulk select for notification targeting.

**Licenses:** search by name, ID, customer, **activation code** (full or partial); filters (status, type, expiry range, sync policy); columns (name, customer, **code**, type, status, expiry, devices used/max, sync policy, last activity); actions (view, edit, extend, suspend, resume, revoke, regenerate code, replace). **License detail:** overview, customer, devices, sync policy, expiry and reminders, activation history, audit, notes.

**Devices:** table (device ID or name, customer, license, status, last sync, enforcement deadline, app version, clock skew); open **Sync history**; labels: Online or recently seen (configurable window), Offline, Sync due soon, Sync overdue, Clock incorrect, Blocked, Released. "Last seen" is not real-time presence.

**Expiring licenses:** 7 days, 3 days, tomorrow, already expired, with contact info, quick extend, quick message.

**Activity logs:** timestamp, administrator, action, entity, before and after summary for sensitive changes, IP and session metadata, result. Append-only for ordinary admins.

### 9.2 Accounts, roles, and permissions

**Account types**

| Type | Who | Data scope |
|---|---|---|
| Super Admin | Platform owner | Everything |
| Staff | Employees created by a Super Admin | All data, or only selected partners (set per account) |
| Partner user | A person at a partner organization | Only that partner's customers, licenses, and screens |

Only a Super Admin creates accounts, edits them, disables them, assigns permissions, and manages role templates. There can be several Super Admins; the system never lets the last active Super Admin be removed, demoted, or disabled.

**Permissions.** Each account has an explicit permission set, which the Super Admin defines for that account. **Role templates** (editable by the Super Admin) pre-fill the set. A permission is an area plus an action:

| Area | Actions |
|---|---|
| Partners | view, create, edit, archive, import and export |
| Customers | view, create, edit, archive, import and export, view contact details (phone and email) |
| Licenses | view, create, edit and extend, suspend/resume/revoke, replace license, regenerate code, view codes |
| Devices | view, release, block, resolve identity conflicts, view raw identifiers |
| Notifications | view, create and send |
| App releases | view, upload and publish |
| Reports and exports | view reports, export data |
| Audit logs | view |
| Settings | view, edit |
| Accounts and roles | Super Admin only |

**View only** is a template containing only `view` actions. It is enforced on the server: every state-changing HTTP method (POST, PUT, PATCH, DELETE) is rejected for such accounts, not merely hidden in the UI.

Suggested templates: Super Admin (everything), License Manager, Support Agent, Update Manager, Viewer (view only), **Partner Viewer** (view only inside its partner), **Partner Manager** (view and add customers inside its partner). The Super Admin can create custom templates.

**Scope.** Every query is filtered by the account's data scope **on the server** (row-level): lists, search, overview counts, exports, notification audiences, and object lookups by ID. A partner user can never read another partner's data, even by guessing an ID.

**Partner user defaults:** view the customers, licenses, and screens of their own partner; optionally add customers. They cannot see activation codes, raw device identifiers, or customer contact details, and cannot release or block devices or change policies, unless the Super Admin grants those permissions.

### 9.3 Login and landing page

There is **one login page** for everyone. After authentication the server decides where to send the user, from the account type and permissions:

-   **Super Admin:** main dashboard (Overview) with every section.
-   **Staff:** main dashboard with only the permitted sections. Landing is the Overview within the account's scope, or the first permitted section if the Overview is not permitted.
-   **View-only accounts:** the same pages, read-only (action controls hidden, writes rejected by the server).
-   **Partner user:** the partner dashboard (Overview limited to their own partner: customers, licenses, screens, expiring licenses), showing only permitted sections.

A saved "return to" destination is honored only if the account may access it. The navigation menu is built from permissions; a direct URL to a forbidden page returns 403. A first login with a temporary password forces a password change, and prompts MFA enrollment when it is required.

### 9.4 Additional dashboard features

-   **Global search** across partners, customers, licenses (name or code), and devices (ID, identifier, display name), filtered by the account's scope.
-   **Bulk actions:** extend selected licenses, send a notification to selected customers or screens, export selected rows.
-   **Exports** (CSV or Excel) need the export permission, are scoped, size-limited, and audited.
-   **Languages:** Arabic and English with full right-to-left support. Dates are shown in the account's time zone (default Cairo); license pages also show the license's own expiry time zone.
-   **Admin alerts** by email (and optional webhook): identity conflicts, recovery review required, licenses about to expire, displays failing the clock check, devices overdue for sync. Each account subscribes only within its scope.
-   **Saved filters** per account.
-   Notification audiences include **all customers of a partner** and **all screens of a partner**; release rollout groups can be defined by partner.

## 10. Data Model

Normalized models with foreign keys, constraints, indexes and transactions for: `Partner`; `AdminAccount` (type, partner link, data scope, status), `RoleTemplate`, `AccountPermission`, `AccountPartnerScope`, `MfaCredential`, `AdminSession`, `LoginEvent`, `AccountInvitation`, `PasswordResetToken`, `SavedFilter`, `AlertSubscription`; `Customer` (with nullable `partner` link); `License` (with plain unique `activation_code`); `Device`, `DeviceIdentitySignal`, `IdentityEvent`, `DeviceBinding`, `DeviceInstallation`, `RecoveryEvent`, `DeviceSyncState`, `SyncEvent`, `ActivationAttempt`; `AuthChallenge`; `LicenseEvent`; `Notification`, `NotificationRecipient`, `NotificationDeliveryEvent`; `AppRelease`, `AppReleaseTarget`; `AuditLog`; `SystemSetting`.

Data rules:

-   A customer has at most one partner (nullable). A partner user account must have a partner. Partner scope is derived through `Customer.partner`, never copied onto licenses or devices.
-   An account's permissions and scope are evaluated on the server for every request.
-   A license belongs to one customer and has many bindings, limited by `max_devices` (counting Active only).
-   **A Device has at most one Active binding at any time, across all licenses** (partial unique constraint).
-   One current DeviceInstallation per binding.
-   (signal type, value) is unique per Device and indexed for lookup; a value seen on several Devices becomes `colliding`.
-   Expiry and sync deadlines are stored separately; all timestamps are UTC.
-   Soft deletion or archiving wherever traceability matters.

## 11. Backend Security and Operations

### 11.1 Rate limiting and abuse control

Rate-limit activation separately per activation code, per device signals, and per source IP. **Do not limit by IP alone**: many displays in one school or office share one NAT address, and bulk activation of a legitimate license must work. Use a higher IP threshold. Evaluate the decision table in the stated order so responses do not reveal near-valid codes.

### 11.2 Signing keys and secrets

-   The entitlement signing private key lives only on the backend, in deployment secrets or a key manager, never in Git or the APK.
-   Support key rotation (`kid`, at least two public keys embedded in the app).
-   Back up the signing key securely and document the loss-recovery procedure. Use **separate keys for staging and production**, and ship the matching public key per build flavor.
-   Codes and device identifiers are stored plain (5.2, 6.1); compensate with strict access control, encrypted backups, and log hygiene.

### 11.3 API and admin security

HTTPS only, with a certificate chain that validates on the oldest target Android version (some older Android versions do not trust newer CAs such as Let's Encrypt roots; test on the real displays or ship trust anchors through the app's network security config). Strict serializer validation, object-level authorization, CSRF protection and secure cookies for dashboard sessions, short-lived credentials where relevant, secrets from the environment. A matching device signal never bypasses license status, revocation, blocking, or ownership checks. Strong passwords, optional MFA, confirmation for destructive actions, explicit confirmation before sending to all customers, protected APK upload.

### 11.4 Privacy and retention

Collect only the customer and device data needed for licensing, support, and updates. Restrict phone numbers, codes, and identifiers by role. Define retention for logs, sync history, and notifications.

### 11.5 Dashboard authentication, sessions, and account security

**Passwords.** Hashed with Argon2id and a per-password salt. Minimum 12 characters, with common and breached passwords rejected. No password hints. A password change revokes all other sessions of that account.

**Login protection.** Rate limit per account and per IP. Temporary lockout after repeated failures (for example 5 failures, 15 minutes, increasing). Identical error for unknown user and wrong password. No account enumeration in login, invitation, or password-reset flows.

**MFA.** TOTP authenticator apps with single-use recovery codes. **Mandatory for Super Admin**; can be required for all staff and partner users. A Super Admin can reset another user's MFA (audited, with step-up).

**Sessions.**

-   Server-side sessions (database or Redis); the session ID is rotated at login and whenever privileges change.
-   Cookies are `HttpOnly`, `Secure`, `SameSite=Lax` (or Strict), and scoped to the dashboard host.
-   Idle timeout 30 minutes; absolute lifetime 12 hours (8 hours for Super Admin). No "remember me" by default.
-   A **My sessions** page lists active sessions (device, IP, last activity) and lets the user revoke them. A Super Admin can revoke any session and force a logout.
-   Sessions are revoked on password change, MFA reset, role or permission change, and account disable. Logout destroys the server-side session.
-   CSRF protection on every state-changing request.

**Step-up re-authentication.** These actions require re-entering the password (and MFA if enabled) when the last authentication is older than 5 minutes: creating or editing accounts and permissions, resetting MFA, releasing or blocking devices, replacing a license, bulk exports (including codes), changing settings, archiving partners.

**Account lifecycle.** The Super Admin creates an account and sends an invitation: a single-use set-password link valid 24 hours, or a temporary password with forced change. Accounts are disabled, never deleted, so history stays intact. Partner accounts are disabled automatically when their partner is archived. The first Super Admin is created by a management command at install time. Password reset uses a single-use, short-lived emailed token, and MFA is still required.

**Authorization.** Permissions and data scope are enforced on the server in every view and API call, through permission classes and scoped querysets. The UI only reflects them. Every object lookup is checked. State-changing methods are rejected for view-only accounts.

**Browser and transport hardening.** HTTPS only with HSTS. Content-Security-Policy, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`. No CORS for the dashboard. Upload limits for APK files (type, size, scanning).

**Network separation.** The dashboard and admin API use a different hostname from the device API. Optional IP allow-list for Super Admin accounts and for the admin hostname. The device API never accepts dashboard sessions, and the dashboard never accepts device credentials.

**Auditing.** Record logins (success and failure), logouts, MFA events, password changes, account and permission changes, session revocations, step-up events, exports, bulk code views, and all sensitive actions, with actor, IP, user agent, and time. Each account page shows its last 20 login events. Super Admins are alerted on repeated login failures, logins from a new device, and permission changes.

## 12. Backend Build Plan, Tests, Deployment

### 12.1 Order of work

0.  **Phase 0 report** (1.3) received: it sets the enabled identity signals and the minimum Android version used by tests.
1.  Backend foundation: Django project, PostgreSQL, secrets, API versioning and OpenAPI, test setup.
2.  Partners, customers, and accounts: models, CRUD and CSV import, the partner-to-customer-to-license-to-device hierarchy, account types, permission templates, scoped queries, login and landing routing, MFA, sessions, invitations, audit foundation (9.2, 9.3, 11.5).
3.  License engine: license model and lifecycle, code generation (plain), duration calendar rule, device limit, sync policy A and B rules, reminder policies, clock mode, generator and detail UI, Replace License.
4.  Device management: Device, signals, bindings, installations, recovery; identity matching (2.2); release and block; Policy B release prohibition; conflicts queue; clock-skew fields.
5.  Signing and sync API: key configuration; canonical entitlement; nonce authentication; activation with the full decision table; unified sync endpoint with `sync_hints`; identity configuration endpoint; `SyncEvent` and `ActivationAttempt` logging; server-side tests.
6.  Notifications: models, targeting including later-activated devices, inbox delivery, compose and detail UI, scheduling.
7.  Releases: upload, checksum and signature verification, publish, withdraw, mandatory dates, rollout.
8.  Dashboard completion: overview, expiring licenses, overdue devices, reports and export, roles, settings, audit views.
9.  Hardening: permission review, rate limits, validation, backup and restore test, HTTPS, monitoring.

### 12.2 Acceptance tests

-   A customer with name and phone can be created; a license can be generated with type, duration, device count, sync policy, reminder schedules, and clock mode.
-   Device limit holds under concurrent activation.
-   License code is visible and searchable by authorized roles, and hidden from roles without `view_license_codes`.
-   Activation decision table is exercised for every row, in order, including recovery over the limit and a new activation after release.
-   Identity matching with the signal catalog: `observe` signals are stored but never decide; a `match` serial or other hardware signal recovers a display whose `android_id` changed (`ANDROID_ID_CHANGED` recorded); a contradicting hardware value with the same `android_id` gives `IDENTITY_CONFLICT`; placeholder values are ignored; a value found on two Devices becomes `colliding`; `min_matching_signals` = 2 and `require_all_present` behave as specified; each preset A to E produces the documented outcome; with no usable hardware signal a reset display is a new Device; the identity analysis report reflects stored data; the app collects exactly the signals listed by `GET /api/v1/identity-config`.
-   Logging: every sync request writes a `SyncEvent` (including denied and failed ones) and the table never holds more than two rows per device; the Sync history panel shows exactly those two; activation attempts are bounded as specified (two per device, 30 days for unmatched).
-   Release is rejected for Policy B (`POLICY_B_RELEASE_FORBIDDEN`) and works for Policy A with the deadline warning; a released display consumes a slot on re-activation; a blocked device cannot activate under any license.
-   `max_devices` cannot drop below the Active count on a Policy B license.
-   Replace License creates a linked license, carries over `expires_at`, and leaves the original binding untouched.
-   Recovery limits and anomaly alerts fire as specified.
-   Every sync returns a new `serial` and a renewed `enforcement_deadline` (Policy A), `sync_hints`, notifications, and update info; `device_time_utc` and clock skew are stored; a skew above the license's `clock_tolerance_s` returns `clock_check.status = incorrect` and refuses activation with `CLOCK_INCORRECT`.
-   Expiry dates: a date of 1/8/2027 is stored as 2027-08-01 23:59:59 in the license's `expiry_timezone`, correct across daylight-saving changes; N-month durations clamp to the last day of short months; `expires_at` is not recomputed on sync.
-   Clock policy: tolerance, fix grace, and anomaly grace can be edited per license before and after issuance and reach devices at the next sync; changing the tolerance changes the result of the next clock check.
-   Notifications reach later-activated devices; delivery and read acknowledgements are stored.
-   Release upload computes the checksum and rejects the wrong signing certificate; `mandatory_after` is honored.
-   Hierarchy: a partner page lists its customers and all their screens; a customer page lists licenses and screens grouped by license; moving a customer to another partner moves its screens in every view and is audited; a device page shows license, customer, and partner.
-   Customers: form creation, CSV import with preview and duplicate warnings, export, search, and filters work.
-   Accounts: only a Super Admin can create or edit accounts and permissions; the last Super Admin cannot be removed, demoted, or disabled; one login page routes Super Admin, staff, view-only, and partner users to their correct landing pages; forbidden URLs return 403.
-   View-only accounts: every POST, PUT, PATCH, and DELETE is rejected by the server.
-   Scope isolation: a partner user (or a staff account limited to some partners) cannot read, search, count, export, or fetch by ID anything outside its scope.
-   Authentication: Argon2id hashing; weak and breached passwords rejected; lockout after repeated failures; identical errors for unknown user and wrong password; MFA mandatory for Super Admin; invitation and reset links are single use and expire; idle (30 minutes) and absolute (12 hours, 8 for Super Admin) timeouts; session ID rotation; My sessions and forced logout; sessions revoked on password, role, and permission changes; step-up re-authentication on sensitive actions; CSRF protection; security headers present; the dashboard rejects device credentials and the device API rejects dashboard sessions.
-   Role permissions block unauthorized actions; sensitive changes and all security events appear in the audit log.
-   Rate limits do not block bulk activation from one NAT address within normal use.
-   Dashboard figures match database records.

### 12.3 Deployment and operations

Linux server (VPS or equivalent) with PostgreSQL and automated backups, Nginx and HTTPS, secrets from the environment, background worker if Celery is used, private APK storage, structured logs and error monitoring (sync success rate, activation failures, identity conflicts), health-check endpoint, migration and restore procedures, key backup and rotation procedures. Size the server for expected device count, sync traffic, APK storage, and notification volume. Keep APKs outside the database.

------------------------------------------------------------------------

# PART C --- INTEGRATION, DEFAULTS, AND FINAL REQUIREMENTS (shared)

## 25. End-to-End Sequences

### 25.1 Activation

1.  App collects identity signals, creates its installation ID and key pair.
2.  User enters the code. App requests a nonce and sends the signed activation request (2.7).
3.  Backend finds the code, checks license status, runs the clock check on `device_time_utc` (2.4), runs identity matching (2.2), checks blocked state, then the decision table (recovery, other license, or new activation under the transactional limit).
4.  Backend signs an entitlement bound to the binding and the installation key and returns it with `server_time` and `sync_hints`.
5.  App verifies signature and `device_key_fp`, stores state and trusted-time anchor, opens the workspace, and syncs.

### 25.2 Sync

1.  A trigger fires (2.8); the app requests a nonce and sends the authenticated sync request.
2.  Backend verifies binding and device state, computes the effective license and sync policy, issues a new entitlement with a new `serial` and renewed `enforcement_deadline`, and selects notifications and the applicable release.
3.  Backend returns one structured response.
4.  App verifies it, persists entitlement and anchor atomically, updates inbox and update state, acknowledges notifications, and restarts the reminder cycle.

A malformed response is never treated as permission to continue indefinitely.

## 26. Offline Changes and Error Handling

**Changes while a display is offline.** Extensions arrive at the next sync. A larger `max_devices` is available to new activations immediately. Suspension and revocation take effect on a device only at its next sync; an offline display continues within the entitlement it holds, until its signed deadline or expiry. Under Policy B this is why bindings are never released. After a release (Policy A) the old display may run until its last issued deadline, which the release dialog shows. No design claim of instant remote locking for offline displays.

**Errors.** Both sides distinguish: no network; DNS or TLS failure; server unavailable; authentication failure; invalid or released binding; invalid, expired, suspended, or revoked license; blocked device; identity conflict; invalid signature or key fingerprint mismatch; incompatible API version; malformed response; update download failure; APK checksum or certificate mismatch; clock incorrect; clock anomaly.

For transient failures: retry with backoff and jitter, keep the current valid entitlement until its real deadline, do not reset sync time, do not accept unsigned license changes, offer manual retry. For authoritative denials: apply the lock state, keep user data, show recovery instructions.

## 27. Defaults

| Setting | Default |
|---|---|
| Business hierarchy | Partner (optional) -> Customers -> Licenses -> Devices; a customer can have several licenses and screens |
| Accounts | Super Admin creates accounts and permissions; types Super Admin, Staff, Partner user; one login page with landing by account; view-only enforced on the server |
| Dashboard security | Argon2id; MFA mandatory for Super Admin; idle 30 min, absolute 12 h (8 h Super Admin); step-up for sensitive actions |
| License ownership | One customer per license |
| Device allowance | Chosen per license; reinstall and recognized reset consume no slot |
| Activation code | Plain, visible to authorized roles, unique |
| Identity signals | `android_id` = `match`; every other catalog signal = `observe` (stored, not used) until chosen from the Phase 0 report and the identity analysis report; preset B once hardware signals are enabled |
| Device release | Manual, administrator only, Policy A only; never Policy B |
| Factory reset | Automatic if a hardware signal survives; otherwise release (A) or replacement license (B) |
| License start | First successful activation |
| Periodic sync required | Yes (Policy A) |
| Sync interval and grace | 30 days, 0 days |
| Sync reminders | 3, 2, 1 days before the deadline |
| Expiry reminders | 7, 3, 2, 1 days before expiry |
| Enforcement | Lock at the exact instant, even during a session; autosave first |
| Clock policy | Tolerance 1 hour (per license, editable at issuance or later); lock immediately on a wrong clock at sync; 48 hours offline anomaly grace |
| Expiry | Absolute date, end of day in the license's `expiry_timezone` (default `Africa/Cairo`) |
| Sync triggers | After power-off or reboot (immediately when the network is up), launch (older than 1 h), connectivity regained, every 12 h in background, 6 h in foreground, hourly inside reminder window |
| Logging | Last two syncs kept per device; activation attempts: last two per device, unmatched attempts 30 days; audit and security history kept in full |
| Recovery review threshold | More than 3 recoveries per binding in 30 days |
| Notifications | Server inbox fetched at sync; reach later-activated devices until expiry |
| Updates | Sideloaded APK; optional or mandatory with `mandatory_after`; quiet window 02:00 to 05:00 |
| Local data on lock | Autosave and preserve; never delete |

## 28. Final Requirements

1.  Complete the Phase 0 hardware report first.
2.  Backend and dashboard are an independently testable product: schema and migrations, documented API, customer, license, and device administration, license generation with per-license subscription and sync policy, activation and entitlement issuance including recovery, sync endpoint, notifications, releases, automated tests, deployment documentation.
3.  The Android client treats the backend as the authority for current license state and its locally stored, verified entitlement as the authority for what it may do while offline.
4.  Non-goals: PDF features are out of scope; no deletion of customer documents on lock; no dependency on constant Internet or push; no assumption of Google Play Services or Play distribution; no promise of silent installs on unmanaged displays; no private keys in the APK; no release of Policy B bindings; no claim of perfect enforcement against rooted devices or clock manipulation.

------------------------------------------------------------------------

# APPENDIX A --- DECISION LOG

Decisions confirmed by the product owner:

| Topic | Decision |
|---|---|
| Business structure | Partners own customers; customers own licenses and screens; a customer may have several screens |
| Dashboard accounts | Only the Super Admin creates accounts and sets permissions (including view-only); one login page that routes each account to its place |
| Logs | Keep only the last two syncs per device to limit data growth |
| Factory reset | Administrator manually releases the old binding (Policy A) |
| Policy B | Release forbidden; lost or reset device gets a replacement license |
| Locking while open | Reminders for 3 days; lock immediately at the deadline |
| Android versions | All versions on the displays; minimum fixed in Phase 0 |
| Distribution | Sideloaded APK from the project's server |
| Device identifier | Stored raw (no HMAC). The catalog documents all options; the backend handles any type generically, and the production app implements only `android_id` plus the signals selected after Phase 0 |
| Time between syncs | Internal counter after each sync (kept), plus a persisted time checkpoint so power-offs and reboots are handled; sync immediately after boot |
| Clock | Display sends its time at activation and every sync; allowed difference 1 hour, editable per license (at issuance or later) because other countries are targeted; wrong clock locks immediately until corrected; server time is the authority, shown in Cairo time by default |
| Activation code | Stored plain and visible |

Defaults chosen by the specification (change if the business disagrees): every identity option in the catalog is collected and stored (`observe`) until the administrator moves it to `match`, and automatic factory-reset recovery applies once a surviving signal is in `match` mode; identity conflicts are never auto-resolved; trusted time uses an absolute server-calculated expiry, an anchor plus persisted checkpoint between syncs, and a server-verified clock check at every activation and sync; sync triggers and frequencies as in 2.8; mandatory updates carry a `mandatory_after` date; replacement license keeps the original expiry; recovery threshold 3 per 30 days.



# REVISION 4 — NORMATIVE PRODUCT DECISIONS AND IMPLEMENTATION CONTRACT

**This section is authoritative and supersedes any conflicting Revision 3 wording above.** Revision 3 material is retained for background and detail; implementers MUST follow these Revision 4 rules. Both deliverables include this complete amendment so either agent can work independently.

## 1. Architecture and technology
- Deliverables are independent: Backend/Dashboard and Android Licensing Client. Each document contains the shared contract and complete requirements relevant to its component.
- Backend: Python, Django, Django REST Framework, PostgreSQL; server-rendered Django templates/customized Django Admin; Nginx + Gunicorn. Do not introduce React, Redis, Celery, microservices, or other infrastructure in v1 unless a demonstrated requirement makes it necessary. Scheduled work may use a simple database-backed management command/cron.
- Dashboard supports Arabic and English, correct RTL/LTR, responsive desktop-first layouts.
- All API timestamps are ISO-8601 UTC. Store timezone-aware timestamps. Default license timezone is Africa/Cairo; allow per-license timezone.
- Ed25519 signs entitlements. Private signing keys remain only on backend; Android contains public verification keys only. TLS is mandatory.

## 2. License types, dates, and activation-code handling
- License types: Lifetime, Monthly, Yearly, Custom. A trial is a Custom license (e.g. 7 or 14 days), not a separate type.
- Fields: id, activation_code, customer_id, Partner owner/scope, type, duration configuration, start_policy, starts_at, expires_at, max_devices, status, offline_grace, sync_interval, sync_warning_offsets, expiry_warning_offsets, timezone, notes, created_by, timestamps, policy_version.
- Start policy defaults to first successful activation. Admin may choose explicit start date/time. Calculate expiry once on server and persist as absolute UTC. Lifetime has expires_at=null. Monthly/yearly use calendar arithmetic, not fixed 30/365 approximations; clamp invalid target month dates to the last valid day. Custom duration supports days or explicit expiry date.
- Activation codes MUST be stored as retrievable plain text, uniquely indexed, because authorized staff need to retrieve and resend them. Do not hash, HMAC, pepper, or encrypt the code field as a substitute. Protect with least-privilege database access, TLS, encrypted backups, restricted exports, and never log codes. Separate permissions: view_code, copy_code, export_code. Copy/export are audited; viewing may also be audited. Regeneration invalidates old code and is audited.
- Statuses: Pending, Active, Suspended, Revoked, Expired. Expiry is derived/enforced from persisted expires_at; transitions are transaction-safe and audited.

## 3. One synchronization/offline policy (Revision 3 Policy A/B is removed)
There is exactly ONE offline policy model. Do not implement Policy A/Policy B or a no-sync-required license mode.
- Each license has sync_interval (how often client should attempt sync) and offline_grace (maximum time since last successful validated sync before lock). These are separate settings. Default offline grace is 30 days. Sync interval is independently configurable; a reasonable operational default is 24 hours, not a replacement for the 30-day enforcement deadline.
- On each successful sync, server issues a new signed entitlement and sets offline_enforcement_deadline = server_time + offline_grace. Sync interval does not add to or extend grace.
- Enforce both license expiry and offline enforcement deadlines locally. Lock at the earliest applicable instant. Lifetime has no expiry deadline but still obeys offline grace.
- Trial expiry must enforce offline even if display never reconnects.
- Warning offsets are separate arrays: sync warnings before offline deadline; expiry warnings before expiry. Admin configures during issuance and may edit later; changes apply after next successful sync. Example offsets (not mandatory defaults): sync 7/3/1 days; expiry 3/2/1 days. Persist milestones locally to avoid repeated spam; persistent banner during warning window; show only most recent missed milestone.
- Sync interval is a scheduling hint. Offline grace is the hard enforcement limit. Never compute deadline as interval + grace.

## 4. Time and offline enforcement
- Entitlement includes server_time, issued_at, expires_at, offline_enforcement_deadline, offline_grace_seconds, sync_interval_seconds, warning offsets, serial, policy_version, license state/type, activation ID and installation public-key fingerprint.
- Android persists signed entitlement, highest accepted serial, last server-time anchor, monotonic/boot-aware checkpoint where available, and deadlines. Verify signature and installation-key binding at startup and before workspace access.
- Defend against wall-clock rollback, reboot, power loss, and local-state rollback using server-time anchors, monotonic elapsed time during a boot, persisted checkpoints, serial anti-rollback, and anomaly handling. Successful sync reanchors trusted time. Do not claim perfect protection against rooted devices, firmware modification, or compromised OS.
- Enforce at startup and continuously while running. Before lock, autosave; never delete PDFs, annotations, or local data. Lock the entire paid PDF workspace at exact earliest applicable deadline. Keep activation, sync, support, and mandatory updater recovery screens available.
- Test trial expiry offline, Lifetime offline deadline, clock rollback, reboot, power loss, local storage rollback, and transient network failure. Failed sync never renews deadline.

## 5. Device identity, slots, reactivation, anti-copy
- Collect available identity signals and descriptive metadata for admin review: Android ID, Widevine/serial/MAC only where accessible, manufacturer, model, build fingerprint, Android version, installation metadata, key protection, etc.
- Identity signals are informational only. They MUST NOT automatically match a physical display, recover an installation, strictly bind hardware, reject activation, release slots, or make automatic approval decisions. Do not implement Revision 3 identity matching presets/modes, automatic factory-reset recovery, or identity-conflict rejection.
- max_devices counts Active Activation records. Default 1. First activation consumes one slot. If full, return DEVICE_LIMIT_REACHED / “License already in use”. Use DB transaction + row lock on License to prevent concurrent over-allocation. Idempotency keys prevent duplicate writes on retry.
- Increasing max_devices opens capacity immediately. Reducing below Active count marks license over-limit and blocks new activations; never auto-release an activation.
- Reinstall/factory reset: user selects Request Reactivation. Client sends code plus current signals/metadata. Backend creates Pending ReactivationRequest and does NOT free a slot. Admin/authorized Staff reviews old/new details and approves/rejects. Approval changes selected old Activation to Released and preserves history. User then retries ordinary activation; new installation consumes a slot. Request itself never releases a slot.
- Old offline installation may continue until its last signed entitlement expires; dashboard warns Admin when releasing an activation that may still have offline access.
- Separately, every installation creates a unique key pair. Prefer non-exportable Android Keystore private key, hardware-backed where available; software fallback on older/cheap devices is weaker and must be documented. Register public key and bind entitlement to SHA-256 fingerprint device_key_fp. Requests prove possession by signing server nonce/request. Copied app data/entitlement without private key must fail. Set android:allowBackup=false and exclude licensing state from backup/transfer. Reinstall may lose key and uses manual reactivation. Key binding is anti-copy, not hardware identity recognition.

## 6. Permissions, accounts, Partner isolation
- Account categories are Admin, Staff, Partner, but categories do not imply fixed permission bundles. Admin creates accounts and assigns arbitrary granular combinations, including view-only. Admin can change permissions at any time. Disable accounts rather than delete. Audit account creation/disablement, permission grants/revocations, and scope changes.
- Example permissions (not closed list): customers.view/create/edit/archive; licenses.view/create/edit/extend/suspend/resume/revoke; license_codes.view/copy/export; devices.view/block/release; reactivation.view/approve/reject; notifications.view/create/send; updates.view/upload/publish; reports.view/export; accounts.create/edit/disable; settings.view/modify; audit.view/export.
- Staff may be view-only or any Admin-selected combination. Partner may be view-only, issue licenses only within own Partner scope, or receive any custom combination explicitly granted by Admin.
- Enforce authorization on every dashboard action and API endpoint, including object-level querysets and nested resources. Never rely on hidden UI buttons. Partner requests must be filtered server-side by partner scope; guessing another Partner IDs must never expose customers, licenses, activations, devices, notifications, or reports. Partner license creation forcibly sets owner to authenticated Partner; never trust client-supplied partner_id to expand scope.
- Admin may explicitly grant cross-partner scope only where needed and audited. Deny by default.

## 7. Android API v1 — exactly three main operations
Base path /api/v1/, JSON, HTTPS, request IDs, schema validation, consistent errors. Three Android business operations:
1. POST /api/v1/auth/challenge — security preflight; obtains short-lived single-use nonce.
2. POST /api/v1/activation — action=activate for first activation OR action=request_reactivation.
3. POST /api/v1/sync — unified sync for license state, signed entitlement, time anchor, deadlines/policies, notifications, acknowledgements, update metadata, instructions.
Do not add separate Android-facing status, notification list/received/read, identity-config, or update-check endpoints in v1. Admin/dashboard APIs are separate.

### 7.1 Challenge
Request: installation_id UUID, public_key base64, algorithm ECDSA_P256 or RSA_2048, key_protection hardware_backed/keystore/software.
Response: challenge_id UUID, nonce base64url, expires_at UTC, server_time UTC.
Nonce is random, single-use, short-lived (e.g. 120 seconds), bound to installation/public key, and consumed atomically. Do not trust device clock for nonce expiry.

### 7.2 Activation request/response
Request fields: request_id UUID/idempotency key; action; activation_code (plain over TLS, never log); installation_id; public_key; algorithm; key_protection; challenge_id; nonce_signature; app_version_name/code; device_time_utc (diagnostic only); identity_signals array of type/value/source/read_status for available signals; device_metadata (manufacturer, model, product, Android release/API, build fingerprint, display name, install metadata).
For activate: validate code/license state/expiry; atomically check active slots; create Activation and register key. Return activation ID, signed entitlement, server time, sync hints. Duplicate idempotency key returns original result.
For request_reactivation: validate code sufficiently to locate license and apply abuse limits; create Pending ReactivationRequest with old/new metadata. It MUST NOT release slot or activate new installation. Return REACTIVATION_PENDING, request ID, server time, safe status. After Admin approval releases selected old Activation, client retries action=activate with fresh challenge/signature.
Success response fields: request_id; activation_id; license {id,type,status,expires_at,max_devices,active_devices}; server_time; entitlement {payload canonical-base64url-json, signature base64url-ed25519}; sync_policy {sync_interval_seconds,offline_grace_seconds,offline_enforcement_deadline}; warnings {sync_offsets_seconds,expiry_offsets_seconds}.
Error envelope: error {code,message,request_id,details}. Codes include INVALID_CODE, LICENSE_EXPIRED, LICENSE_SUSPENDED, LICENSE_REVOKED, DEVICE_LIMIT_REACHED, REACTIVATION_PENDING, REACTIVATION_REJECTED, RATE_LIMITED, INVALID_CHALLENGE, INVALID_PROOF, IDEMPOTENCY_CONFLICT, INCOMPATIBLE_API_VERSION.

### 7.3 Unified Sync request/response
Request fields: request_id; installation_id; activation_id; app_version_name/code; trigger (launch, foreground, connectivity, periodic, after_boot, warning, manual); device_time_utc; last_applied_entitlement_serial; clock_anomaly; changed identity_signals; changed device_metadata; notification_acks [{notification_id,received_at,read_at}]; update_state {installed_version_code,downloaded_release_id}.
Authenticate by nonce/proof-of-possession signature; apply rate limits/idempotency to writes. Server verifies installation key, Activation still Active, license status, expiry and scope. Failed sync never renews deadline.
Response fields: request_id; server_time/server_time_utc; license {id,type,status,starts_at,expires_at,timezone,max_devices,active_devices}; activation {id,status}; entitlement {payload,signature}; sync_policy {sync_interval_seconds,offline_grace_seconds,offline_enforcement_deadline}; warnings {sync_offsets_seconds,expiry_offsets_seconds}; notifications [{id,title,body,priority,created_at,expires_at}]; update {available,release_id,version_name,version_code,policy,mandatory_after,min_supported_version_code,release_notes,download_url,sha256,signing_certificate_sha256} or null; instructions {sync_after_seconds,message}.
Returned notifications are unread/unexpired and within installation/customer scope. Client stores locally and sends received/read acknowledgements in next Sync. Update object may be null. Verify and persist entitlement before resetting local offline deadline.
HTTP: 200 valid sync; 400 schema; 401 invalid proof; 403 blocked/released/unauthorized activation; 409 state/idempotency conflict; 429 rate limited with Retry-After; 5xx transient. Stable errors only; never leak stack traces or code-prefix validity.

## 8. Notifications
Server-side inbox/pull only; no push dependency and no separate Android notification endpoints. Admin/Staff with scope targets customers, Partners, licenses, activations/devices. Partner targets own scope only. Sync returns unread/unexpired messages. Client stores locally; next sync posts received/read acknowledgements. Offline devices receive next sync; no immediate-delivery promise. Track delivery/read per recipient/activation and deduplicate by notification ID.

## 9. Updates
One stable release only in v1. No beta/canary, rollout percentages, or multiple channels. Release fields: version_name/code, APK, size, SHA-256, signing certificate SHA-256, release notes, Optional/Mandatory policy, min_supported_version_code, mandatory_after, published state, direct download URL. Sync returns metadata and URL; no separate update-check endpoint. Download in background, verify checksum and APK signing certificate, install through Android package installer. Optional may be deferred. After mandatory_after, old version cannot open workspace; updater/recovery UI remains accessible. Update never renews license or bypasses expiry. Silent install is not guaranteed on unmanaged devices; Device Owner may permit it.

## 10. Dashboard pages and license generator
Required pages: Dashboard; Customers & Partners; Licenses & License Generator; Activations & Devices; Reactivation Requests; Notifications; App Updates; Accounts & Custom Permissions; Settings; Audit Logs; Reports.
Generator fields: type/duration; customer; Partner owner; max_devices; start policy/date; timezone; sync interval; offline grace; sync warning offsets; expiry warning offsets; notes. Preview deadlines/warnings before save.

## 11. Minimum data model
User, Permission, UserPermission, Partner, Customer, License, Activation, InstallationKey (or embedded in Activation), ReactivationRequest, EntitlementIssuance/serial, SyncEvent, Notification, NotificationRecipient/Acknowledgement, AppRelease, AuditLog, IdempotencyRecord, ChallengeNonce. Use foreign keys, indexes, unique constraints, transactions, and soft-disable/archive where appropriate. Operational sync retention may be bounded, but security/audit and license lifecycle history must be retained under explicit retention policy. Never silently erase activation/reactivation history.

## 12. Backend security and acceptance
- Django domain services separate from views/serializers: license lifecycle, calendar expiry, activation/slot allocation, reactivation workflow, entitlement signing, challenge verification, sync orchestration, notification targeting, release service, permission/scope enforcement, audit.
- Use transaction.atomic and row locks for activation/release. Idempotency record and business mutation commit together.
- Object-level authorization on every read/write; Partner-scoped querysets from authenticated principal. Test cross-partner IDOR for every resource.
- Rate-limit code attempts by IP, installation, and code fingerprint without logging code. Generic invalid-code responses. TLS, CSRF/session security, secure cookies, password hashing, optional MFA, secrets via environment/secret store, signing-key rotation with kid, encrypted backups, restore drills.
- Never commit secrets/production keys. Audit sensitive reads/copies/exports, lifecycle changes, slot releases, approvals/rejections, notification sends, update publishes, account/permission changes.
- Tests: arbitrary permission combinations/view-only; Partner isolation; code retrieval/audit; calendar edge cases/leap years/timezones; Lifetime; offline grace; activation concurrency; idempotent retry; pending reactivation never frees slot; approval releases only chosen activation; identity signals never auto-match; key proof; copied data fails without private key; entitlement signature/serial rollback; warnings; notification ack; update checksum/signature; transient errors; API versioning.
- Deploy PostgreSQL backups, Nginx/Gunicorn, HTTPS, private APK storage, health check, migrations, logging/monitoring, signing-key backup/rotation, documented restore.

## 13. Android implementation and acceptance
- Isolate licensing from PDF rendering/annotation. Services: ActivationManager, ChallengeClient, LicenseRepository, EntitlementVerifier, InstallationKeyManager, SyncManager, TrustedClock, OfflinePolicyManager, ReminderManager, NotificationInbox, AppUpdateManager, LicenseGate, SecureLocalStorage.
- Never rely on local boolean. Verify signature, schema, key fingerprint, serial, status, expiry and offline deadline at startup and before workspace access.
- Use Keystore non-exportable private key where supported; hardware-backed where available; software fallback marked weaker. Do not use Android ID or hardware signal as automatic identity binding.
- Set android:allowBackup=false; exclude licensing files/preferences/database from backup and transfer. Protect serial/checkpoints against ordinary rollback; document rooted-device residual risk.
- Activation UI accepts code. Reactivation UI explains request does not immediately free old slot. After approval user retries activation.
- Sync at activation; launch/foreground if stale; connectivity regained; after boot when network returns; periodic by server hint; warning window; manual Sync now. Backoff with jitter capped to an hour. Failed network call does not renew offline grace.
- Persist reminder milestones, avoid repeats, show persistent banner and only most recent missed milestone.
- At deadline autosave and lock full workspace, preserve all local data, retain activation/sync/support/update recovery screens. Mandatory update gate never blocks updater.
- Test oldest supported Android and actual display models, low-memory hardware, power loss/reboot, time rollback, offline expiry, trial expiry, copied app data, key invalidation, package installer, update signature.

## 14. Decision precedence
Revision 3 Policy A/B, interval-plus-grace deadline, optional no-sync mode, automatic identity matching/recovery, identity-conflict rejection, rigid role templates, separate Android status/notification/update endpoints, hashed/HMAC/encrypted activation-code storage, and fixed warning offsets treated as mandatory are superseded. Revision 4 above is normative. Confirmed defaults: offline grace 30 days; start first activation; max_devices 1; timezone Africa/Cairo. Other intervals/offsets are configurable examples unless explicitly stated as defaults.
