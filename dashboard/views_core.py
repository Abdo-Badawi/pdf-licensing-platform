from __future__ import annotations

import csv
import json
from datetime import timedelta

from django.conf import settings as django_settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views import View

from accounts.models import AdminSession, User
from accounts.permissions import (
    scoped_activations,
    scoped_audit,
    scoped_customers,
    scoped_licenses,
    scoped_partners,
)
from audit.models import AuditLog
from audit.services import log_action
from dashboard.decorators import PermissionRequiredMixin, StepUpRequiredMixin
from dashboard.forms import SettingsForm
from licenses.models import Activation, License
from notifications.models import Notification
from platform_settings.services import DEFAULT_SETTINGS, all_settings, set_setting
from releases.models import AppRelease


class HomeView(PermissionRequiredMixin, View):
    permission_required = ()
    template_name = "core/home.html"

    def get(self, request):
        return self._render(request)

    def _render(self, request):
        now = timezone.now()
        customers = scoped_customers(request.user)
        licenses = scoped_licenses(request.user)
        activations = scoped_activations(request.user)
        stale_days = int(all_settings().get("stale_sync_days") or 35)
        stale_before = now - timedelta(days=stale_days)

        active_license_q = Q(status=License.Status.ACTIVE) & (Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        stats = {
            "customers": customers.count(),
            "licenses_total": licenses.count(),
            "licenses_active": licenses.filter(active_license_q).count(),
            "licenses_pending": licenses.filter(status=License.Status.PENDING).count(),
            "licenses_expiring": licenses.filter(
                active_license_q, expires_at__gt=now, expires_at__lte=now + timedelta(days=7)
            ).count(),
            "licenses_expired": licenses.filter(Q(status=License.Status.EXPIRED) | Q(expires_at__lte=now)).count(),
            "licenses_suspended": licenses.filter(status=License.Status.SUSPENDED).count(),
            "licenses_revoked": licenses.filter(status=License.Status.REVOKED).count(),
            "activations": activations.filter(status=Activation.Status.ACTIVE).count(),
            "synced_recently": activations.filter(
                status=Activation.Status.ACTIVE, last_sync_at__gte=now - timedelta(hours=24)
            ).count(),
            "sync_overdue": activations.filter(
                status=Activation.Status.ACTIVE
            ).filter(Q(last_sync_at__lt=stale_before) | Q(last_sync_at__isnull=True)).count(),
        }
        expiring = (
            licenses.filter(active_license_q, expires_at__gt=now, expires_at__lte=now + timedelta(days=7))
            .select_related("customer")
            .order_by("expires_at")[:8]
        )
        overdue = (
            activations.filter(status=Activation.Status.ACTIVE)
            .filter(Q(last_sync_at__lt=stale_before) | Q(last_sync_at__isnull=True))
            .select_related("license", "license__customer")
            .order_by("last_sync_at")[:8]
        )
        recent_activations = (
            activations.select_related("license", "license__customer").order_by("-activated_at")[:8]
        )
        recent_audit = scoped_audit(request.user)[:8]
        from accounts.permissions import scoped_notifications

        recent_notifications = scoped_notifications(request.user).order_by("-created_at")[:5]
        expired_soon = licenses.filter(
            status=License.Status.ACTIVE, expires_at__lte=now + timedelta(days=3)
        ).count()
        return render(
            request,
            self.template_name,
            {
                "stats": stats,
                "expiring": expiring,
                "overdue": overdue,
                "recent_activations": recent_activations,
                "recent_audit": recent_audit,
                "recent_notifications": recent_notifications,
                "expired_soon": expired_soon,
                "stale_days": stale_days,
                "page_title": _("Overview"),
            },
        )


class ExpiringView(PermissionRequiredMixin, View):
    permission_required = "licenses.view"
    template_name = "licenses/expiring.html"

    def get(self, request):
        now = timezone.now()
        licenses = scoped_licenses(request.user).select_related("customer").exclude(
            status__in=[License.Status.REVOKED, License.Status.SUSPENDED]
        )
        groups = {
            "7_days": licenses.filter(expires_at__gt=now + timedelta(days=3), expires_at__lte=now + timedelta(days=7)),
            "3_days": licenses.filter(expires_at__gt=now + timedelta(days=1), expires_at__lte=now + timedelta(days=3)),
            "tomorrow": licenses.filter(expires_at__gt=now, expires_at__lte=now + timedelta(days=1)),
            "expired": licenses.filter(Q(expires_at__lte=now) | Q(status=License.Status.EXPIRED)),
        }
        return render(request, self.template_name, {"groups": groups, "page_title": _("Expiring licenses")})


class SearchView(PermissionRequiredMixin, View):
    permission_required = ()
    template_name = "core/search.html"

    def get(self, request):
        query = (request.GET.get("q") or "").strip()
        results = {"partners": [], "customers": [], "licenses": [], "activations": []}
        if query:
            if request.user.has_perm_code("partners.view"):
                results["partners"] = list(
                    scoped_partners(request.user).filter(Q(name_en__icontains=query) | Q(name_ar__icontains=query) | Q(code__icontains=query))[:10]
                )
            if request.user.has_perm_code("customers.view"):
                results["customers"] = list(
                    scoped_customers(request.user).filter(
                        Q(name_en__icontains=query) | Q(name_ar__icontains=query) | Q(phone__icontains=query) | Q(company_en__icontains=query)
                    )[:10]
                )
            if request.user.has_perm_code("licenses.view"):
                license_q = Q(name_en__icontains=query) | Q(name_ar__icontains=query) | Q(external_order_id__icontains=query)
                if request.user.has_perm_code("license_codes.view"):
                    license_q |= Q(activation_code__icontains=query) | Q(activation_code_normalized__icontains=query)
                results["licenses"] = list(scoped_licenses(request.user).filter(license_q)[:10])
            if request.user.has_perm_code("devices.view"):
                device_q = Q(display_name__icontains=query) | Q(model__icontains=query) | Q(manufacturer__icontains=query)
                if request.user.has_perm_code("devices.view_identifiers"):
                    device_q |= Q(identity_signals__icontains=query)
                try:
                    import uuid

                    device_q |= Q(id=uuid.UUID(query))
                except ValueError:
                    pass
                results["activations"] = list(scoped_activations(request.user).filter(device_q)[:10])
        return render(request, "core/search.html", {"query": query, "results": results, "page_title": _("Search")})


class ReportsView(PermissionRequiredMixin, View):
    permission_required = "reports.view"
    template_name = "core/reports.html"

    def get(self, request):
        now = timezone.now()
        licenses = scoped_licenses(request.user)
        activations = scoped_activations(request.user)
        partners = scoped_partners(request.user).annotate(
            customer_count=Count("customers", distinct=True)
        ).order_by("-customer_count")[:20]
        status_rows = []
        for value, label in License.Status.choices:
            if value == License.Status.ACTIVE:
                count = licenses.filter(status=value).exclude(expires_at__lte=now).count()
            elif value == License.Status.EXPIRED:
                count = licenses.filter(Q(status=value) | Q(expires_at__lte=now)).count()
            else:
                count = licenses.filter(status=value).count()
            status_rows.append({"label": label, "value": value, "count": count})
        sync_rows = [
            {
                "label": _("Synced in last 24 hours"),
                "count": activations.filter(last_sync_at__gte=now - timedelta(hours=24)).count(),
            },
            {
                "label": _("Synced in last 7 days"),
                "count": activations.filter(last_sync_at__gte=now - timedelta(days=7)).count(),
            },
            {
                "label": _("Never synced"),
                "count": activations.filter(last_sync_at__isnull=True).count(),
            },
            {
                "label": _("Clock anomaly reported"),
                "count": activations.filter(clock_anomaly=True).count(),
            },
            {
                "label": _("Blocked"),
                "count": activations.filter(is_blocked=True).count(),
            },
        ]
        update = AppRelease.objects.filter(status=AppRelease.Status.PUBLISHED).order_by("-version_code").first()
        stats_total = sum(row["count"] for row in status_rows) or 1
        sync_total = activations.count() or 1
        if request.GET.get("export") == "1":
            if not request.user.has_perm_code("reports.export"):
                messages.error(request, _("You do not have permission to export reports."))
                return redirect("dashboard:reports")
            if not request.user.stepup_is_fresh:
                from django.urls import reverse

                return redirect(f"{reverse('dashboard:step_up')}?next={request.get_full_path()}")
            response = HttpResponse(content_type="text/csv")
            response["Content-Disposition"] = 'attachment; filename="licensing-report.csv"'
            writer = csv.writer(response)
            writer.writerow(["metric", "value"])
            for row in status_rows:
                writer.writerow([f"license_status:{row['value']}", row["count"]])
            for row in sync_rows:
                writer.writerow([row["label"], row["count"]])
            log_action(
                actor=request.user,
                action="reports.exported",
                entity_type="report",
                summary="Licensing report exported",
                request=request,
            )
            return response
        return render(
            request,
            self.template_name,
            {
                "status_rows": status_rows,
                "sync_rows": sync_rows,
                "partners": partners,
                "update": update,
                "stats_total": stats_total,
                "sync_total": sync_total,
                "page_title": _("Reports"),
            },
        )


class AuditView(PermissionRequiredMixin, View):
    permission_required = "audit.view"
    template_name = "core/audit.html"

    def get(self, request):
        logs = scoped_audit(request.user).select_related("actor", "partner")
        q = (request.GET.get("q") or "").strip()
        action = (request.GET.get("action") or "").strip()
        result = (request.GET.get("result") or "").strip()
        if q:
            logs = logs.filter(
                Q(summary__icontains=q)
                | Q(entity_id__icontains=q)
                | Q(actor__username__icontains=q)
                | Q(actor__email__icontains=q)
            )
        if action:
            logs = logs.filter(action__startswith=action)
        if result:
            logs = logs.filter(result=result)
        if request.GET.get("export") == "1":
            if not request.user.has_perm_code("audit.export"):
                messages.error(request, _("You do not have permission to export audit logs."))
                return redirect("dashboard:audit")
            if not request.user.stepup_is_fresh:
                from django.urls import reverse

                return redirect(f"{reverse('dashboard:step_up')}?next={request.get_full_path()}")
            response = HttpResponse(content_type="text/csv")
            response["Content-Disposition"] = 'attachment; filename="audit-log.csv"'
            writer = csv.writer(response)
            writer.writerow(["time", "actor", "action", "entity_type", "entity_id", "result", "summary", "ip"])
            for entry in logs[:10000]:
                writer.writerow(
                    [
                        entry.created_at.isoformat(),
                        entry.actor.email if entry.actor else "",
                        entry.action,
                        entry.entity_type,
                        entry.entity_id,
                        entry.result,
                        entry.summary,
                        entry.ip_address or "",
                    ]
                )
            log_action(
                actor=request.user,
                action="audit.exported",
                entity_type="audit",
                summary="Audit log exported",
                request=request,
            )
            return response
        paginator = Paginator(logs, 50)
        page = paginator.get_page(request.GET.get("page"))
        action_choices = (
            scoped_audit(request.user).values_list("action", flat=True).distinct().order_by("action")[:100]
        )
        return render(
            request,
            self.template_name,
            {
                "page_obj": page,
                "logs": page.object_list,
                "q": q,
                "action": action,
                "result": result,
                "action_choices": action_choices,
                "page_title": _("Activity logs"),
            },
        )


class SettingsView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "settings.view"
    template_name = "core/settings.html"

    def get(self, request):
        values = all_settings()
        initial = dict(values)
        for key in ("default_sync_warning_offsets", "default_expiry_warning_offsets"):
            initial[key] = ",".join(str(item) for item in values.get(key) or [])
        form = SettingsForm(initial=initial)
        return render(request, self.template_name, self._context(request, form))

    def post(self, request):
        if not request.user.has_perm_code("settings.modify"):
            messages.error(request, _("You do not have permission to change settings."))
            return redirect("dashboard:settings")
        form = SettingsForm(request.POST)
        if form.is_valid():
            before = all_settings()
            for key, value in form.cleaned_data.items():
                set_setting(key, value, actor=request.user)
            log_action(
                actor=request.user,
                action="settings.updated",
                entity_type="settings",
                summary="System settings updated",
                before=before,
                after=all_settings(),
                request=request,
            )
            messages.success(request, _("Settings saved."))
            return redirect("dashboard:settings")
        return render(request, self.template_name, self._context(request, form))

    def _context(self, request, form):
        from api.crypto import public_key_b64_for_kid

        return {
            "form": form,
            "settings_values": all_settings(),
            "signing_kid": django_settings.ENTITLEMENT_SIGNING_KID,
            "signing_public_key": public_key_b64_for_kid(),
            "defaults": DEFAULT_SETTINGS,
            "page_title": _("System settings"),
        }


def permission_denied(request, exception=None):
    return render(request, "errors/403.html", status=403)


def page_not_found(request, exception=None):
    return render(request, "errors/404.html", status=404)


def server_error(request):
    return render(request, "errors/500.html", status=500)
