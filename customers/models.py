from __future__ import annotations

import uuid

from django.db import models
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _


class Customer(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", _("Active")
        ARCHIVED = "archived", _("Archived")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    partner = models.ForeignKey(
        "partners.Partner",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="customers",
    )
    name_en = models.CharField(max_length=200)
    name_ar = models.CharField(max_length=200, blank=True)
    company_en = models.CharField(max_length=200, blank=True)
    company_ar = models.CharField(max_length=200, blank=True)
    contact_person = models.CharField(max_length=160, blank=True)
    phone = models.CharField(max_length=40, db_index=True)
    email = models.EmailField(blank=True)
    country = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=120, blank=True)
    address_en = models.CharField(max_length=400, blank=True)
    address_ar = models.CharField(max_length=400, blank=True)
    notes_en = models.TextField(blank=True)
    notes_ar = models.TextField(blank=True)
    tags = models.CharField(max_length=400, blank=True, help_text="Comma-separated tags")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name_en"]
        indexes = [
            models.Index(fields=["partner", "status"]),
            models.Index(fields=["phone"]),
            models.Index(fields=["name_en"]),
        ]

    def __str__(self):
        return self.name_en

    @property
    def name_localized(self) -> str:
        return self.name_ar if get_language() == "ar" and self.name_ar else self.name_en

    @property
    def company_localized(self) -> str:
        return self.company_ar if get_language() == "ar" and self.company_ar else self.company_en

    @property
    def notes_localized(self) -> str:
        return self.notes_ar if get_language() == "ar" and self.notes_ar else self.notes_en

    @property
    def tag_list(self) -> list[str]:
        return [tag.strip() for tag in self.tags.split(",") if tag.strip()]

    @property
    def active_license_count(self) -> int:
        return self.licenses.filter(status="active").count()

    @property
    def active_device_count(self) -> int:
        from licenses.models import Activation

        return Activation.objects.filter(
            license__customer=self, status=Activation.Status.ACTIVE
        ).count()
