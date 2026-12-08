from __future__ import annotations

import uuid

from django.db import models


class ChallengeNonce(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    installation_id = models.UUIDField(db_index=True)
    public_key = models.TextField()
    algorithm = models.CharField(max_length=24)
    key_protection = models.CharField(max_length=24)
    nonce = models.CharField(max_length=64)
    nonce_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField(db_index=True)
    consumed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    source_ip = models.GenericIPAddressField(null=True, blank=True)


class IdempotencyRecord(models.Model):
    scope = models.CharField(max_length=40)
    key = models.CharField(max_length=80)
    request_hash = models.CharField(max_length=64, blank=True)
    response_status = models.PositiveIntegerField()
    response_body = models.JSONField()
    activation = models.ForeignKey(
        "licenses.Activation", null=True, blank=True, on_delete=models.SET_NULL, related_name="idempotency_records"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["scope", "key"], name="uniq_idempotency_scope_key")]
        indexes = [models.Index(fields=["scope", "key"])]


class SyncEvent(models.Model):
    id = models.BigAutoField(primary_key=True)
    activation = models.ForeignKey("licenses.Activation", on_delete=models.CASCADE, related_name="sync_events")
    installation_id = models.UUIDField()
    request_id = models.CharField(max_length=80, db_index=True)
    received_at = models.DateTimeField(auto_now_add=True)
    device_time_utc = models.DateTimeField(null=True, blank=True)
    server_time = models.DateTimeField(null=True, blank=True)
    clock_anomaly = models.BooleanField(default=False)
    result = models.CharField(max_length=16)
    error_code = models.CharField(max_length=48, blank=True)
    issued_serial = models.PositiveBigIntegerField(null=True, blank=True)
    offline_enforcement_deadline = models.DateTimeField(null=True, blank=True)
    last_applied_serial = models.PositiveBigIntegerField(default=0)
    trigger = models.CharField(max_length=24, blank=True)
    app_version_name = models.CharField(max_length=40, blank=True)
    app_version_code = models.PositiveIntegerField(null=True, blank=True)
    api_version = models.CharField(max_length=10, blank=True)
    source_ip = models.GenericIPAddressField(null=True, blank=True)
    processing_ms = models.PositiveIntegerField(default=0)
    notifications_delivered = models.PositiveIntegerField(default=0)
    update_offered = models.BooleanField(default=False)
    failures_reported = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-received_at"]
        indexes = [
            models.Index(fields=["activation", "-received_at"]),
            models.Index(fields=["result", "received_at"]),
        ]


class ActivationAttempt(models.Model):
    id = models.BigAutoField(primary_key=True)
    received_at = models.DateTimeField(auto_now_add=True)
    request_id = models.CharField(max_length=80, blank=True)
    code_hint = models.CharField(max_length=40, blank=True)
    license = models.ForeignKey(
        "licenses.License", null=True, blank=True, on_delete=models.SET_NULL, related_name="activation_attempts"
    )
    result_code = models.CharField(max_length=48)
    activation = models.ForeignKey(
        "licenses.Activation", null=True, blank=True, on_delete=models.SET_NULL, related_name="activation_attempts"
    )
    source_ip = models.GenericIPAddressField(null=True, blank=True)
    app_version_name = models.CharField(max_length=40, blank=True)
    app_version_code = models.PositiveIntegerField(null=True, blank=True)
    identity_signal_count = models.PositiveIntegerField(default=0)
    action = models.CharField(max_length=24, blank=True)

    class Meta:
        ordering = ["-received_at"]
        indexes = [models.Index(fields=["license", "-received_at"]), models.Index(fields=["source_ip", "-received_at"])]
