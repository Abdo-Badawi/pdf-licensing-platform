from __future__ import annotations

import json

from django import forms
from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from accounts.models import Permission, User
from customers.models import Customer
from licenses.models import Activation, License, ReactivationRequest
from notifications.models import Notification
from partners.models import Partner
from releases.models import AppRelease


class StyledFormMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            css = "input"
            if isinstance(field.widget, forms.Select):
                css = "select"
            elif isinstance(field.widget, forms.Textarea):
                css = "textarea"
            elif isinstance(field.widget, forms.CheckboxInput):
                css = "checkbox"
            elif isinstance(field.widget, forms.FileInput):
                css = "file"
            field.widget.attrs.setdefault("class", css)


class LoginForm(StyledFormMixin, forms.Form):
    username = forms.CharField(label=_("Email or username"), max_length=254)
    password = forms.CharField(label=_("Password"), widget=forms.PasswordInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].widget.attrs["autofocus"] = True


class MfaForm(StyledFormMixin, forms.Form):
    code = forms.CharField(label=_("Authentication code"), max_length=20)


class StepUpForm(StyledFormMixin, forms.Form):
    password = forms.CharField(label=_("Password"), widget=forms.PasswordInput)
    code = forms.CharField(label=_("MFA code (if enabled)"), max_length=20, required=False)


class PasswordChangeForm(StyledFormMixin, forms.Form):
    current_password = forms.CharField(label=_("Current password"), widget=forms.PasswordInput)
    new_password = forms.CharField(label=_("New password"), widget=forms.PasswordInput)
    confirm_password = forms.CharField(label=_("Confirm new password"), widget=forms.PasswordInput)

    def clean(self):
        data = super().clean()
        if data.get("new_password") and data.get("new_password") != data.get("confirm_password"):
            raise ValidationError(_("The two passwords do not match."))
        if data.get("new_password"):
            validate_password(data["new_password"])
        return data


class SetPasswordForm(StyledFormMixin, forms.Form):
    new_password = forms.CharField(label=_("New password"), widget=forms.PasswordInput)
    confirm_password = forms.CharField(label=_("Confirm new password"), widget=forms.PasswordInput)

    def clean(self):
        data = super().clean()
        if data.get("new_password") and data.get("new_password") != data.get("confirm_password"):
            raise ValidationError(_("The two passwords do not match."))
        if data.get("new_password"):
            validate_password(data["new_password"])
        return data


class PartnerForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Partner
        fields = [
            "name_en", "name_ar", "code", "contact_person", "phone", "email",
            "country", "city", "address_en", "address_ar", "status", "notes_en", "notes_ar",
        ]
        labels = {
            "name_en": _("Name (English)"),
            "name_ar": _("Name (Arabic)"),
            "code": _("Short code"),
            "contact_person": _("Contact person"),
            "phone": _("Phone"),
            "email": _("Email"),
            "country": _("Country"),
            "city": _("City"),
            "address_en": _("Address (English)"),
            "address_ar": _("Address (Arabic)"),
            "status": _("Status"),
            "notes_en": _("Notes (English)"),
            "notes_ar": _("Notes (Arabic)"),
        }
        widgets = {
            "notes_en": forms.Textarea(attrs={"rows": 3}),
            "notes_ar": forms.Textarea(attrs={"rows": 3}),
        }


class CustomerForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Customer
        fields = [
            "partner", "name_en", "name_ar", "company_en", "company_ar", "contact_person",
            "phone", "email", "country", "city", "address_en", "address_ar", "tags", "notes_en", "notes_ar",
        ]
        labels = {
            "partner": _("Partner"),
            "name_en": _("Customer name (English)"),
            "name_ar": _("Customer name (Arabic)"),
            "company_en": _("Company (English)"),
            "company_ar": _("Company (Arabic)"),
            "contact_person": _("Contact person"),
            "phone": _("Phone"),
            "email": _("Email"),
            "country": _("Country"),
            "city": _("City"),
            "address_en": _("Address (English)"),
            "address_ar": _("Address (Arabic)"),
            "tags": _("Tags (comma-separated)"),
            "notes_en": _("Notes (English)"),
            "notes_ar": _("Notes (Arabic)"),
        }
        widgets = {
            "notes_en": forms.Textarea(attrs={"rows": 3}),
            "notes_ar": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, partner_queryset=None, partner_locked=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["partner"].queryset = partner_queryset or Partner.objects.none()
        if partner_locked is not None:
            self.fields["partner"].initial = partner_locked
            self.fields["partner"].disabled = True
            self.fields["partner"].required = False


class CustomerImportForm(StyledFormMixin, forms.Form):
    csv_file = forms.FileField(label=_("CSV file"))
    confirm = forms.BooleanField(required=False, label=_("I reviewed the preview and confirm the import"))


class LicenseForm(StyledFormMixin, forms.Form):
    customer = forms.ModelChoiceField(queryset=Customer.objects.none(), label=_("Customer"))
    name_en = forms.CharField(max_length=200, label=_("License name (English)"))
    name_ar = forms.CharField(max_length=200, required=False, label=_("License name (Arabic)"))
    license_type = forms.ChoiceField(choices=License.Type.choices, label=_("License type"))
    duration_days = forms.IntegerField(
        min_value=1, required=False, label=_("Custom duration in days"), help_text=_("For Custom licenses only.")
    )
    explicit_expires_on = forms.DateField(
        required=False, label=_("Explicit expiry date"), help_text=_("Optional for Custom licenses.")
    )
    start_policy = forms.ChoiceField(choices=License.StartPolicy.choices, label=_("Start policy"))
    explicit_start_at = forms.DateTimeField(
        required=False,
        label=_("Explicit start date/time (UTC)"),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    )
    expiry_timezone = forms.CharField(max_length=64, initial=settings.DEFAULT_EXPIRY_TIMEZONE, label=_("Expiry time zone"))
    max_devices = forms.IntegerField(min_value=1, initial=1, label=_("Maximum devices"))
    sync_interval_hours = forms.IntegerField(
        min_value=1, initial=24, label=_("Sync interval (hours)"), help_text=_("Scheduling hint only.")
    )
    offline_grace_days = forms.IntegerField(
        min_value=1, initial=30, label=_("Offline grace (days)"), help_text=_("Hard enforcement limit.")
    )
    sync_warning_days = forms.CharField(
        initial="7,3,1", label=_("Sync warning offsets (days, comma-separated)")
    )
    expiry_warning_days = forms.CharField(
        initial="3,2,1", label=_("Expiry warning offsets (days, comma-separated)")
    )
    notes_en = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), required=False, label=_("Notes (English)"))
    notes_ar = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), required=False, label=_("Notes (Arabic)"))

    def __init__(self, *args, customer_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["customer"].queryset = customer_queryset or Customer.objects.none()
        for name in ("explicit_start_at",):
            self.fields[name].widget.attrs.pop("class", None)

    def clean_expiry_timezone(self):
        value = self.cleaned_data["expiry_timezone"].strip()
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValidationError(_("Enter a valid IANA time zone, for example Africa/Cairo."))
        return value

    def clean(self):
        data = super().clean()
        if data.get("license_type") == License.Type.CUSTOM:
            if not data.get("duration_days") and not data.get("explicit_expires_on"):
                raise ValidationError(_("A custom license needs a duration in days or an explicit expiry date."))
        if data.get("start_policy") == License.StartPolicy.EXPLICIT and not data.get("explicit_start_at"):
            raise ValidationError(_("An explicit start date is required for this start policy."))
        for field, key in (("sync_warning_days", "sync_warning_offsets"), ("expiry_warning_days", "expiry_warning_offsets")):
            value = data.get(field) or ""
            try:
                data[key] = [int(item.strip()) * 86400 for item in value.split(",") if item.strip()]
            except ValueError:
                self.add_error(field, _("Use comma-separated whole numbers of days."))
        return data


class LicenseEditForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = License
        fields = ["name_en", "name_ar", "max_devices", "notes_en", "notes_ar", "expiry_timezone"]
        labels = {
            "name_en": _("License name (English)"),
            "name_ar": _("License name (Arabic)"),
            "max_devices": _("Maximum devices"),
            "notes_en": _("Notes (English)"),
            "notes_ar": _("Notes (Arabic)"),
            "expiry_timezone": _("Expiry time zone"),
        }
        widgets = {
            "notes_en": forms.Textarea(attrs={"rows": 3}),
            "notes_ar": forms.Textarea(attrs={"rows": 3}),
        }

    def clean_expiry_timezone(self):
        value = self.cleaned_data["expiry_timezone"].strip()
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValidationError(_("Enter a valid IANA time zone, for example Africa/Cairo."))
        return value

    def clean_max_devices(self):
        value = self.cleaned_data["max_devices"]
        if value is not None and value < 1:
            raise ValidationError(_("The device limit must be at least 1."))
        return value


class LicensePolicyForm(StyledFormMixin, forms.Form):
    sync_interval_hours = forms.IntegerField(min_value=1, label=_("Sync interval (hours)"))
    offline_grace_days = forms.IntegerField(min_value=1, label=_("Offline grace (days)"))
    sync_warning_days = forms.CharField(label=_("Sync warning offsets (days)"))
    expiry_warning_days = forms.CharField(label=_("Expiry warning offsets (days)"))


class ExtendLicenseForm(StyledFormMixin, forms.Form):
    new_expires_at = forms.DateTimeField(
        label=_("New expiry (UTC)"),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    )
    reason = forms.CharField(max_length=300, required=False, label=_("Reason"))


class ReplaceLicenseForm(StyledFormMixin, forms.Form):
    max_devices = forms.IntegerField(min_value=1, initial=1, label=_("Maximum devices for the new license"))
    reason = forms.CharField(max_length=300, required=False, label=_("Reason"))


class ReleaseActivationForm(StyledFormMixin, forms.Form):
    reason = forms.CharField(max_length=300, required=False, label=_("Release reason"))


class ReactivationReviewForm(StyledFormMixin, forms.Form):
    old_activation = forms.ModelChoiceField(queryset=Activation.objects.none(), required=False, label=_("Old activation to release"))
    review_notes = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), required=False, label=_("Review notes"))


class NotificationForm(StyledFormMixin, forms.Form):
    title_en = forms.CharField(max_length=200, label=_("Title (English)"))
    title_ar = forms.CharField(max_length=200, required=False, label=_("Title (Arabic)"))
    body_en = forms.CharField(widget=forms.Textarea(attrs={"rows": 5}), label=_("Body (English)"))
    body_ar = forms.CharField(widget=forms.Textarea(attrs={"rows": 5}), required=False, label=_("Body (Arabic)"))
    notification_type = forms.ChoiceField(choices=Notification.Type.choices, label=_("Type"))
    priority = forms.ChoiceField(choices=Notification.Priority.choices, label=_("Priority"))
    audience = forms.ChoiceField(choices=Notification.Audience.choices, label=_("Audience"))
    audience_ids = forms.MultipleChoiceField(required=False, label=_("Selected items"))
    publish_at = forms.DateTimeField(
        required=False,
        label=_("Publish at (UTC)"),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    )
    expires_at = forms.DateTimeField(
        required=False,
        label=_("Expires at (UTC)"),
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    )
    action = forms.ChoiceField(
        choices=[("draft", _("Save draft")), ("publish", _("Publish now")), ("schedule", _("Schedule"))],
        label=_("Action"),
    )

    def __init__(self, *args, customer_queryset=None, partner_queryset=None, activation_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [("", "---------")]
        for customer in customer_queryset or Customer.objects.none():
            choices.append((str(customer.id), f"Customer: {customer.name_en} ({customer.id})"))
        for partner in partner_queryset or Partner.objects.none():
            choices.append((str(partner.id), f"Partner: {partner.name_en} ({partner.id})"))
        for activation in (activation_queryset or Activation.objects.none())[:300]:
            choices.append((str(activation.id), f"Activation: {activation.display_name or activation.installation_id}"))
        self.fields["audience_ids"].choices = choices[1:]
        for name in ("publish_at", "expires_at"):
            self.fields[name].widget.attrs.pop("class", None)


class ReleaseForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = AppRelease
        fields = [
            "version_name", "version_code", "apk_file", "release_notes_en", "release_notes_ar",
            "policy", "min_supported_version_code", "mandatory_after", "install_mode_hint",
        ]
        labels = {
            "version_name": _("Version name"),
            "version_code": _("Version code"),
            "apk_file": _("APK file"),
            "release_notes_en": _("Release notes (English)"),
            "release_notes_ar": _("Release notes (Arabic)"),
            "policy": _("Update policy"),
            "min_supported_version_code": _("Minimum supported version code"),
            "mandatory_after": _("Mandatory after (UTC)"),
            "install_mode_hint": _("Install mode hint"),
        }
        widgets = {
            "release_notes_en": forms.Textarea(attrs={"rows": 4}),
            "release_notes_ar": forms.Textarea(attrs={"rows": 4}),
            "mandatory_after": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["mandatory_after"].input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"]
        self.fields["mandatory_after"].widget.attrs.pop("class", None)
        self.fields["apk_file"].widget.attrs["accept"] = ".apk,application/vnd.android.package-archive"

    def clean_apk_file(self):
        apk = self.cleaned_data["apk_file"]
        if apk.size > 300 * 1024 * 1024:
            raise ValidationError(_("APK files must be 300 MB or smaller."))
        if not apk.name.lower().endswith(".apk"):
            raise ValidationError(_("Only .apk files are accepted."))
        return apk


class AccountForm(StyledFormMixin, forms.Form):
    username = forms.CharField(max_length=150, label=_("Username"))
    email = forms.EmailField(label=_("Email"))
    first_name = forms.CharField(max_length=150, required=False, label=_("First name"))
    last_name = forms.CharField(max_length=150, required=False, label=_("Last name"))
    phone = forms.CharField(max_length=40, required=False, label=_("Phone"))
    account_type = forms.ChoiceField(choices=User.AccountType.choices, label=_("Account type"))
    partner = forms.ModelChoiceField(queryset=Partner.objects.none(), required=False, label=_("Partner (for Partner users)"))
    timezone = forms.CharField(max_length=64, initial=settings.DEFAULT_USER_TIMEZONE, label=_("Time zone"))
    mfa_required = forms.BooleanField(required=False, label=_("Require MFA at next login"))
    permissions = forms.MultipleChoiceField(required=False, label=_("Permissions"))
    partner_scopes = forms.ModelMultipleChoiceField(
        queryset=Partner.objects.none(), required=False, label=_("Limited partner scope (Staff only)")
    )

    def __init__(self, *args, partner_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["partner"].queryset = partner_queryset or Partner.objects.none()
        self.fields["partner_scopes"].queryset = partner_queryset or Partner.objects.none()
        self.fields["permissions"].choices = [(p.code, f"{p.name_en} / {p.name_ar}") for p in Permission.objects.all()]

    def clean(self):
        data = super().clean()
        if data.get("account_type") == User.AccountType.PARTNER and not data.get("partner"):
            raise ValidationError(_("A partner user must be linked to a partner."))
        if data.get("account_type") == User.AccountType.ADMIN:
            data["permissions"] = list(Permission.objects.values_list("code", flat=True))
        return data


class RoleTemplateForm(StyledFormMixin, forms.Form):
    name_en = forms.CharField(max_length=120, label=_("Name (English)"))
    name_ar = forms.CharField(max_length=120, required=False, label=_("Name (Arabic)"))
    description_en = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 2}), required=False, label=_("Description (English)")
    )
    description_ar = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 2}), required=False, label=_("Description (Arabic)")
    )
    permissions = forms.MultipleChoiceField(required=False, label=_("Permissions"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["permissions"].choices = [
            (p.code, f"{p.name_en} / {p.name_ar}") for p in Permission.objects.all()
        ]


class SettingsForm(StyledFormMixin, forms.Form):
    default_expiry_timezone = forms.CharField(max_length=64, label=_("Default expiry time zone"))
    default_sync_interval_seconds = forms.IntegerField(min_value=3600, label=_("Default sync interval (seconds)"))
    default_offline_grace_seconds = forms.IntegerField(min_value=3600, label=_("Default offline grace (seconds)"))
    default_sync_warning_offsets = forms.CharField(label=_("Default sync warning offsets (seconds, comma-separated)"))
    default_expiry_warning_offsets = forms.CharField(label=_("Default expiry warning offsets (seconds, comma-separated)"))
    default_max_devices = forms.IntegerField(min_value=1, label=_("Default maximum devices"))
    stale_sync_days = forms.IntegerField(min_value=1, label=_("Stale sync threshold (days)"))
    expected_apk_signing_cert_sha256 = forms.CharField(max_length=64, required=False, label=_("Expected APK signing certificate SHA-256"))
    update_quiet_window_start = forms.CharField(max_length=5, label=_("Update quiet window start"))
    update_quiet_window_end = forms.CharField(max_length=5, label=_("Update quiet window end"))
    activation_ip_limit_per_minute = forms.IntegerField(min_value=1, label=_("Activation attempts per IP per minute"))
    activation_installation_limit_per_hour = forms.IntegerField(min_value=1, label=_("Activation attempts per installation per hour"))
    activation_code_limit_per_hour = forms.IntegerField(min_value=1, label=_("Activation attempts per code per hour"))
    sync_ip_limit_per_minute = forms.IntegerField(min_value=1, label=_("Sync requests per IP per minute"))

    def clean_default_expiry_timezone(self):
        value = self.cleaned_data["default_expiry_timezone"].strip()
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValidationError(_("Enter a valid IANA time zone."))
        return value

    def clean(self):
        data = super().clean()
        for field in ("default_sync_warning_offsets", "default_expiry_warning_offsets"):
            try:
                data[field] = [int(item.strip()) for item in (data.get(field) or "").split(",") if item.strip()]
            except ValueError:
                self.add_error(field, _("Use comma-separated whole numbers of seconds."))
        return data


class InviteAcceptForm(StyledFormMixin, forms.Form):
    new_password = forms.CharField(label=_("New password"), widget=forms.PasswordInput)
    confirm_password = forms.CharField(label=_("Confirm new password"), widget=forms.PasswordInput)

    def clean(self):
        data = super().clean()
        if data.get("new_password") != data.get("confirm_password"):
            raise ValidationError(_("The two passwords do not match."))
        if data.get("new_password"):
            validate_password(data["new_password"])
        return data


class PasswordResetRequestForm(StyledFormMixin, forms.Form):
    email = forms.EmailField(label=_("Account email"))


class PasswordResetConfirmForm(InviteAcceptForm):
    pass
