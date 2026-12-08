from __future__ import annotations

import csv
from datetime import timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views import View

from accounts.permissions import assert_scoped, scoped_activations
from audit.services import log_action, snapshot
from dashboard.decorators import PermissionRequiredMixin, StepUpRequiredMixin
from dashboard.forms import ReleaseActivationForm
from licenses.models import Activation, License
from licenses.services import release_activation
from platform_settings.services import all_settings


class ActivationListView(PermissionRequiredMixin, View):
    permission_required = "devices.view"
    template_name = "devices/list.html"

    def get(self, request):
        activations = scoped_activations(request.user)
        q = (request.GET.get("q") or "").strip()
        status_filter = (request.GET.get("status") or "").strip()
        license_filter = (request.GET.get("license") or "").strip()
        label_filter = (request.GET.get("label") or "").strip()
        now = timezone.now()
        stale_days = int(all_settings().get("stale_sync_days") or 35)
        stale_before = now - timedelta(days=stale_days)
        if q:
            query = (
                Q(display_name__icontains=q)
                | Q(model__icontains=q)
                | Q(manufacturer__icontains=q)
                | Q(license__name_en__icontains=q)
                | Q(license__customer__name_en__icontains=q)
                | Q(installation_id__icontains=q)
                | Q(id__icontains=q)
            )
            if request.user.has_perm_code("devices.view_identifiers"):
                query |= Q(identity_signals__icontains=q) | Q(public_key__icontains=q)
            activations = activations.filter(query)
        if status_filter:
            activations = activations.filter(status=status_filter)
        if license_filter:
            activations = activations.filter(license_id=license_filter)
        if label_filter == "blocked":
            activations = activations.filter(is_blocked=True)
        elif label_filter == "clock_anomaly":
            activations = activations.filter(clock_anomaly=True)
        elif label_filter == "overdue":
            activations = activations.filter(status=Activation.Status.ACTIVE).filter(
                Q(last_sync_at__lt=stale_before) | Q(last_sync_at__isnull=True)
            )
        elif label_filter == "online":
            activations = activations.filter(last_sync_at__gte=now - timedelta(hours=24))
        if request.GET.get("export") == "1":
            if not request.user.has_perm_code("reports.export"):
                messages.error(request, _("You do not have permission to export."))
                return redirect("dashboard:activations")
            if not request.user.stepup_is_fresh:
                return redirect(f"{reverse('dashboard:step_up')}?next={request.get_full_path()}")
            response = HttpResponse(content_type="text/csv")
            response["Content-Disposition"] = 'attachment; filename="activations.csv"'
            writer = csv.writer(response)
            writer.writerow(["activation_id", "display_name", "license", "customer", "status", "activated_at", "last_sync_at", "model", "android"])
            for item in activations:
                writer.writerow(
                    [
                        item.id,
                        item.display_name,
                        item.license.name_en,
                        item.license.customer.name_en,
                        "blocked" if item.is_blocked else item.status,
                        item.activated_at.isoformat(),
                        item.last_sync_at.isoformat() if item.last_sync_at else "",
                        item.model,
                        item.android_release,
                    ]
                )
            log_action(actor=request.user, action="activations.exported", entity_type="activation", summary="Activations exported", request=request)
            return response
        paginator = Paginator(activations.order_by("-activated_at"), 25)
        page = paginator.get_page(request.GET.get("page"))
        rows = []
        for item in page.object_list:
            labels = []
            if item.is_blocked:
                labels.append("blocked")
            elif item.status == Activation.Status.RELEASED:
                labels.append("released")
            elif item.last_sync_at and item.last_sync_at >= now - timedelta(hours=24):
                labels.append("online")
            else:
                labels.append("offline")
            if item.status == Activation.Status.ACTIVE and (
                item.last_sync_at is None or item.last_sync_at < stale_before
            ):
                labels.append("overdue")
            if item.clock_anomaly:
                labels.append("clock")
            rows.append({"activation": item, "labels": labels})
        return render(
            request,
            self.template_name,
            {
                "page_obj": page,
                "rows": rows,
                "q": q,
                "status_filter": status_filter,
                "license_filter": license_filter,
                "label_filter": label_filter,
                "stale_days": stale_days,
                "page_title": _("Activations & devices"),
            },
        )


class ActivationDetailView(PermissionRequiredMixin, View):
    permission_required = "devices.view"
    template_name = "devices/detail.html"

    def get(self, request, pk):
        activation = get_object_or_404(
            Activation.objects.select_related("license", "license__customer", "license__customer__partner"), pk=pk
        )
        assert_scoped(request.user, activation)
        sync_events = activation.sync_events.all()[:2]
        entitlement = activation.entitlements.order_by("-serial").first()
        keys = activation.installation_keys.all()
        requests = activation.reactivation_requests_as_old.select_related("reviewed_by").order_by("-requested_at")[:10]
        return render(
            request,
            self.template_name,
            {
                "activation": activation,
                "sync_events": sync_events,
                "entitlement": entitlement,
                "keys": keys,
                "reactivation_requests": requests,
                "can_view_identifiers": request.user.has_perm_code("devices.view_identifiers"),
                "page_title": activation.display_name or str(activation.id),
            },
        )


class ActivationBlockView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "devices.block"

    def post(self, request, pk):
        activation = get_object_or_404(Activation, pk=pk)
        assert_scoped(request.user, activation)
        before = activation.is_blocked
        activation.is_blocked = not activation.is_blocked
        activation.save(update_fields=["is_blocked", "updated_at"])
        log_action(
            actor=request.user,
            action="activation.blocked" if activation.is_blocked else "activation.unblocked",
            entity_type="activation",
            entity_id=str(activation.id),
            summary=f"Activation {activation.id} {'blocked' if activation.is_blocked else 'unblocked'}",
            before={"is_blocked": before},
            after={"is_blocked": activation.is_blocked},
            request=request,
            partner=activation.license.customer.partner,
        )
        messages.success(request, _("Activation updated."))
        return redirect("dashboard:activation_detail", pk=activation.pk)


class ActivationReleaseView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "devices.release"
    template_name = "devices/release.html"

    def get(self, request, pk):
        activation = get_object_or_404(Activation.objects.select_related("license"), pk=pk)
        assert_scoped(request.user, activation)
        return render(
            request,
            self.template_name,
            {"activation": activation, "form": ReleaseActivationForm(), "page_title": _("Release activation")},
        )

    def post(self, request, pk):
        activation = get_object_or_404(Activation.objects.select_related("license"), pk=pk)
        assert_scoped(request.user, activation)
        form = ReleaseActivationForm(request.POST)
        if form.is_valid():
            deadline = activation.last_offline_deadline
            release_activation(activation, actor=request.user, reason=form.cleaned_data.get("reason", ""))
            log_action(
                actor=request.user,
                action="activation.released",
                entity_type="activation",
                entity_id=str(activation.id),
                summary=f"Activation {activation.id} released",
                before={"status": Activation.Status.ACTIVE},
                after={"status": activation.status, "last_offline_deadline": deadline},
                request=request,
                partner=activation.license.customer.partner,
            )
            messages.success(
                request,
                _("Activation released. The previous installation may keep working until its last signed offline deadline."),
            )
            return redirect("dashboard:activation_detail", pk=activation.pk)
        return render(
            request,
            self.template_name,
            {"activation": activation, "form": form, "page_title": _("Release activation")},
        )


class ActivationEditView(PermissionRequiredMixin, View):
    permission_required = "devices.edit"

    def post(self, request, pk):
        activation = get_object_or_404(Activation, pk=pk)
        assert_scoped(request.user, activation)
        name = (request.POST.get("display_name") or "").strip()[:200]
        activation.display_name = name
        activation.save(update_fields=["display_name", "updated_at"])
        log_action(
            actor=request.user,
            action="activation.renamed",
            entity_type="activation",
            entity_id=str(activation.id),
            summary="Display name updated",
            request=request,
            partner=activation.license.customer.partner,
        )
        messages.success(request, _("Display name updated."))
        return redirect("dashboard:activation_detail", pk=activation.pk)
