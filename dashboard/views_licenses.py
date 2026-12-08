from __future__ import annotations

import csv
from datetime import timedelta, timezone as dt_timezone

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views import View
from django.views.decorators.http import require_POST

from accounts.permissions import assert_scoped, scoped_customers, scoped_licenses
from audit.services import log_action, snapshot
from dashboard.decorators import PermissionRequiredMixin, StepUpRequiredMixin
from dashboard.forms import (
    ExtendLicenseForm,
    LicenseEditForm,
    LicenseForm,
    LicensePolicyForm,
    ReplaceLicenseForm,
)
from licenses.models import Activation, License, generate_activation_code, normalize_activation_code
from licenses.services import (
    extend_license,
    refresh_expiry_status,
    replace_license,
)


def _parse_days(value: str) -> list[int]:
    return [int(item.strip()) * 86400 for item in (value or "").split(",") if item.strip()]


class LicenseListView(PermissionRequiredMixin, View):
    permission_required = "licenses.view"
    template_name = "licenses/list.html"

    def get(self, request):
        licenses = scoped_licenses(request.user)
        q = (request.GET.get("q") or "").strip()
        status_filter = (request.GET.get("status") or "").strip()
        type_filter = (request.GET.get("type") or "").strip()
        customer_filter = (request.GET.get("customer") or "").strip()
        expiry_from = (request.GET.get("expiry_from") or "").strip()
        expiry_to = (request.GET.get("expiry_to") or "").strip()
        policy_filter = (request.GET.get("sync") or "").strip()
        if q:
            license_q = (
                Q(name_en__icontains=q)
                | Q(name_ar__icontains=q)
                | Q(customer__name_en__icontains=q)
                | Q(customer__name_ar__icontains=q)
                | Q(id__icontains=q)
                | Q(external_order_id__icontains=q)
            )
            if request.user.has_perm_code("license_codes.view"):
                license_q |= Q(activation_code__icontains=q) | Q(activation_code_normalized__icontains=q.upper().replace(" ", ""))
            licenses = licenses.filter(license_q)
        if status_filter:
            licenses = licenses.filter(status=status_filter)
        if type_filter:
            licenses = licenses.filter(license_type=type_filter)
        if customer_filter:
            licenses = licenses.filter(customer_id=customer_filter)
        if expiry_from:
            licenses = licenses.filter(expires_at__date__gte=expiry_from)
        if expiry_to:
            licenses = licenses.filter(expires_at__date__lte=expiry_to)
        if policy_filter == "short":
            licenses = licenses.filter(sync_interval_seconds__lt=7 * 86400)
        elif policy_filter == "long":
            licenses = licenses.filter(sync_interval_seconds__gte=7 * 86400)
        if request.GET.get("export") == "1":
            can_export = request.user.has_perm_code("reports.export") or request.user.has_perm_code(
                "license_codes.export"
            )
            if not can_export:
                messages.error(request, _("You do not have permission to export licenses."))
                return redirect("dashboard:licenses")
            if not request.user.stepup_is_fresh:
                return redirect(f"{reverse('dashboard:step_up')}?next={request.get_full_path()}")
            include_codes = request.user.has_perm_code("license_codes.export")
            response = HttpResponse(content_type="text/csv")
            response["Content-Disposition"] = 'attachment; filename="licenses.csv"'
            writer = csv.writer(response)
            header = ["id", "name", "customer", "type", "status", "starts_at", "expires_at", "timezone", "max_devices", "active_devices", "sync_interval_seconds", "offline_grace_seconds", "policy_version"]
            if include_codes:
                header.insert(2, "activation_code")
            writer.writerow(header)
            for license_obj in licenses:
                row = [
                    license_obj.id, license_obj.name_en, license_obj.customer.name_en,
                    license_obj.license_type, license_obj.effective_status,
                    license_obj.starts_at.isoformat() if license_obj.starts_at else "",
                    license_obj.expires_at.isoformat() if license_obj.expires_at else "",
                    license_obj.expiry_timezone, license_obj.max_devices,
                    license_obj.active_activation_count, license_obj.sync_interval_seconds,
                    license_obj.offline_grace_seconds, license_obj.policy_version,
                ]
                if include_codes:
                    row.insert(2, license_obj.activation_code)
                writer.writerow(row)
            log_action(
                actor=request.user,
                action="licenses.exported",
                entity_type="license",
                summary=f"Licenses exported (codes included: {include_codes})",
                request=request,
            )
            return response
        paginator = Paginator(licenses.order_by("-created_at"), 25)
        page = paginator.get_page(request.GET.get("page"))
        return render(
            request,
            self.template_name,
            {
                "page_obj": page,
                "licenses": page.object_list,
                "customers": scoped_customers(request.user),
                "q": q,
                "status_filter": status_filter,
                "type_filter": type_filter,
                "customer_filter": customer_filter,
                "expiry_from": expiry_from,
                "expiry_to": expiry_to,
                "policy_filter": policy_filter,
                "statuses": License.Status.choices,
                "types": License.Type.choices,
                "can_view_codes": request.user.has_perm_code("license_codes.view"),
                "page_title": _("Licenses"),
            },
        )


class LicenseCreateView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "licenses.create"
    template_name = "licenses/form.html"

    def get(self, request):
        form = LicenseForm(
            customer_queryset=scoped_customers(request.user).filter(status="active"),
            initial={
                "sync_interval_hours": max(int(settings.DEFAULT_SYNC_INTERVAL_SECONDS / 3600), 1),
                "offline_grace_days": max(int(settings.DEFAULT_OFFLINE_GRACE_SECONDS / 86400), 1),
            },
        )
        return render(request, self.template_name, {"form": form, "page_title": _("License generator")})

    def post(self, request):
        form = LicenseForm(request.POST, customer_queryset=scoped_customers(request.user).filter(status="active"))
        if form.is_valid():
            customer = form.cleaned_data["customer"]
            assert_scoped(request.user, customer)
            data = form.cleaned_data
            start_at = data.get("explicit_start_at")
            if start_at and timezone.is_naive(start_at):
                start_at = timezone.make_aware(start_at, dt_timezone.utc)
            license_obj = License.objects.create(
                name_en=data["name_en"],
                name_ar=data["name_ar"],
                customer=customer,
                license_type=data["license_type"],
                duration_days=data.get("duration_days"),
                explicit_expires_on=data.get("explicit_expires_on"),
                start_policy=data["start_policy"],
                starts_at=start_at if data["start_policy"] == License.StartPolicy.EXPLICIT else None,
                expires_at=None,
                expiry_timezone=data["expiry_timezone"],
                max_devices=data["max_devices"],
                sync_interval_seconds=data["sync_interval_hours"] * 3600,
                offline_grace_seconds=data["offline_grace_days"] * 86400,
                sync_warning_offsets_seconds=data["sync_warning_offsets"],
                expiry_warning_offsets_seconds=data["expiry_warning_offsets"],
                notes_en=data["notes_en"],
                notes_ar=data["notes_ar"],
                created_by=request.user,
                status=License.Status.PENDING,
            )
            if license_obj.start_policy == License.StartPolicy.EXPLICIT and license_obj.starts_at:
                from licenses.services import compute_expiry

                license_obj.expires_at = compute_expiry(license_obj, license_obj.starts_at)
                license_obj.save(update_fields=["expires_at", "updated_at"])
            log_action(
                actor=request.user,
                action="license.created",
                entity_type="license",
                entity_id=str(license_obj.id),
                summary=f"License {license_obj.name_en} generated",
                after=snapshot(license_obj, ["name_en", "license_type", "max_devices", "sync_interval_seconds", "offline_grace_seconds", "expiry_timezone"]),
                request=request,
                partner=customer.partner,
            )
            messages.success(request, _("License generated."))
            return redirect("dashboard:license_detail", pk=license_obj.pk)
        return render(request, self.template_name, {"form": form, "page_title": _("License generator")})


class LicenseDetailView(PermissionRequiredMixin, View):
    permission_required = "licenses.view"
    template_name = "licenses/detail.html"

    def get(self, request, pk):
        license_obj = get_object_or_404(
            License.objects.select_related("customer", "customer__partner", "replaces_license", "created_by"), pk=pk
        )
        assert_scoped(request.user, license_obj)
        refresh_expiry_status(license_obj)
        activations = license_obj.activations.select_related("license").order_by("-activated_at")
        requests = license_obj.reactivation_requests.select_related("old_activation").order_by("-requested_at")[:20]
        from audit.models import AuditLog

        audit_entries = AuditLog.objects.filter(entity_type="license", entity_id=str(license_obj.id)).select_related("actor")[:20]
        from notifications.models import NotificationRecipient

        notifications = (
            NotificationRecipient.objects.filter(activation__license=license_obj)
            .select_related("notification")
            .order_by("-notification__created_at")[:10]
        )
        return render(
            request,
            self.template_name,
            {
                "license": license_obj,
                "activations": activations,
                "reactivation_requests": requests,
                "audit_entries": audit_entries,
                "notifications": notifications,
                "can_view_code": request.user.has_perm_code("license_codes.view"),
                "can_copy_code": request.user.has_perm_code("license_codes.copy"),
                "page_title": license_obj.name_localized,
            },
        )


class LicenseActionView(StepUpRequiredMixin, View):
    def post(self, request, pk, action):
        license_obj = get_object_or_404(License.objects.select_related("customer"), pk=pk)
        assert_scoped(request.user, license_obj)
        permission_map = {
            "suspend": "licenses.suspend",
            "resume": "licenses.suspend",
            "revoke": "licenses.revoke",
            "regenerate": "licenses.edit",
        }
        required = permission_map.get(action)
        if not required or not (request.user.is_platform_admin or request.user.has_perm_code(required)):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        if license_obj.status == License.Status.REVOKED and action in {"suspend", "resume"}:
            messages.error(request, _("A revoked license cannot be resumed or suspended."))
            return redirect("dashboard:license_detail", pk=license_obj.pk)
        before = snapshot(license_obj, ["status"])
        if action == "suspend":
            license_obj.status = License.Status.SUSPENDED
            license_obj.save(update_fields=["status", "updated_at"])
        elif action == "resume":
            license_obj.status = License.Status.ACTIVE if not license_obj.is_expired else License.Status.EXPIRED
            license_obj.save(update_fields=["status", "updated_at"])
        elif action == "revoke":
            license_obj.status = License.Status.REVOKED
            license_obj.save(update_fields=["status", "updated_at"])
        elif action == "regenerate":
            if not request.user.has_perm_code("license_codes.copy") and not request.user.is_platform_admin:
                from django.core.exceptions import PermissionDenied

                raise PermissionDenied
            for attempt in range(10):
                new_code = generate_activation_code()
                if not License.objects.filter(
                    activation_code_normalized=normalize_activation_code(new_code)
                ).exclude(pk=license_obj.pk).exists():
                    break
            license_obj.activation_code = new_code
            license_obj.save(update_fields=["activation_code", "activation_code_normalized", "updated_at"])
        log_action(
            actor=request.user,
            action=f"license.{action}",
            entity_type="license",
            entity_id=str(license_obj.id),
            summary=f"License {license_obj.name_en}: {action}",
            before={"status": before.get("status")},
            after={"status": license_obj.status},
            request=request,
            partner=license_obj.customer.partner,
        )
        messages.success(request, _("License updated."))
        return redirect("dashboard:license_detail", pk=license_obj.pk)


class LicenseEditView(PermissionRequiredMixin, View):
    permission_required = "licenses.edit"
    template_name = "licenses/edit.html"

    def _license(self, request, pk):
        license_obj = get_object_or_404(License, pk=pk)
        assert_scoped(request.user, license_obj)
        return license_obj

    def get(self, request, pk):
        license_obj = self._license(request, pk)
        return render(
            request,
            self.template_name,
            {"form": LicenseEditForm(instance=license_obj), "license": license_obj, "page_title": _("Edit license")},
        )

    def post(self, request, pk):
        license_obj = self._license(request, pk)
        before = snapshot(license_obj, ["name_en", "name_ar", "max_devices", "expiry_timezone"])
        form = LicenseEditForm(request.POST, instance=license_obj)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.policy_version += 1
            obj.save()
            log_action(
                actor=request.user,
                action="license.edited",
                entity_type="license",
                entity_id=str(obj.id),
                summary="License details edited",
                before=before,
                after=snapshot(obj, ["name_en", "name_ar", "max_devices", "expiry_timezone"]),
                request=request,
                partner=obj.customer.partner,
            )
            messages.success(request, _("License updated."))
            return redirect("dashboard:license_detail", pk=obj.pk)
        return render(request, self.template_name, {"form": form, "license": license_obj, "page_title": _("Edit license")})


class LicensePolicyView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "licenses.edit"
    template_name = "licenses/policy.html"

    def _license(self, request, pk):
        license_obj = get_object_or_404(License, pk=pk)
        assert_scoped(request.user, license_obj)
        return license_obj

    def get(self, request, pk):
        license_obj = self._license(request, pk)
        form = LicensePolicyForm(
            initial={
                "sync_interval_hours": max(int(license_obj.sync_interval_seconds / 3600), 1),
                "offline_grace_days": max(int(license_obj.offline_grace_seconds / 86400), 1),
                "sync_warning_days": ",".join(str(item // 86400) for item in license_obj.sync_warning_offsets_seconds),
                "expiry_warning_days": ",".join(str(item // 86400) for item in license_obj.expiry_warning_offsets_seconds),
            }
        )
        return render(request, self.template_name, {"form": form, "license": license_obj, "page_title": _("License policy")})

    def post(self, request, pk):
        license_obj = self._license(request, pk)
        form = LicensePolicyForm(request.POST)
        if form.is_valid():
            before = snapshot(license_obj, ["sync_interval_seconds", "offline_grace_seconds", "sync_warning_offsets_seconds", "expiry_warning_offsets_seconds"])
            try:
                license_obj.sync_warning_offsets_seconds = _parse_days(form.cleaned_data["sync_warning_days"])
                license_obj.expiry_warning_offsets_seconds = _parse_days(form.cleaned_data["expiry_warning_days"])
            except ValueError:
                form.add_error(None, _("Warning offsets must be comma-separated day numbers."))
                return render(request, self.template_name, {"form": form, "license": license_obj, "page_title": _("License policy")})
            license_obj.sync_interval_seconds = form.cleaned_data["sync_interval_hours"] * 3600
            license_obj.offline_grace_seconds = form.cleaned_data["offline_grace_days"] * 86400
            license_obj.policy_version += 1
            license_obj.save(
                update_fields=[
                    "sync_interval_seconds",
                    "offline_grace_seconds",
                    "sync_warning_offsets_seconds",
                    "expiry_warning_offsets_seconds",
                    "policy_version",
                    "updated_at",
                ]
            )
            log_action(
                actor=request.user,
                action="license.policy_changed",
                entity_type="license",
                entity_id=str(license_obj.id),
                summary="License synchronization policy changed",
                before=before,
                after=snapshot(license_obj, ["sync_interval_seconds", "offline_grace_seconds", "sync_warning_offsets_seconds", "expiry_warning_offsets_seconds"]),
                request=request,
                partner=license_obj.customer.partner,
            )
            messages.success(request, _("Policy saved. It reaches devices at their next successful sync."))
            return redirect("dashboard:license_detail", pk=license_obj.pk)
        return render(request, self.template_name, {"form": form, "license": license_obj, "page_title": _("License policy")})


class LicenseExtendView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "licenses.extend"
    template_name = "licenses/extend.html"

    def get(self, request, pk):
        license_obj = get_object_or_404(License, pk=pk)
        assert_scoped(request.user, license_obj)
        initial = {}
        if license_obj.expires_at:
            initial["new_expires_at"] = license_obj.expires_at
        return render(request, self.template_name, {"form": ExtendLicenseForm(initial=initial), "license": license_obj, "page_title": _("Extend license")})

    def post(self, request, pk):
        license_obj = get_object_or_404(License, pk=pk)
        assert_scoped(request.user, license_obj)
        form = ExtendLicenseForm(request.POST)
        if form.is_valid():
            before = {"expires_at": license_obj.expires_at}
            new_date = form.cleaned_data["new_expires_at"]
            if timezone.is_naive(new_date):
                new_date = timezone.make_aware(new_date, dt_timezone.utc)
            extend_license(license_obj, new_date, actor=request.user)
            log_action(
                actor=request.user,
                action="license.extended",
                entity_type="license",
                entity_id=str(license_obj.id),
                summary=f"License extended to {new_date.isoformat()}",
                before=before,
                after={"expires_at": license_obj.expires_at, "reason": form.cleaned_data.get("reason", "")},
                request=request,
                partner=license_obj.customer.partner,
            )
            messages.success(request, _("License expiry updated."))
            return redirect("dashboard:license_detail", pk=license_obj.pk)
        return render(request, self.template_name, {"form": form, "license": license_obj, "page_title": _("Extend license")})


class LicenseReplaceView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "licenses.replace"
    template_name = "licenses/replace.html"

    def get(self, request, pk):
        license_obj = get_object_or_404(License, pk=pk)
        assert_scoped(request.user, license_obj)
        return render(request, self.template_name, {"form": ReplaceLicenseForm(), "license": license_obj, "page_title": _("Replace license")})

    def post(self, request, pk):
        license_obj = get_object_or_404(License, pk=pk)
        assert_scoped(request.user, license_obj)
        form = ReplaceLicenseForm(request.POST)
        if form.is_valid():
            replacement = replace_license(license_obj, max_devices=form.cleaned_data["max_devices"], created_by=request.user)
            log_action(
                actor=request.user,
                action="license.replaced",
                entity_type="license",
                entity_id=str(license_obj.id),
                summary=f"Replacement license {replacement.id} created",
                after={"replacement_id": str(replacement.id), "max_devices": replacement.max_devices, "reason": form.cleaned_data.get("reason", "")},
                request=request,
                partner=license_obj.customer.partner,
            )
            messages.success(request, _("Replacement license created. The original license and activations are untouched."))
            return redirect("dashboard:license_detail", pk=replacement.pk)
        return render(request, self.template_name, {"form": form, "license": license_obj, "page_title": _("Replace license")})


class LicenseCodeView(PermissionRequiredMixin, View):
    permission_required = "license_codes.copy"

    def post(self, request, pk):
        license_obj = get_object_or_404(License, pk=pk)
        assert_scoped(request.user, license_obj)
        log_action(
            actor=request.user,
            action="license.code_copied",
            entity_type="license",
            entity_id=str(license_obj.id),
            summary="Activation code copied",
            request=request,
            partner=license_obj.customer.partner,
        )
        return JsonResponse({"code": license_obj.activation_code})
