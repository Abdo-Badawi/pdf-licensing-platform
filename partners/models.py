from __future__ import annotations

import uuid

from django.db import models
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _


class Partner(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", _("Active")
        ARCHIVED = "archived", _("Archived")

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name_en = models.CharField(max_length=200)
    name_ar = models.CharField(max_length=200, blank=True)
    code = models.CharField(max_length=24, unique=True)
    contact_person = models.CharField(max_length=160, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    country = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=120, blank=True)
    address_en = models.CharField(max_length=400, blank=True)
    address_ar = models.CharField(max_length=400, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    notes_en = models.TextField(blank=True)
    notes_ar = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name_en"]
        indexes = [models.Index(fields=["status", "name_en"])]

    def __str__(self):
        return self.name_en

    @property
    def name_localized(self) -> str:
        return self.name_ar if get_language() == "ar" and self.name_ar else self.name_en

    @property
    def notes_localized(self) -> str:
        return self.notes_ar if get_language() == "ar" and self.notes_ar else self.notes_en

    @property
    def address_localized(self) -> str:
        return self.address_ar if get_language() == "ar" and self.address_ar else self.address_en
