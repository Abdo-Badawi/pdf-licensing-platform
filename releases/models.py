from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _


def apk_upload_path(instance: "AppRelease", filename: str) -> str:
    return f"apks/{instance.version_code}/{filename}"


class AppRelease(models.Model):
    class Policy(models.TextChoices):
        OPTIONAL = "optional", _("Optional")
        MANDATORY = "mandatory", _("Mandatory")

    class Status(models.TextChoices):
        DRAFT = "draft", _("Draft")
        PUBLISHED = "published", _("Published")
        WITHDRAWN = "withdrawn", _("Withdrawn")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version_name = models.CharField(max_length=40)
    version_code = models.PositiveIntegerField(unique=True)
    apk_file = models.FileField(upload_to=apk_upload_path, max_length=300)
    size_bytes = models.PositiveBigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True)
    signing_certificate_sha256 = models.CharField(max_length=64, blank=True)
    release_notes_en = models.TextField(blank=True)
    release_notes_ar = models.TextField(blank=True)
    policy = models.CharField(max_length=16, choices=Policy.choices, default=Policy.OPTIONAL)
    min_supported_version_code = models.PositiveIntegerField(default=0)
    mandatory_after = models.DateTimeField(null=True, blank=True)
    install_mode_hint = models.CharField(max_length=32, default="user_prompt")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="releases_uploaded"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-version_code"]
        indexes = [models.Index(fields=["status", "-version_code"])]

    def __str__(self):
        return f"{self.version_name} ({self.version_code})"

    @property
    def notes_localized(self) -> str:
        return self.release_notes_ar if get_language() == "ar" and self.release_notes_ar else self.release_notes_en

    @property
    def is_mandatory_now(self) -> bool:
        return (
            self.policy == self.Policy.MANDATORY
            and self.mandatory_after is not None
            and self.mandatory_after <= timezone.now()
        )

    @property
    def download_filename(self) -> str:
        return f"pdf-licensing-{self.version_name}.apk"
