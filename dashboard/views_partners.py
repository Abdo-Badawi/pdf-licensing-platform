from __future__ import annotations

import csv
import io

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views import View

from accounts.permissions import assert_scoped, scoped_activations, scoped_licenses, scoped_partners
from audit.services import log_action, snapshot
from dashboard.decorators import PermissionRequiredMixin, StepUpRequiredMixin
from dashboard.forms import PartnerForm
from licenses.models import Activation, License
from partners.models import Partner


class PartnerListView(PermissionRequiredMixin, View):
    permission_required = "partners.view"
    template_name = "partners/list.html"

    def get(self, request):
        partners = scoped_partners(request.user).annotate(customer_count=Count("customers", distinct=True))
        q = (request.GET.get("q") or "").strip()
        status_filter = (request.GET.get("status") or "").strip()
        if q:
            partners = partners.filter(
                Q(name_en__icontains=q) | Q(name_ar__icontains=q) | Q(code__icontains=q) | Q(phone__icontains=q)
            )
        if status_filter:
            partners = partners.filter(status=status_filter)
        if request.GET.get("export") == "1":
            if not request.user.has_perm_code("partners.import_export"):
                messages.error(request, _("You do not have permission to export partners."))
                return redirect("dashboard:partners")
            if not request.user.stepup_is_fresh:
                return redirect(f"{reverse('dashboard:step_up')}?next={request.get_full_path()}")
            response = HttpResponse(content_type="text/csv")
            response["Content-Disposition"] = 'attachment; filename="partners.csv"'
            writer = csv.writer(response)
            writer.writerow(["name_en", "name_ar", "code", "contact_person", "phone", "email", "country", "city", "status"])
            for partner in partners:
                writer.writerow(
                    [partner.name_en, partner.name_ar, partner.code, partner.contact_person, partner.phone, partner.email, partner.country, partner.city, partner.status]
                )
            log_action(
                actor=request.user,
                action="partners.exported",
                entity_type="partner",
                summary="Partners exported",
                request=request,
            )
            return response
        paginator = Paginator(partners.order_by("name_en"), 25)
        page = paginator.get_page(request.GET.get("page"))
        return render(
            request,
            self.template_name,
            {"page_obj": page, "partners": page.object_list, "q": q, "status_filter": status_filter, "page_title": _("Partners")},
        )


class PartnerFormView(PermissionRequiredMixin, View):
    template_name = "partners/form.html"
    edit = False

    def get_permission_required(self):
        return ("partners.edit",) if self.edit else ("partners.create",)

    def dispatch(self, request, *args, **kwargs):
        if (
            request.user.is_authenticated
            and not self.edit
            and not request.user.has_global_scope
        ):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("Only a globally scoped account can create a partner")
        return super().dispatch(request, *args, **kwargs)

    def _partner(self, request):
        partner = get_object_or_404(Partner, pk=request.resolver_match.kwargs["pk"])
        assert_scoped(request.user, partner)
        return partner

    def get(self, request, pk=None):
        partner = self._partner(request) if pk else None
        form = PartnerForm(instance=partner)
        return render(request, self.template_name, {"form": form, "partner": partner, "page_title": _("Edit partner") if partner else _("New partner")})

    def post(self, request, pk=None):
        partner = self._partner(request) if pk else None
        before = snapshot(partner, ["name_en", "name_ar", "code", "status", "phone", "email"]) if partner else None
        form = PartnerForm(request.POST, instance=partner)
        if form.is_valid():
            obj = form.save()
            log_action(
                actor=request.user,
                action="partner.updated" if partner else "partner.created",
                entity_type="partner",
                entity_id=str(obj.id),
                summary=f"Partner {obj.name_en}",
                before=before,
                after=snapshot(obj, ["name_en", "name_ar", "code", "status", "phone", "email"]),
                request=request,
                partner=obj,
            )
            messages.success(request, _("Partner saved."))
            return redirect("dashboard:partner_detail", pk=obj.pk)
        return render(request, self.template_name, {"form": form, "partner": partner, "page_title": _("Edit partner") if partner else _("New partner")})


class PartnerDetailView(PermissionRequiredMixin, View):
    permission_required = "partners.view"
    template_name = "partners/detail.html"

    def get(self, request, pk):
        partner = get_object_or_404(Partner, pk=pk)
        assert_scoped(request.user, partner)
        customers = partner.customers.select_related("partner")
        licenses = scoped_licenses(request.user).filter(customer__partner=partner).select_related("customer")
        activations = scoped_activations(request.user).filter(license__customer__partner=partner).select_related("license", "license__customer")
        portal_users = partner.portal_users.order_by("username")
        stats = {
            "customers": customers.count(),
            "licenses": licenses.count(),
            "active_licenses": licenses.filter(status=License.Status.ACTIVE).count(),
            "activations": activations.filter(status=Activation.Status.ACTIVE).count(),
        }
        recent_activity = partner.audit_entries.select_related("actor")[:15]
        return render(
            request,
            self.template_name,
            {
                "partner": partner,
                "customers": customers,
                "licenses": licenses,
                "activations": activations,
                "portal_users": portal_users,
                "stats": stats,
                "recent_activity": recent_activity,
                "page_title": partner.name_localized,
            },
        )


class PartnerArchiveView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "partners.archive"

    def post(self, request, pk):
        partner = get_object_or_404(Partner, pk=pk)
        assert_scoped(request.user, partner)
        before = partner.status
        partner.status = Partner.Status.ARCHIVED
        partner.save(update_fields=["status", "updated_at"])
        partner.portal_users.update(is_active=False, disabled_at=partner.updated_at)
        log_action(
            actor=request.user,
            action="partner.archived",
            entity_type="partner",
            entity_id=str(partner.id),
            summary=f"Partner {partner.name_en} archived; portal users disabled",
            before={"status": before},
            after={"status": partner.status},
            request=request,
            partner=partner,
        )
        messages.success(request, _("Partner archived and portal logins disabled."))
        return redirect("dashboard:partner_detail", pk=partner.pk)


class PartnerImportView(PermissionRequiredMixin, View):
    permission_required = "partners.import_export"
    template_name = "partners/import.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.has_global_scope:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("Only a globally scoped account can import partners")
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        return render(request, self.template_name, {"preview": None, "page_title": _("Import partners")})

    def post(self, request):
        upload = request.FILES.get("csv_file")
        confirm = request.POST.get("confirm") == "on"
        if not upload:
            messages.error(request, _("Choose a CSV file."))
            return render(request, self.template_name, {"preview": None, "page_title": _("Import partners")})
        try:
            text = upload.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            messages.error(request, _("The CSV file must be UTF-8 encoded."))
            return render(request, self.template_name, {"preview": None, "page_title": _("Import partners")})
        rows = list(csv.DictReader(io.StringIO(text)))
        preview = []
        for index, row in enumerate(rows, start=2):
            name = (row.get("name_en") or row.get("name") or "").strip()
            code = (row.get("code") or "").strip()
            error = None
            if not name:
                error = _("Missing name")
            elif not code:
                error = _("Missing code")
            elif Partner.objects.filter(code__iexact=code).exists():
                error = _("Duplicate code")
            preview.append({"row": index, "name": name, "code": code, "error": error, "raw": row})
        if confirm and not any(item["error"] for item in preview):
            created = 0
            for item in preview:
                raw = item["raw"]
                Partner.objects.create(
                    name_en=item["name"],
                    name_ar=(raw.get("name_ar") or "").strip(),
                    code=item["code"],
                    contact_person=(raw.get("contact_person") or "").strip(),
                    phone=(raw.get("phone") or "").strip(),
                    email=(raw.get("email") or "").strip(),
                    country=(raw.get("country") or "").strip(),
                    city=(raw.get("city") or "").strip(),
                    status=Partner.Status.ACTIVE,
                )
                created += 1
            log_action(
                actor=request.user,
                action="partners.imported",
                entity_type="partner",
                summary=f"{created} partners imported",
                request=request,
            )
            messages.success(request, _("%(count)s partners imported.") % {"count": created})
            return redirect("dashboard:partners")
        return render(
            request,
            self.template_name,
            {"preview": preview, "has_errors": any(item["error"] for item in preview), "page_title": _("Import partners")},
        )
