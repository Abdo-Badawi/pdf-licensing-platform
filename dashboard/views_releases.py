from __future__ import annotations

from pathlib import Path

from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views import View

from audit.services import log_action, snapshot
from dashboard.decorators import PermissionRequiredMixin, StepUpRequiredMixin
from dashboard.forms import ReleaseForm
from platform_settings.services import get_setting
from releases.models import AppRelease
from releases.services import sha256_file, signing_certificate_sha256


class ReleaseListView(PermissionRequiredMixin, View):
    permission_required = "updates.view"
    template_name = "releases/list.html"

    def get(self, request):
        releases = AppRelease.objects.select_related("uploaded_by")
        status_filter = (request.GET.get("status") or "").strip()
        if status_filter:
            releases = releases.filter(status=status_filter)
        paginator = Paginator(releases.order_by("-version_code"), 20)
        page = paginator.get_page(request.GET.get("page"))
        return render(
            request,
            self.template_name,
            {"page_obj": page, "releases": page.object_list, "status_filter": status_filter, "page_title": _("App releases")},
        )


class ReleaseCreateView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "updates.upload"
    template_name = "releases/form.html"

    def get(self, request):
        return render(request, self.template_name, {"form": ReleaseForm(), "page_title": _("Upload release")})

    def post(self, request):
        form = ReleaseForm(request.POST, request.FILES)
        if form.is_valid():
            release = form.save(commit=False)
            release.uploaded_by = request.user
            release.status = AppRelease.Status.DRAFT
            release.save()
            path = Path(release.apk_file.path)
            release.size_bytes = path.stat().st_size
            release.sha256 = sha256_file(path)
            cert = signing_certificate_sha256(path)
            release.signing_certificate_sha256 = cert or ""
            expected = (get_setting("expected_apk_signing_cert_sha256") or "").strip().lower().replace(":", "")
            if expected and (not cert or cert.lower() != expected):
                release.apk_file.delete(save=False)
                release.delete()
                form.add_error("apk_file", _("The APK signing certificate does not match the expected release identity."))
                return render(request, self.template_name, {"form": form, "page_title": _("Upload release")})
            if release.policy == AppRelease.Policy.MANDATORY and not release.mandatory_after:
                release.apk_file.delete(save=False)
                release.delete()
                form.add_error("mandatory_after", _("A mandatory release requires a mandatory-after date."))
                return render(request, self.template_name, {"form": form, "page_title": _("Upload release")})
            release.save(update_fields=["size_bytes", "sha256", "signing_certificate_sha256", "updated_at"])
            log_action(
                actor=request.user,
                action="release.uploaded",
                entity_type="release",
                entity_id=str(release.id),
                summary=f"Release {release.version_name} uploaded",
                after=snapshot(release, ["version_name", "version_code", "sha256", "signing_certificate_sha256", "status"]),
                request=request,
            )
            messages.success(request, _("Release uploaded as a draft."))
            return redirect("dashboard:releases")
        return render(request, self.template_name, {"form": form, "page_title": _("Upload release")})


class ReleaseActionView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "updates.publish"

    def post(self, request, pk, action):
        release = get_object_or_404(AppRelease, pk=pk)
        before = snapshot(release, ["status", "published_at"])
        if action == "publish":
            # v1 exposes exactly one stable release channel.
            AppRelease.objects.filter(status=AppRelease.Status.PUBLISHED).exclude(pk=release.pk).update(
                status=AppRelease.Status.WITHDRAWN
            )
            release.status = AppRelease.Status.PUBLISHED
            release.published_at = timezone.now()
        elif action == "withdraw":
            release.status = AppRelease.Status.WITHDRAWN
        else:
            messages.error(request, _("Unknown action."))
            return redirect("dashboard:releases")
        release.save(update_fields=["status", "published_at", "updated_at"])
        log_action(
            actor=request.user,
            action=f"release.{action}",
            entity_type="release",
            entity_id=str(release.id),
            summary=f"Release {release.version_name} {action}",
            before=before,
            after=snapshot(release, ["status", "published_at"]),
            request=request,
        )
        messages.success(request, _("Release updated."))
        return redirect("dashboard:releases")


class ReleaseDetailView(PermissionRequiredMixin, View):
    permission_required = "updates.view"
    template_name = "releases/detail.html"

    def get(self, request, pk):
        release = get_object_or_404(AppRelease.objects.select_related("uploaded_by"), pk=pk)
        return render(request, self.template_name, {"release": release, "page_title": release.version_name})
