from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _


class Notification(models.Model):
    class Audience(models.TextChoices):
        ALL_CUSTOMERS = "all_customers", _("All customers")
        CUSTOMERS = "customers", _("Selected customers")
        PARTNER = "partner", _("A partner's customers")
        ALL_ACTIVATIONS = "all_activations", _("All activations")
        ACTIVATIONS = "activations", _("Selected activations")
        PARTNER_ACTIVATIONS = "partner_activations", _("All screens of a partner")

    class Type(models.TextChoices):
        ANNOUNCEMENT = "announcement", _("Announcement")
        MAINTENANCE = "maintenance", _("Maintenance")
        IMPORTANT_UPDATE = "important_update", _("Important update")
        SUBSCRIPTION = "subscription_reminder", _("Subscription reminder")
        LICENSE_STATUS = "license_status", _("License status")
        CUSTOM = "custom", _("Custom")

    class Priority(models.TextChoices):
        LOW = "low", _("Low")
        NORMAL = "normal", _("Normal")
        HIGH = "high", _("High")
        URGENT = "urgent", _("Urgent")

    class Status(models.TextChoices):
        DRAFT = "draft", _("Draft")
        SCHEDULED = "scheduled", _("Scheduled")
        PUBLISHED = "published", _("Published")
        CANCELLED = "cancelled", _("Cancelled")
        EXPIRED = "expired", _("Expired")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title_en = models.CharField(max_length=200)
    title_ar = models.CharField(max_length=200, blank=True)
    body_en = models.TextField()
    body_ar = models.TextField(blank=True)
    notification_type = models.CharField(max_length=32, choices=Type.choices, default=Type.ANNOUNCEMENT)
    priority = models.CharField(max_length=16, choices=Priority.choices, default=Priority.NORMAL)
    audience = models.CharField(max_length=32, choices=Audience.choices, default=Audience.ALL_CUSTOMERS)
    audience_ids = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    publish_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="notifications_created"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["status", "publish_at"]), models.Index(fields=["expires_at"])]

    def __str__(self):
        return self.title_en

    @property
    def title_localized(self) -> str:
        return self.title_ar if get_language() == "ar" and self.title_ar else self.title_en

    @property
    def body_localized(self) -> str:
        return self.body_ar if get_language() == "ar" and self.body_ar else self.body_en

    @property
    def is_visible(self) -> bool:
        now = timezone.now()
        return (
            self.status == self.Status.PUBLISHED
            and self.publish_at <= now
            and (self.expires_at is None or self.expires_at > now)
        )


class NotificationRecipient(models.Model):
    notification = models.ForeignKey(Notification, on_delete=models.CASCADE, related_name="recipients")
    activation = models.ForeignKey(
        "licenses.Activation", on_delete=models.CASCADE, related_name="notification_recipients"
    )
    delivered_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["notification", "activation"], name="uniq_notification_activation")
        ]
        indexes = [models.Index(fields=["activation", "read_at"])]

    def __str__(self):
        return f"{self.notification_id} -> {self.activation_id}"


class NotificationDeliveryEvent(models.Model):
    notification = models.ForeignKey(Notification, on_delete=models.CASCADE, related_name="delivery_events")
    activation = models.ForeignKey("licenses.Activation", on_delete=models.CASCADE, related_name="notification_events")
    event = models.CharField(max_length=20)
    created_at = models.DateTimeField(auto_now_add=True)
    metadata = models.JSONField(default=dict, blank=True)
