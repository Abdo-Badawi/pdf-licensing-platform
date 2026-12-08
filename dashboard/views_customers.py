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

from accounts.permissions import (
    assert_scoped,
    scoped_activations,
    scoped_customers,
    scoped_licenses,
    scoped_partners,
)
from audit.services import log_action, snapshot
from customers.models import Customer
from dashboard.decorators import PermissionRequiredMixin, StepUpRequiredMixin
from dashboard.forms import CustomerForm, CustomerImportForm
from licenses.models import Activation, License
from partners.models import Partner


def _partner_queryset(user, include_id=None):
    from django.db.models import Q as _Q

    queryset = scoped_partners(user).filter(status=Partner.Status.ACTIVE)
    if include_id:
        queryset = scoped_partners(user).filter(_Q(status=Partner.Status.ACTIVE) | _Q(pk=include_id))
    return queryset


class CustomerListView(PermissionRequiredMixin, View):
    permission_required = "customers.view"
    template_name = "customers/list.html"

    def get(self, request):
        customers = scoped_customers(request.user).annotate(license_count=Count("licenses", distinct=True))
        q = (request.GET.get("q") or "").strip()
        partner_filter = (request.GET.get("partner") or "").strip()
        status_filter = (request.GET.get("status") or "").strip()
        license_status = (request.GET.get("license_status") or "").strip()
        tag = (request.GET.get("tag") or "").strip()
        country = (request.GET.get("country") or "").strip()
        if q:
            customers = customers.filter(
                Q(name_en__icontains=q)
                | Q(name_ar__icontains=q)
                | Q(phone__icontains=q)
                | Q(company_en__icontains=q)
                | Q(id__icontains=q)
            )
        if partner_filter:
            customers = customers.filter(partner_id=partner_filter)
        if status_filter:
            customers = customers.filter(status=status_filter)
        if license_status:
            customers = customers.filter(licenses__status=license_status).distinct()
        if tag:
            customers = customers.filter(tags__icontains=tag)
        if country:
            customers = customers.filter(country__icontains=country)
        if request.GET.get("export") == "1":
            if not request.user.has_perm_code("customers.import_export"):
                messages.error(request, _("You do not have permission to export customers."))
                return redirect("dashboard:customers")
            if not request.user.stepup_is_fresh:
                return redirect(f"{reverse('dashboard:step_up')}?next={request.get_full_path()}")
            response = HttpResponse(content_type="text/csv")
            response["Content-Disposition"] = 'attachment; filename="customers.csv"'
            writer = csv.writer(response)
            writer.writerow(["id", "name_en", "name_ar", "phone", "email", "partner", "status", "licenses"])
            for customer in customers:
                writer.writerow(
                    [
                        customer.id,
                        customer.name_en,
                        customer.name_ar,
                        customer.phone,
                        customer.email,
                        customer.partner.name_en if customer.partner else "",
                        customer.status,
                        customer.licenses.count(),
                    ]
                )
            log_action(
                actor=request.user,
                action="customers.exported",
                entity_type="customer",
                summary="Customers exported",
                request=request,
            )
            return response
        paginator = Paginator(customers.order_by("name_en"), 25)
        page = paginator.get_page(request.GET.get("page"))
        return render(
            request,
            self.template_name,
            {
                "page_obj": page,
                "customers": page.object_list,
                "partners": scoped_partners(request.user),
                "q": q,
                "partner_filter": partner_filter,
                "status_filter": status_filter,
                "license_status": license_status,
                "license_statuses": License.Status.choices,
                "tag": tag,
                "country": country,
                "page_title": _("Customers"),
            },
        )


class CustomerFormView(PermissionRequiredMixin, View):
    template_name = "customers/form.html"
    edit = False

    def get_permission_required(self):
        return ("customers.edit",) if self.edit else ("customers.create",)

    def _customer(self, request):
        customer = get_object_or_404(Customer, pk=request.resolver_match.kwargs["pk"])
        assert_scoped(request.user, customer)
        return customer

    def _partner_lock(self, request):
        if request.user.is_partner_user:
            return request.user.partner_id
        scope_ids = request.user.partner_scope_ids
        if scope_ids and len(scope_ids) == 1:
            return scope_ids[0]
        return None

    def get(self, request, pk=None):
        customer = self._customer(request) if pk else None
        form = CustomerForm(
            instance=customer,
            partner_queryset=_partner_queryset(request.user, include_id=customer.partner_id if customer else None),
            partner_locked=self._partner_lock(request),
        )
        return render(request, self.template_name, {"form": form, "customer": customer, "page_title": _("Edit customer") if customer else _("New customer")})

    def post(self, request, pk=None):
        customer = self._customer(request) if pk else None
        lock = self._partner_lock(request)
        form = CustomerForm(
            request.POST,
            instance=customer,
            partner_queryset=_partner_queryset(request.user, include_id=customer.partner_id if customer else None),
            partner_locked=lock,
        )
        if form.is_valid():
            obj = form.save(commit=False)
            if lock:
                obj.partner = Partner.objects.get(pk=lock)
            scope_ids = request.user.partner_scope_ids
            if scope_ids and not obj.partner_id:
                form.add_error("partner", _("A partner is required within your scope."))
                return render(request, self.template_name, {"form": form, "customer": customer, "page_title": _("Edit customer") if customer else _("New customer")})
            if scope_ids and obj.partner_id not in scope_ids:
                form.add_error("partner", _("That partner is outside your scope."))
                return render(request, self.template_name, {"form": form, "customer": customer, "page_title": _("Edit customer") if customer else _("New customer")})
            before = snapshot(customer, ["name_en", "name_ar", "phone", "email", "status", "partner_id"]) if customer else None
            obj.save()
            log_action(
                actor=request.user,
                action="customer.updated" if customer else "customer.created",
                entity_type="customer",
                entity_id=str(obj.id),
                summary=f"Customer {obj.name_en}",
                before=before,
                after=snapshot(obj, ["name_en", "name_ar", "phone", "email", "status", "partner_id"]),
                request=request,
                partner=obj.partner,
            )
            messages.success(request, _("Customer saved."))
            return redirect("dashboard:customer_detail", pk=obj.pk)
        return render(request, self.template_name, {"form": form, "customer": customer, "page_title": _("Edit customer") if customer else _("New customer")})


class CustomerDetailView(PermissionRequiredMixin, View):
    permission_required = "customers.view"
    template_name = "customers/detail.html"

    def get(self, request, pk):
        customer = get_object_or_404(Customer.objects.select_related("partner"), pk=pk)
        assert_scoped(request.user, customer)
        licenses = scoped_licenses(request.user).filter(customer=customer)
        activations = scoped_activations(request.user).filter(license__customer=customer).select_related("license")
        grouped = []
        for license_obj in licenses:
            grouped.append(
                {
                    "license": license_obj,
                    "screens": [item for item in activations if item.license_id == license_obj.id],
                }
            )
        stats = {
            "licenses": licenses.count(),
            "active_licenses": licenses.filter(status=License.Status.ACTIVE).count(),
            "activations": activations.filter(status=Activation.Status.ACTIVE).count(),
        }
        from accounts.permissions import scoped_audit

        activity = scoped_audit(request.user).filter(entity_type="customer", entity_id=str(customer.id))[:15]
        return render(
            request,
            self.template_name,
            {
                "customer": customer,
                "licenses": licenses,
                "activations": activations,
                "grouped": grouped,
                "stats": stats,
                "activity": activity,
                "partners": scoped_partners(request.user),
                "page_title": customer.name_localized,
            },
        )


class CustomerArchiveView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "customers.archive"

    def post(self, request, pk):
        customer = get_object_or_404(Customer, pk=pk)
        assert_scoped(request.user, customer)
        before = customer.status
        customer.status = Customer.Status.ARCHIVED
        customer.save(update_fields=["status", "updated_at"])
        log_action(
            actor=request.user,
            action="customer.archived",
            entity_type="customer",
            entity_id=str(customer.id),
            summary=f"Customer {customer.name_en} archived",
            before={"status": before},
            after={"status": customer.status},
            request=request,
            partner=customer.partner,
        )
        messages.success(request, _("Customer archived."))
        return redirect("dashboard:customer_detail", pk=customer.pk)


class CustomerMoveView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "customers.edit"

    def post(self, request, pk):
        customer = get_object_or_404(Customer, pk=pk)
        assert_scoped(request.user, customer)
        partner_id = request.POST.get("partner_id")
        new_partner = None
        if partner_id:
            new_partner = get_object_or_404(
                scoped_partners(request.user).filter(status=Partner.Status.ACTIVE), pk=partner_id
            )
        if request.user.partner_scope_ids and new_partner is None:
            messages.error(request, _("A customer inside your scope must remain linked to a partner in scope."))
            return redirect("dashboard:customer_detail", pk=customer.pk)
        before = str(customer.partner_id) if customer.partner_id else None
        customer.partner = new_partner
        customer.save(update_fields=["partner", "updated_at"])
        log_action(
            actor=request.user,
            action="customer.partner_moved",
            entity_type="customer",
            entity_id=str(customer.id),
            summary=f"Customer {customer.name_en} moved partner",
            before={"partner_id": before},
            after={"partner_id": str(new_partner.id) if new_partner else None},
            request=request,
            partner=new_partner,
        )
        messages.success(request, _("Customer moved. Licenses and devices now roll up under the new partner."))
        return redirect("dashboard:customer_detail", pk=customer.pk)


class CustomerImportView(PermissionRequiredMixin, View):
    permission_required = "customers.import_export"
    template_name = "customers/import.html"

    def get(self, request):
        return render(request, self.template_name, {"preview": None, "page_title": _("Import customers")})

    def post(self, request):
        upload = request.FILES.get("csv_file")
        confirm = request.POST.get("confirm") == "on"
        if not upload:
            messages.error(request, _("Choose a CSV file."))
            return render(request, self.template_name, {"preview": None, "page_title": _("Import customers")})
        try:
            text = upload.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            messages.error(request, _("The CSV file must be UTF-8 encoded."))
            return render(request, self.template_name, {"preview": None, "page_title": _("Import customers")})
        rows = list(csv.DictReader(io.StringIO(text)))
        preview = []
        for index, row in enumerate(rows, start=2):
            name = (row.get("name_en") or row.get("name") or "").strip()
            phone = (row.get("phone") or "").strip()
            error = warning = None
            if not name:
                error = _("Missing name")
            if not phone:
                error = error or _("Missing phone")
            partner = None
            partner_code = (row.get("partner_code") or "").strip()
            if partner_code:
                partner = scoped_partners(request.user).filter(code__iexact=partner_code).first()
                if not partner:
                    warning = _("Unknown partner code; the customer will be direct.")
            if request.user.partner_scope_ids and partner is None:
                error = _("A partner code within your scope is required.")
            if not error and Customer.objects.filter(phone=phone).exists():
                warning = _("A customer with this phone already exists; the row will be skipped.")
            if not error and Customer.objects.filter(name_en__iexact=name, partner=partner).exists():
                warning = _("A customer with the same name under this partner exists; the row will be skipped.")
            preview.append(
                {"row": index, "name": name, "phone": phone, "partner": partner, "error": error, "warning": warning, "raw": row}
            )
        if confirm:
            created = skipped = 0
            for item in preview:
                if item["error"]:
                    continue
                if item["warning"] and (
                    Customer.objects.filter(phone=item["phone"]).exists()
                    or Customer.objects.filter(name_en__iexact=item["name"], partner=item["partner"]).exists()
                ):
                    skipped += 1
                    continue
                raw = item["raw"]
                Customer.objects.create(
                    name_en=item["name"],
                    name_ar=(raw.get("name_ar") or "").strip(),
                    phone=item["phone"],
                    email=(raw.get("email") or "").strip(),
                    company_en=(raw.get("company_en") or "").strip(),
                    company_ar=(raw.get("company_ar") or "").strip(),
                    partner=item["partner"],
                    country=(raw.get("country") or "").strip(),
                    city=(raw.get("city") or "").strip(),
                    tags=(raw.get("tags") or "").strip(),
                    status=Customer.Status.ACTIVE,
                )
                created += 1
            log_action(
                actor=request.user,
                action="customers.imported",
                entity_type="customer",
                summary=f"{created} customers imported, {skipped} skipped",
                request=request,
            )
            messages.success(
                request,
                _("%(created)s customers imported; %(skipped)s duplicates skipped.") % {"created": created, "skipped": skipped},
            )
            return redirect("dashboard:customers")
        return render(
            request,
            self.template_name,
            {"preview": preview, "has_errors": any(item["error"] for item in preview), "page_title": _("Import customers")},
        )
