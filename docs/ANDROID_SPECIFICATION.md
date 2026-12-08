# PDF Licensing Platform — Android Licensing Client Specification

**Revision 4 | Standalone implementation specification**

Complete for the Android agent. It includes the shared contract, Android requirements, integration requirements, decision log, and authoritative Revision 4 amendments. It does not require the backend document or chat history.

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

# PART B --- ANDROID LICENSING CLIENT

## 13. Architecture and Supported Versions

A dedicated licensing component inside the PDF app, separate from rendering, annotation, and navigation. Suggested modules:

-   `ActivationManager`
-   `DeviceIdentityManager` with the pluggable `DeviceIdentityProvider` interface, `AndroidIdProvider`, and only the providers marked "Yes" in the Selected signals table (2.2); more can be added later
-   `InstallationKeyManager` (key pair creation and signing)
-   `EntitlementVerifier`
-   `LicenseRepository` and `SecureLocalStorage`
-   `TrustedClock`
-   `SyncManager` and `OfflinePolicyManager`
-   `LicenseReminderManager` and `LicenseExpiryManager`
-   `LicenseGate` (central access controller)
-   `NotificationInboxManager`
-   `AppUpdateManager`
-   API client and models

The module exposes a small interface: current access state, whether the PDF workspace may open, safe license information, pending warnings, required-update state, and activation or recovery actions.

### 13.1 Supported Android versions and cryptography

Support every Android version found on the target displays. The minimum API level comes from the Phase 0 report; recommended baseline is Android 6.0 (API 23).

| Item | Rule |
|---|---|
| Entitlement signature verification | Ed25519 through a bundled library on every version |
| Installation key | Android Keystore ECDSA P-256 on API 23+; RSA-2048 Keystore key on API 18 to 22 |
| Fallback | If Keystore generation is unavailable or fails, use a software key encrypted in app-private storage and report `key_protection = software` |
| `ANDROID_ID` | On Android 7.1 and below it is device and user scoped; on 8.0 and above it also depends on the signing key. Never change the app signing key after release. |
| TLS | Validate the production chain on the oldest target version; ship trust anchors through the network security config if needed; never disable verification |

## 14. Activation, Reinstall, and Reset Recovery

### 14.1 Initial state

If there is no valid local entitlement: do not open the PDF workspace; show the activation screen with a code field, clear validation and network errors.

### 14.2 Collecting identity signals

`DeviceIdentityManager` gathers signals through `DeviceIdentityProvider` implementations. **Implement `AndroidIdProvider` and only the providers marked "Yes" in the Selected signals table (2.2).** The following list is the **reference catalog** of possible providers, not a task list: `SerialProvider`, `SystemPropertySerialProvider`, `WidevineProvider`, `EthernetMacProvider`, `WifiMacProvider`, `ManagedProvider` (Device Owner values), `ManualSerialProvider` (typed or QR-scanned), `MarkerProvider`, `PlayServicesProvider`, `KeyAttestationProvider`, and per-manufacturer providers. Do not implement an unmarked provider. A provider that cannot read its signal returns "absent"; it never throws into the activation flow.

**What to collect.** The app fetches `GET /api/v1/identity-config` (cached 24 hours; built-in fallback: `android_id` only) and collects exactly the signal types whose mode is `observe` or `match` **and that this app version implements** (it ignores the others). For each it also learns whether showing a permission prompt is allowed. All values are sent **raw**, together with descriptive metadata (model, manufacturer, brand, board, build fingerprint, Android version, app version, `key_protection`).

**Rules.**

-   Treat `unknown`, empty, and obvious placeholder values as absent (the server also filters them).
-   Permissions (for example `READ_PHONE_STATE` on Android 8 and 9, `WRITE_SETTINGS` for the settings marker, storage access for the marker file) are requested only when the identity configuration allows a prompt. If the user declines, continue without that signal. Activation never fails because an optional signal is missing.
-   If the configuration asks for `manual_serial`, the activation screen shows a serial field with a QR-scan button. The value is sent as a `declared` signal.
-   Plant the markers (`marker_file`, `settings_marker`) after a successful activation, and read them on every activation.
-   Re-send changed signal values in a sync only when a value actually changed.
-   Do not read anything outside the catalog, and do not log signal values.

### 14.3 First activation

1.  Gather identity signals (14.2).
2.  Generate a random `installation_id` and a new installation key pair (13.1).
3.  Request a nonce; sign the proof of possession.
4.  Send code, signals, metadata, installation ID, public key, algorithm and protection, signature, and `device_time_utc` over HTTPS (2.7). If the server answers `CLOCK_INCORRECT`, show the clock-correction screen (23) and let the user retry after fixing date and time.
5.  Receive the signed entitlement and `server_time`.
6.  Verify the Ed25519 signature **and** that `device_key_fp` matches the app's own key.
7.  Store the entitlement, create the trusted-time anchor from `server_time`, and persist atomically.
8.  Enter the PDF workspace only after successful validation, then run a first sync.

### 14.4 Reinstall

The user enters the **same code**. The app gathers the same signals; the backend matches the display (2.2) and recovers the existing binding: same Device ID, same slot, new installation key, fresh entitlement. No new code and no new slot.

### 14.5 Factory reset

-   If a signal in `match` mode that survives factory reset (hardware, managed, or declared, such as serial, Widevine ID, MAC, or a re-entered manual serial) is available, the backend recognizes the display and the user simply enters the same code again, exactly like a reinstall.
-   If only resettable signals are available, the display looks new. The app then shows `DEVICE_LIMIT_REACHED` or a similar message. The user contacts the administrator, who releases the old binding (Policy A) or issues a replacement license (Policy B). The app has no special code path; it activates normally afterwards.

### 14.6 Activation errors

Clear, support-oriented messages (no secrets, no internals) for: invalid code; license expired, suspended, or revoked; device limit reached; device already registered under another license; device blocked; `IDENTITY_CONFLICT` ("This display could not be verified. Contact support." with the diagnostics screen, 23); `RECOVERY_REVIEW_REQUIRED`; network unavailable; server error; `CLOCK_INCORRECT` (display date and time differ from the server by more than the allowed tolerance); invalid entitlement; incompatible API version.

## 15. Local Storage and Entitlement Handling

Store: license ID, binding ID, the **signed entitlement bytes**, the highest accepted `serial`, the trusted-time state (anchor, boot identifier, time checkpoint, `estimated` flag), clock state (`clock_incorrect_since`, `clock_anomaly_since`), reminder milestones already shown for the current cycle, last sync times, cached notifications and update info.

-   Keep the installation private key in Android Keystore where available.
-   Verify the signature and `device_key_fp` **every time** the entitlement is loaded and before access is granted.
-   Never trust a plain local flag like `isLicensed`. Read deadlines and expiry only from the signed entitlement.
-   Track the highest accepted `serial`; reject older entitlements (rollback).
-   **Exclude licensing storage from backups**: `android:allowBackup="false"`, or exclusions in `dataExtractionRules` and `fullBackupContent`, and from device-to-device transfer.
-   Never embed server private keys; embed only public keys with `kid`.

## 16. Synchronization Client

Triggers and frequencies come from 2.8 and may be tuned by the server's `sync_hints`. Each sync is one authenticated call (2.6, 2.7) that returns the effective license state, a new signed entitlement, `server_time`, notifications, update information, and `sync_hints`.

A sync counts as **successful** only if: the server authenticated the installation and confirmed the Active binding; the response contains a valid signed entitlement; the app verified it (including `device_key_fp` and `serial`); and the app persisted the new state and trusted-time anchor. Never reset any timer merely because a connection opened. Report the applied `serial` in the next sync.

Behavior:

-   Use WorkManager for periodic background syncs, plus a foreground in-app timer (2.8), because background jobs can be restricted or delayed on displays. Background scheduling is never the authority for access.
-   Distinguish network failure from an authoritative server denial. Retry transient failures with exponential backoff and jitter; keep using the current entitlement until its real deadline.
-   Send `device_time_utc` in **every** sync (the server runs the clock check, 2.4), plus the `clock_anomaly` flag, and changed identity signals only when a value changed.
-   Read `clock_check` from the response: `incorrect` starts the clock-correction lock (22); `ok` clears it.
-   Send the sync `trigger` and the last few **local failures** (time and reason, for example no network, TLS error, invalid response), so the dashboard's Sync history shows problems the server never saw. Keep these records in local storage until a sync reports them.
-   After a power-off or reboot, start a sync as soon as the network is up (22).
-   Apply server instructions: lock reasons, `BINDING_RELEASED`, `INVALID_CREDENTIAL`, update requirements.

## 17. Reminders and Countdown

All times come from the signed `enforcement_deadline` / `expires_at` and the trusted clock (22).

-   "Day N after the last sync" means N × 24 hours elapsed, not calendar days. The lock instant is exactly the signed deadline, not "the start of day 30".
-   Default policy: sync reminders at 3, 2, 1 days before the deadline (day 27, 28, 29 of a 30-day interval); expiry reminders at 7, 3, 2, 1 days before `expires_at`. Offsets come from the server.
-   Milestones that would fall before the start of the current cycle are dropped (short intervals).
-   If several milestones were missed, show only the **most recent** one.
-   Each milestone dialog is shown once per cycle. After dismissal a small **persistent banner** with the remaining time stays visible inside the reminder window, so a warning cannot be hidden permanently.
-   Never re-show a reminder on redraw or navigation. A successful sync starts a new cycle and clears obsolete reminders.
-   A lifetime license has no expiry reminders but may have sync reminders. Policy B has no sync reminders.
-   Reminders never delete or restrict user data.

## 18. Full-Application Lock

The whole app locks on: `LICENSE_EXPIRED`, `LICENSE_SUSPENDED`, `LICENSE_REVOKED`, `DEVICE_BINDING_INVALID`, `SYNC_DEADLINE_EXCEEDED`, `ENTITLEMENT_INVALID`, `MANDATORY_UPDATE_REQUIRED`, `CLOCK_INCORRECT` (server-verified wrong display clock), and `CLOCK_ANOMALY` (offline anomaly not resolved within `anomaly_grace_s`).

**The lock is immediate at the exact instant**, even in the middle of a document, after the warnings in 17 and 19. At that instant:

1.  Autosave the open document and annotations locally.
2.  Close the workspace and show the lock screen with the reason and a "connect and retry" action.
3.  Keep all local documents and annotations; delete nothing.

Implementation:

-   Schedule an in-app timer for the exact deadline based on trusted time (displays can stay in the foreground for weeks). Re-check on every resume, on system time or timezone changes, on connectivity change, and before every entry path.
-   Enforce centrally in `LicenseGate`: deep links, activity restoration, background-to-foreground transitions, and document opening all pass through it. Do not rely on hiding buttons.
-   Lock screen content: the specific reason, retry sync, network help, renewal or support guidance, update recovery help, and the diagnostics screen.

## 19. Expiration

Expiry is independent of the sync deadline. The app computes it from the signed `expires_at` and trusted time, and enforces it offline: a device that cannot reach the server still locks at expiry. A sync that delivers an extension replaces the signed expiry and clears obsolete reminders.

## 20. Notifications

An inbox with title, body, type, priority, date, and read state. Store locally so notifications stay visible; acknowledge `received` and `read`; respect expiry and targeting; do not re-alert the same notification; apply the retention policy. Notifications arrive at sync. Do not promise immediate delivery while offline.

## 21. Application Updates

### 21.1 Flow

During sync the app learns about the latest release (2.9). It shows release notes and whether the update is optional or mandatory, downloads the APK in the background, verifies it, and installs according to 21.3. It never installs from a notification or an arbitrary URL.

### 21.2 Verification

Before installing: compare SHA-256 with the expected checksum; verify the APK signing certificate matches the expected release identity (through `PackageManager` signing-info APIs suited to the Android version); reject on any mismatch and report it.

### 21.3 Install modes

1.  **Standard (works everywhere):** hand the APK to the system package installer through a `FileProvider`. Needs `REQUEST_INSTALL_PACKAGES` and the "install unknown apps" approval for the app (per-app on Android 8+, global setting before). The user taps confirm once.
2.  **No-prompt updates on newer Android:** from Android 12, an installer app may update apps it installed itself without a confirmation prompt when platform conditions are met (use a `PackageInstaller` session with `setRequireUserAction(USER_ACTION_NOT_REQUIRED)`). Eligibility depends on the version and on which app originally installed the PDF app, so **verify on the real displays in Phase 0** and fall back to standard mode.
3.  **Silent install on managed displays:** if the app is provisioned as **Device Owner** (set up at factory-reset provisioning, optional), it can install and update silently and can also read the hardware serial. Where a manufacturer exposes a silent-install API, wrap it in a provider after Phase 0.

**Timing:** do not interrupt an active session. Offer "Install now" or "Later", or install inside a configured quiet window (default 02:00 to 05:00 device local time) when the platform allows it. For a mandatory release, show a strong reminder before `mandatory_after`; at that instant versions below the minimum lock with `MANDATORY_UPDATE_REQUIRED`.

**Recovery when installation is blocked:** the lock screen explains how to enable the install permission, offers retry, and documents a manual route (USB or file install) for administrators.

After relaunch, re-check the version and clear the update state.

## 22. Trusted Time and Clock Verification (client implementation of 2.4)

State persisted: `anchor_server_time`, `anchor_elapsed_realtime`, boot identifier, `checkpoint = (trusted_time, wall_clock, boot identifier)`, `estimated` flag, `clock_incorrect_since`, `clock_anomaly_since`, and the signed `clock_policy` from the entitlement.

**Trusted time**

-   **Boot identifier:** `Settings.Global.BOOT_COUNT` (API 24+); on older versions a counter incremented by a `BOOT_COMPLETED` receiver, and a decrease in `elapsedRealtime` also means a reboot.
-   **Same boot:** `trusted_now = anchor_server_time + (elapsedRealtime - anchor_elapsed_realtime)`. Ignore the wall clock.
-   **Checkpoint:** write `(trusted_time, wall_clock)` after every sync, every 5 minutes while running, on pause and stop, and on `ACTION_SHUTDOWN` (best effort). Use an atomic write (write a temporary file, then rename) so a power cut cannot corrupt it.
-   **After a power-off, power cut, or reboot** (the display is not on all day):
    1.  Start a sync as soon as the network is up (trigger `after_boot`, ignoring the minimum age; retry hourly while the time is `estimated`).
    2.  Until a sync succeeds: if `wall_now >= checkpoint.wall_clock`, `trusted_now = checkpoint.trusted_time + (wall_now - checkpoint.wall_clock)`, create a new anchor from it and set `estimated = true`. Only the difference between two clock readings is used, so the time the display was off is counted and a constant clock error cancels out.
    3.  If `wall_now < checkpoint.wall_clock` (RTC reset or moved back): `trusted_now = checkpoint.trusted_time`, set `clock_anomaly`.
-   Trusted time never moves backward except through a server sync.
-   **Sync or activation:** replace anchor and checkpoint with `server_time`; clear `estimated`.
-   All deadlines and the expiry come from the signed entitlement and are compared with `trusted_now`. The license is an absolute date; running hours are irrelevant.

**Server-verified clock check (every activation and sync)**

-   Send `device_time_utc = System.currentTimeMillis()` as a UTC instant. The display's time-zone setting does not matter for this value.
-   `clock_check.status = incorrect` at activation: stop, show the clock-correction screen, no binding exists.
-   `clock_check.status = incorrect` at sync: set `clock_incorrect_since`. If `clock_fix_grace_s` is 0 (default), lock **immediately** with `CLOCK_INCORRECT`, even mid-document (autosave first, nothing deleted). If the grace is greater than 0, show a banner and lock when it elapses.
-   The lock clears only when a later sync returns `status = ok`. The clock-correction screen shows the current server time in the display's local time zone (so the user knows what to set), the measured difference, a button that opens Date and Time settings (`Settings.ACTION_DATE_SETTINGS`), and a **Check again** button that runs a sync.
-   Use the tolerance, grace, and policy carried in the signed entitlement; they can differ per license and change at the next sync.

**Offline anomalies**

-   After a power-off the wall clock is below the checkpoint's wall clock by more than 5 minutes, or during a session the wall clock diverges from the monotonic estimate by more than 5 minutes: set `clock_anomaly` and `clock_anomaly_since`, show a banner ("The display's date looks wrong. Connect to the Internet or correct the date"), and report it at the next sync.
-   Clear the anomaly when a sync succeeds or the wall clock is back at or above the checkpoint's wall clock.
-   If the anomaly lasts longer than `anomaly_grace_s` of trusted runtime (default 48 hours), lock with `CLOCK_ANOMALY` until it is cleared.
-   Re-evaluate on `ACTION_TIME_CHANGED`, `ACTION_TIMEZONE_CHANGED`, resume, and connectivity change.
-   If trusted time reaches a deadline or expiry, lock; a successful sync can restore access.
-   Do not claim protection against rooted devices or firmware tampering.

## 23. User Interface

1.  **Activation screen:** code input, an optional serial field with QR scan when the identity configuration asks for a manual serial, Activate, connection status, clear errors; loading state; duplicate requests prevented.
2.  **Activation success:** safe license information, continue to the PDF app.
3.  **License status screen:** status, type, expiry or Lifetime, last successful sync, **next required sync deadline** (Policy A), Sync now.
4.  **Reminders:** dialog once per milestone plus the persistent banner (17); expiry reminder with renewal or support guidance.
5.  **Locked screen:** specific reason, retry sync, network help, renewal or support path, update recovery help.
6.  **Notification inbox:** list, detail, read or unread.
7.  **Update screen:** version, notes, optional or mandatory, download and install progress, Install now or Later.
8.  **Network or server error state:** say whether the current entitlement still permits access; offer retry; do not lock before the valid deadline because of a transient failure.
9.  **Clock-correction screen** (`CLOCK_INCORRECT`): explanation, the current server time in the display's local time zone, the measured difference, **Open Date and Time settings**, **Check again**, and a note that a wrong time zone is fine but a wrong hour or date is not.
10. **Diagnostics screen** (reachable from the status and lock screens, with a copy button): Device ID, binding ID, installation ID, app version, API version, `android_id`, `hardware_serial` (if available), `widevine_id` (if available), key protection, last successful sync, trusted-time state, last clock check result and skew, clock anomaly flag, and the current lock reason. Support uses it to match a display to its dashboard record.

## 24. Android Build Plan and Acceptance Tests

### 24.1 Order of work

1.  **Phase 0** (1.3) on the real displays. Fix minimum API level, enabled signals, key strategy, update modes.
2.  `DeviceIdentityManager`, the provider interface, `AndroidIdProvider`, and the providers selected in 2.2 (the Phase 0 test app implements all catalog providers separately); `InstallationKeyManager`; Ed25519 verification library integrated and tested on the oldest target.
3.  Activation UI, activation and recovery flows, entitlement verification, secure storage with backup exclusion.
4.  `TrustedClock` with the anchor-plus-checkpoint model; `OfflinePolicyManager`; reminders; the exact-instant lock with autosave.
5.  `SyncManager` with all triggers and `sync_hints`; notification inbox.
6.  Update client (all install modes available on the target versions); diagnostics screen.
7.  Integration into the PDF app: `LicenseGate` on every entry path, preservation of documents during lock, startup, resume, reboot, and offline behavior.
8.  End-to-end testing against the backend: emulator and real displays, network loss and restoration, edits while offline, every lock and recovery path, APK upgrade and signature behavior, date and time changes, reboots, concurrent activations.

### 24.2 Acceptance tests

-   Invalid code never opens the workspace; a valid code activates and binds a new display.
-   Reinstall with the same code recovers the binding (same Device ID, no new slot, new key, audit record).
-   Factory reset: with a surviving hardware signal the display recovers with the same code; with `android_id` only it needs the administrator (release or replacement license).
-   A different display is a new Device and respects the limit.
-   The real displays pass the Phase 0 `ANDROID_ID` stability and uniqueness tests with the production signing identity.
-   An entitlement or app data copied to another display fails verification (`device_key_fp`); a restored backup cannot bring back an older entitlement.
-   The app works offline within policy; Policy A shows reminders at day 27, 28, 29 (only the latest if several were missed) and locks at the deadline instant, including while a document is open, with autosave and no data loss.
-   Policy B never locks because of offline time alone, still syncs when online, and expiry locks offline.
-   Activation with a display clock off by more than the tolerance is refused (`CLOCK_INCORRECT`) with the correction screen; it succeeds after the user fixes date and time.
-   A sync with a display clock off by more than the license's tolerance locks the app immediately (grace 0), keeps documents, and unlocks only after the user corrects the clock and **Check again** returns `ok`. A wrong time zone with a correct instant causes no lock.
-   Changing the tolerance on the server (per license) changes the outcome at the next sync.
-   Setting the clock backward offline cannot extend the license. After a power-off or reboot with a correct RTC, the off-time is counted through the checkpoint difference; with a reset RTC the time does not move backward, the anomaly banner shows, and the app locks with `CLOCK_ANOMALY` only after `anomaly_grace_s`; correcting the date or syncing clears it.
-   Power cycles: repeated power-offs (including power cuts during a checkpoint write) never corrupt state, never move trusted time backward, and trigger an immediate sync as soon as the network is up; a successful sync restores exact time.
-   The app collects exactly the signals listed by `GET /api/v1/identity-config`; changing a signal's mode on the server changes what the app collects after the cache expires; permission prompts appear only when allowed; a declined permission does not block activation.
-   The sync `trigger` and local failure records appear in the dashboard's Sync history.
-   Expiry on an absolute date (for example the end of 1/8/2027 Cairo time) is enforced offline, independent of how many hours the display was used.
-   Sync triggers fire as in 2.8 (launch, foreground, connectivity regained, periodic, inside reminder window, manual) and a successful sync renews the deadline.
-   Extension, suspension, and revocation made on the server are applied at the next successful sync.
-   Notifications sent while offline appear after reconnection; later-activated displays receive unexpired customer-level messages.
-   Updates: checksum and certificate verified; standard, no-prompt (where eligible), and Device Owner modes work as available; quiet window and `mandatory_after` behave as specified; the blocked-installation recovery path works.
-   Transient server errors never lock a valid display early.
-   The app works on the oldest supported Android version, including TLS validation and signature verification.
-   The diagnostics screen shows the values the dashboard has for the same display.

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
