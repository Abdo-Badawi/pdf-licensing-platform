from __future__ import annotations

from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views import View

from accounts.permissions import assert_scoped, scoped_reactivations
from audit.services import log_action, snapshot
from dashboard.decorators import PermissionRequiredMixin, StepUpRequiredMixin
from dashboard.forms import ReactivationReviewForm
from licenses.models import Activation, ReactivationRequest
from licenses.services import approve_reactivation, reject_reactivation


class ReactivationListView(PermissionRequiredMixin, View):
    permission_required = "reactivation.view"
    template_name = "reactivations/list.html"

    def get(self, request):
        requests = scoped_reactivations(request.user)
        status_filter = (request.GET.get("status") or "").strip()
        if status_filter:
            requests = requests.filter(status=status_filter)
        paginator = Paginator(requests.order_by("-requested_at"), 25)
        page = paginator.get_page(request.GET.get("page"))
        counts = {
            "pending": scoped_reactivations(request.user).filter(status=ReactivationRequest.Status.PENDING).count(),
            "approved": scoped_reactivations(request.user).filter(status=ReactivationRequest.Status.APPROVED).count(),
            "rejected": scoped_reactivations(request.user).filter(status=ReactivationRequest.Status.REJECTED).count(),
        }
        return render(
            request,
            self.template_name,
            {"page_obj": page, "requests": page.object_list, "status_filter": status_filter, "counts": counts, "page_title": _("Reactivation requests")},
        )


class ReactivationDetailView(PermissionRequiredMixin, View):
    permission_required = "reactivation.view"
    template_name = "reactivations/detail.html"

    def get(self, request, pk):
        req = get_object_or_404(
            ReactivationRequest.objects.select_related("license", "license__customer", "old_activation", "reviewed_by"),
            pk=pk,
        )
        assert_scoped(request.user, req)
        candidates = Activation.objects.filter(
            license=req.license, status=Activation.Status.ACTIVE
        ).order_by("-activated_at")
        form = ReactivationReviewForm()
        form.fields["old_activation"].queryset = candidates
        if req.old_activation_id:
            form.initial["old_activation"] = req.old_activation_id
        return render(
            request,
            self.template_name,
            {
                "request_obj": req,
                "form": form,
                "candidates": candidates,
                "can_view_identifiers": request.user.has_perm_code("devices.view_identifiers"),
                "page_title": _("Reactivation request"),
            },
        )


class ReactivationActionView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "reactivation.view"

    def post(self, request, pk, action):
        req = get_object_or_404(ReactivationRequest.objects.select_related("license", "license__customer"), pk=pk)
        assert_scoped(request.user, req)
        if req.status != ReactivationRequest.Status.PENDING:
            messages.warning(request, _("This request has already been reviewed."))
            return redirect("dashboard:reactivation_detail", pk=req.pk)
        if action == "approve" and not request.user.has_perm_code("reactivation.approve"):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        if action == "reject" and not request.user.has_perm_code("reactivation.reject"):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        form = ReactivationReviewForm(request.POST)
        candidates = Activation.objects.filter(license=req.license, status=Activation.Status.ACTIVE)
        form.fields["old_activation"].queryset = candidates
        if not form.is_valid():
            messages.error(request, _("Select the old activation and try again."))
            return redirect("dashboard:reactivation_detail", pk=req.pk)
        before = snapshot(req, ["status", "old_activation_id"])
        if action == "approve":
            old_activation = form.cleaned_data.get("old_activation")
            if not old_activation:
                messages.error(request, _("Select the old activation to release before approving."))
                return redirect("dashboard:reactivation_detail", pk=req.pk)
            if old_activation.license_id != req.license_id:
                messages.error(request, _("The selected activation does not belong to this license."))
                return redirect("dashboard:reactivation_detail", pk=req.pk)
            approve_reactivation(req, old_activation=old_activation, actor=request.user, notes=form.cleaned_data.get("review_notes", ""))
            log_action(
                actor=request.user,
                action="reactivation.approved",
                entity_type="reactivation_request",
                entity_id=str(req.id),
                summary=f"Reactivation approved; activation {old_activation.id} released",
                before=before,
                after={"status": req.status, "released_activation": str(old_activation.id)},
                request=request,
                partner=req.license.customer.partner,
            )
            messages.success(request, _("Request approved. The old activation was released; the customer must retry activation."))
        else:
            reject_reactivation(req, actor=request.user, notes=form.cleaned_data.get("review_notes", ""))
            log_action(
                actor=request.user,
                action="reactivation.rejected",
                entity_type="reactivation_request",
                entity_id=str(req.id),
                summary="Reactivation rejected",
                before=before,
                after={"status": req.status},
                request=request,
                partner=req.license.customer.partner,
            )
            messages.success(request, _("Request rejected."))
        return redirect("dashboard:reactivation_detail", pk=req.pk)
