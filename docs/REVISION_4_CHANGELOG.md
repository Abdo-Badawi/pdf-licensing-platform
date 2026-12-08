# Revision 4 Change Log

- Split into two standalone specifications, each containing the shared contract and component requirements.
- Replaced Policy A/B with one offline policy: independent sync interval and offline grace; 30-day default grace.
- Removed automatic physical-device identity matching/recovery. Signals are collected for manual review only.
- Replaced automatic reset recovery with pending manual reactivation; only Admin/authorized Staff approval releases the old activation.
- Separated installation-key anti-copy binding from physical identity and activation slots.
- Confirmed retrievable plain-text activation codes with separate view/copy/export permissions and audit controls; no hashing/HMAC/encryption substitute.
- Replaced rigid role bundles with arbitrary granular permissions and server-enforced Partner scoping.
- Defined three Android business operations: challenge, activation/reactivation, unified sync. Notifications and updates are delivered through sync.
- Clarified license types, trial as Custom, calendar expiry, configurable warnings, and offline enforcement.
- Set v1 stack to Django/DRF/PostgreSQL/server-rendered dashboard/Nginx/Gunicorn without mandatory Redis/Celery/React.
- Added transaction, idempotency, acceptance-test, update, notification, anti-rollback, and deployment requirements.

Revision 3 text is background only. The Revision 4 normative section in both deliverables overrides conflicts.
