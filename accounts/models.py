from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.utils import timezone as timezone_module
from django.utils.translation import gettext_lazy as _

from accounts.crypto import decrypt_secret, encrypt_secret


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, username, email, password, **extra_fields):
        if not username:
            raise ValueError("The username must be set")
        if not email:
            raise ValueError("The email must be set")
        email = self.normalize_email(email)
        user = self.model(username=username, email=email, **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, username, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        extra_fields.setdefault("account_type", User.AccountType.STAFF)
        return self._create_user(username, email, password, **extra_fields)

    def create_superuser(self, username, email, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("account_type", User.AccountType.ADMIN)
        extra_fields.setdefault("mfa_required", False)
        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")
        return self._create_user(username, email, password, **extra_fields)


class User(AbstractUser):
    class AccountType(models.TextChoices):
        ADMIN = "admin", _("Super Admin")
        STAFF = "staff", _("Staff")
        PARTNER = "partner", _("Partner user")

    email = models.EmailField(unique=True)
    account_type = models.CharField(max_length=16, choices=AccountType.choices, default=AccountType.STAFF)
    partner = models.ForeignKey(
        "partners.Partner",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="portal_users",
    )
    phone = models.CharField(max_length=40, blank=True)
    timezone = models.CharField(max_length=64, default=settings.DEFAULT_USER_TIMEZONE)
    disabled_at = models.DateTimeField(null=True, blank=True)
    must_change_password = models.BooleanField(default=False)
    last_password_change = models.DateTimeField(default=timezone_module.now)
    mfa_enabled = models.BooleanField(default=False)
    mfa_required = models.BooleanField(default=False)
    mfa_secret_encrypted = models.TextField(blank=True)
    mfa_recovery_codes = models.JSONField(default=list, blank=True)
    last_stepup_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_accounts",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    class Meta:
        ordering = ["username"]
        indexes = [
            models.Index(fields=["account_type", "is_active"]),
            models.Index(fields=["partner", "is_active"]),
        ]

    def __str__(self):
        return f"{self.get_full_name() or self.username} <{self.email}>"

    @property
    def is_platform_admin(self) -> bool:
        return self.account_type == self.AccountType.ADMIN

    @property
    def is_partner_user(self) -> bool:
        return self.account_type == self.AccountType.PARTNER

    @property
    def is_disabled(self) -> bool:
        return bool(self.disabled_at) or not self.is_active

    def has_perm_code(self, code: str) -> bool:
        if self.is_platform_admin or self.is_superuser:
            return True
        if self.is_disabled:
            return False
        return self.granted_permissions.filter(permission__code=code).exists()

    def has_any_perm(self, *codes: str) -> bool:
        if self.is_platform_admin or self.is_superuser:
            return True
        if self.is_disabled:
            return False
        return self.granted_permissions.filter(permission__code__in=codes).exists()

    def permission_codes(self) -> set[str]:
        if self.is_platform_admin or self.is_superuser:
            return set(Permission.objects.values_list("code", flat=True))
        return set(self.granted_permissions.values_list("permission__code", flat=True))

    @property
    def partner_scope_ids(self) -> list[int]:
        """Partners an account may see. Empty for staff/admin means all."""
        if self.is_partner_user and self.partner_id:
            return [self.partner_id]
        return list(self.partner_scopes.values_list("partner_id", flat=True))

    @property
    def has_global_scope(self) -> bool:
        return self.is_platform_admin or not self.is_partner_user and not self.partner_scopes.exists()

    def set_mfa_secret(self, secret: str) -> None:
        self.mfa_secret_encrypted = encrypt_secret(secret)

    def get_mfa_secret(self) -> str:
        return decrypt_secret(self.mfa_secret_encrypted) if self.mfa_secret_encrypted else ""

    def generate_recovery_codes(self) -> list[str]:
        codes = [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(10)]
        self.mfa_recovery_codes = [hashlib.sha256(code.encode()).hexdigest() for code in codes]
        return codes

    def consume_recovery_code(self, code: str) -> bool:
        digest = hashlib.sha256(code.strip().lower().encode()).hexdigest()
        if digest in (self.mfa_recovery_codes or []):
            remaining = [item for item in self.mfa_recovery_codes if item != digest]
            self.mfa_recovery_codes = remaining
            self.save(update_fields=["mfa_recovery_codes", "updated_at"])
            return True
        return False

    def touch_stepup(self) -> None:
        self.last_stepup_at = timezone_module.now()
        self.save(update_fields=["last_stepup_at", "updated_at"])

    @property
    def stepup_is_fresh(self) -> bool:
        if not self.last_stepup_at:
            return False
        return (timezone_module.now() - self.last_stepup_at).total_seconds() <= settings.STEP_UP_MAX_AGE_SECONDS


class Permission(models.Model):
    """One granular area.action permission."""

    code = models.CharField(max_length=64, unique=True)
    area = models.CharField(max_length=32)
    action = models.CharField(max_length=32)
    name_en = models.CharField(max_length=120)
    name_ar = models.CharField(max_length=120)
    is_write = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["area", "sort_order", "code"]

    def __str__(self):
        return self.code

    @property
    def name_localized(self) -> str:
        from django.utils.translation import get_language

        return self.name_ar if get_language() == "ar" else self.name_en


class UserPermission(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="granted_permissions")
    permission = models.ForeignKey(Permission, on_delete=models.CASCADE, related_name="user_grants")
    granted_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="permissions_granted"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "permission"], name="uniq_user_permission")]

    def __str__(self):
        return f"{self.user} -> {self.permission}"


class AccountPartnerScope(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="partner_scopes")
    partner = models.ForeignKey("partners.Partner", on_delete=models.CASCADE, related_name="staff_scopes")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "partner"], name="uniq_account_partner_scope")]


class RoleTemplate(models.Model):
    name_en = models.CharField(max_length=120)
    name_ar = models.CharField(max_length=120)
    description_en = models.TextField(blank=True)
    description_ar = models.TextField(blank=True)
    permissions = models.ManyToManyField(Permission, blank=True, related_name="templates")
    is_system = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name_en"]

    def __str__(self):
        return self.name_en


class AdminSession(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="dashboard_sessions")
    session_key = models.CharField(max_length=64, unique=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=400, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_activity = models.DateTimeField(auto_now=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-last_activity"]


class LoginEvent(models.Model):
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="login_events")
    email_attempted = models.CharField(max_length=254, blank=True)
    success = models.BooleanField(default=False)
    reason = models.CharField(max_length=80, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=400, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "-created_at"]), models.Index(fields=["ip_address", "-created_at"])]


class AccountInvitation(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="invitations")
    token_hash = models.CharField(max_length=64, unique=True)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="sent_invitations")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def issue(cls, user: User, created_by: User | None = None) -> tuple["AccountInvitation", str]:
        raw = secrets.token_urlsafe(32)
        invitation = cls.objects.create(
            user=user,
            token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            created_by=created_by,
            expires_at=timezone_module.now() + timedelta(hours=24),
        )
        return invitation, raw

    @property
    def is_valid(self) -> bool:
        return self.used_at is None and self.expires_at > timezone_module.now()


class PasswordResetToken(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="password_resets")
    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def issue(cls, user: User) -> tuple["PasswordResetToken", str]:
        raw = secrets.token_urlsafe(32)
        token = cls.objects.create(
            user=user,
            token_hash=hashlib.sha256(raw.encode()).hexdigest(),
            expires_at=timezone_module.now() + timedelta(hours=2),
        )
        return token, raw

    @property
    def is_valid(self) -> bool:
        return self.used_at is None and self.expires_at > timezone_module.now()
