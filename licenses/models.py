from __future__ import annotations

import secrets
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 20


def generate_activation_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return "-".join(raw[index : index + 4] for index in range(0, CODE_LENGTH, 4))


def normalize_activation_code(code: str) -> str:
    return "".join(character for character in (code or "").upper() if character.isalnum())


class License(models.Model):
    class Type(models.TextChoices):
        LIFETIME = "lifetime", _("Lifetime")
        MONTHLY = "monthly", _("Monthly")
        YEARLY = "yearly", _("Yearly")
        CUSTOM = "custom", _("Custom")

    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        ACTIVE = "active", _("Active")
        SUSPENDED = "suspended", _("Suspended")
        REVOKED = "revoked", _("Revoked")
        EXPIRED = "expired", _("Expired")

    class StartPolicy(models.TextChoices):
        FIRST_ACTIVATION = "first_activation", _("At first successful activation")
        EXPLICIT = "explicit", _("At an explicit date")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name_en = models.CharField(max_length=200)
    name_ar = models.CharField(max_length=200, blank=True)
    activation_code = models.CharField(max_length=40, unique=True)
    activation_code_normalized = models.CharField(max_length=40, unique=True, db_index=True)
    customer = models.ForeignKey("customers.Customer", on_delete=models.PROTECT, related_name="licenses")
    license_type = models.CharField(max_length=16, choices=Type.choices)
    duration_days = models.PositiveIntegerField(null=True, blank=True)
    explicit_expires_on = models.DateField(null=True, blank=True)
    start_policy = models.CharField(
        max_length=24, choices=StartPolicy.choices, default=StartPolicy.FIRST_ACTIVATION
    )
    starts_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True, help_text="Absolute UTC instant, null for lifetime")
    expiry_timezone = models.CharField(max_length=64, default=settings.DEFAULT_EXPIRY_TIMEZONE)
    max_devices = models.PositiveIntegerField(default=settings.DEFAULT_MAX_DEVICES)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    sync_interval_seconds = models.PositiveIntegerField(default=settings.DEFAULT_SYNC_INTERVAL_SECONDS)
    offline_grace_seconds = models.PositiveIntegerField(default=settings.DEFAULT_OFFLINE_GRACE_SECONDS)
    sync_warning_offsets_seconds = models.JSONField(default=list, blank=True)
    expiry_warning_offsets_seconds = models.JSONField(default=list, blank=True)
    policy_version = models.PositiveIntegerField(default=1)
    notes_en = models.TextField(blank=True)
    notes_ar = models.TextField(blank=True)
    external_order_id = models.CharField(max_length=120, blank=True)
    replaces_license = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="replacement_licenses"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="licenses_created"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["customer", "status"]),
            models.Index(fields=["status", "expires_at"]),
            models.Index(fields=["activation_code_normalized"]),
        ]

    def __str__(self):
        return self.name_en

    def save(self, *args, **kwargs):
        if not self.activation_code:
            self.activation_code = generate_activation_code()
        self.activation_code_normalized = normalize_activation_code(self.activation_code)
        if not self.sync_warning_offsets_seconds:
            self.sync_warning_offsets_seconds = list(settings.DEFAULT_SYNC_WARNING_OFFSETS)
        if not self.expiry_warning_offsets_seconds:
            self.expiry_warning_offsets_seconds = list(settings.DEFAULT_EXPIRY_WARNING_OFFSETS)
        super().save(*args, **kwargs)

    @property
    def name_localized(self) -> str:
        return self.name_ar if get_language() == "ar" and self.name_ar else self.name_en

    @property
    def notes_localized(self) -> str:
        return self.notes_ar if get_language() == "ar" and self.notes_ar else self.notes_en

    @property
    def active_activation_count(self) -> int:
        return self.activations.filter(status=Activation.Status.ACTIVE).count()

    @property
    def is_lifetime(self) -> bool:
        return self.expires_at is None

    @property
    def is_expired(self) -> bool:
        return self.expires_at is not None and self.expires_at <= timezone.now()

    @property
    def effective_status(self) -> str:
        if self.status in {self.Status.REVOKED, self.Status.SUSPENDED}:
            return self.status
        if self.is_expired:
            return self.Status.EXPIRED
        return self.status

    @property
    def is_usable(self) -> bool:
        return self.effective_status in {self.Status.PENDING, self.Status.ACTIVE}

    @property
    def is_over_limit(self) -> bool:
        return self.active_activation_count > self.max_devices

    @property
    def slots_remaining(self) -> int:
        return max(self.max_devices - self.active_activation_count, 0)


class Activation(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", _("Active")
        RELEASED = "released", _("Released")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    license = models.ForeignKey(License, on_delete=models.PROTECT, related_name="activations")
    installation_id = models.UUIDField()
    public_key = models.TextField()
    algorithm = models.CharField(max_length=24)
    key_protection = models.CharField(max_length=24)
    device_key_fp = models.CharField(max_length=64, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    is_blocked = models.BooleanField(default=False)
    display_name = models.CharField(max_length=200, blank=True)
    manufacturer = models.CharField(max_length=120, blank=True)
    model = models.CharField(max_length=120, blank=True)
    product = models.CharField(max_length=120, blank=True)
    android_release = models.CharField(max_length=40, blank=True)
    android_sdk = models.PositiveIntegerField(null=True, blank=True)
    build_fingerprint = models.CharField(max_length=300, blank=True)
    app_version_name = models.CharField(max_length=40, blank=True)
    app_version_code = models.PositiveIntegerField(null=True, blank=True)
    install_metadata = models.JSONField(default=dict, blank=True)
    identity_signals = models.JSONField(default=list, blank=True)
    activated_at = models.DateTimeField(default=timezone.now)
    released_at = models.DateTimeField(null=True, blank=True)
    release_reason = models.CharField(max_length=200, blank=True)
    released_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="activations_released",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_issued_serial = models.PositiveBigIntegerField(default=0)
    last_offline_deadline = models.DateTimeField(null=True, blank=True)
    last_applied_serial = models.PositiveBigIntegerField(default=0)
    last_seen_ip = models.GenericIPAddressField(null=True, blank=True)
    clock_anomaly = models.BooleanField(default=False)
    last_device_time = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-activated_at"]
        indexes = [
            models.Index(fields=["license", "status"]),
            models.Index(fields=["installation_id"]),
            models.Index(fields=["status", "last_sync_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["license", "installation_id"],
                condition=models.Q(status="active"),
                name="uniq_active_activation_per_license_installation",
            )
        ]

    def __str__(self):
        return f"{self.display_name or self.installation_id} / {self.license.name_en}"

    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE

    @property
    def customer(self):
        return self.license.customer

    @property
    def partner(self):
        return self.license.customer.partner

    @property
    def current_key(self):
        return self.installation_keys.filter(is_current=True).first()

    @property
    def binding_state_label(self) -> str:
        if self.is_blocked:
            return "blocked"
        return self.status


class InstallationKey(models.Model):
    activation = models.ForeignKey(Activation, on_delete=models.CASCADE, related_name="installation_keys")
    public_key = models.TextField()
    algorithm = models.CharField(max_length=24)
    key_protection = models.CharField(max_length=24)
    device_key_fp = models.CharField(max_length=64, db_index=True)
    is_current = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    replaced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.activation_id} {self.device_key_fp[:12]}"


class EntitlementIssuance(models.Model):
    activation = models.ForeignKey(Activation, on_delete=models.CASCADE, related_name="entitlements")
    serial = models.PositiveBigIntegerField()
    kid = models.CharField(max_length=40)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField(null=True, blank=True)
    offline_enforcement_deadline = models.DateTimeField(null=True, blank=True)
    policy_version = models.PositiveIntegerField(default=1)
    reason = models.CharField(max_length=24, default="sync")
    payload = models.JSONField()
    signature = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-serial"]
        constraints = [
            models.UniqueConstraint(fields=["activation", "serial"], name="uniq_entitlement_serial_per_activation")
        ]


class ReactivationRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        APPROVED = "approved", _("Approved")
        REJECTED = "rejected", _("Rejected")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    license = models.ForeignKey(License, on_delete=models.PROTECT, related_name="reactivation_requests")
    old_activation = models.ForeignKey(
        Activation,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reactivation_requests_as_old",
    )
    requested_installation_id = models.UUIDField()
    requested_data = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    requested_at = models.DateTimeField(auto_now_add=True)
    source_ip = models.GenericIPAddressField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reactivation_requests_reviewed",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_notes = models.TextField(blank=True)
    resulting_activation = models.ForeignKey(
        Activation,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reactivation_requests_resulting",
    )

    class Meta:
        ordering = ["-requested_at"]
        indexes = [models.Index(fields=["license", "status"])]
        constraints = [
            models.UniqueConstraint(
                fields=["license", "requested_installation_id"],
                condition=models.Q(status="pending"),
                name="uniq_pending_reactivation_per_installation",
            )
        ]

    def __str__(self):
        return f"Reactivation {self.id} for {self.license.name_en}"
