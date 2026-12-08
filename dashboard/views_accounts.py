from __future__ import annotations

from django.conf import settings
from django.contrib import messages
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views import View

from accounts.models import (
    AccountInvitation,
    AccountPartnerScope,
    AdminSession,
    LoginEvent,
    Permission,
    RoleTemplate,
    User,
    UserPermission,
)
from accounts.permissions import scoped_partners
from audit.services import log_action, snapshot
from dashboard.decorators import PermissionRequiredMixin, StepUpRequiredMixin
from dashboard.forms import AccountForm, RoleTemplateForm


def _active_admin_count(exclude_id=None) -> int:
    qs = User.objects.filter(account_type=User.AccountType.ADMIN, is_active=True, disabled_at__isnull=True)
    if exclude_id:
        qs = qs.exclude(id=exclude_id)
    return qs.count()


def _send_invitation(request, user, actor):
    AccountInvitation.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
    invitation, raw = AccountInvitation.issue(user, created_by=actor)
    url = request.build_absolute_uri(reverse("dashboard:invite_accept", kwargs={"token": raw}))
    send_mail(
        _("You are invited to the PDF Licensing dashboard"),
        _("Set your password within 24 hours: %(url)s") % {"url": url},
        settings.DEFAULT_FROM_EMAIL,
        [user.email],
    )
    links = request.session.get("_invitation_links", {})
    links[str(user.id)] = url
    request.session["_invitation_links"] = links
    return invitation, url


class AdminOnlyMixin:
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.is_platform_admin:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class AccountListView(AdminOnlyMixin, PermissionRequiredMixin, View):
    permission_required = "accounts.create"
    template_name = "accounts/list.html"

    def get(self, request):
        users = User.objects.select_related("partner").annotate(permission_count=Count("granted_permissions"))
        q = (request.GET.get("q") or "").strip()
        type_filter = (request.GET.get("type") or "").strip()
        status_filter = (request.GET.get("status") or "").strip()
        if q:
            users = users.filter(Q(username__icontains=q) | Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
        if type_filter:
            users = users.filter(account_type=type_filter)
        if status_filter == "active":
            users = users.filter(is_active=True, disabled_at__isnull=True)
        elif status_filter == "disabled":
            users = users.filter(Q(is_active=False) | Q(disabled_at__isnull=False))
        paginator = Paginator(users.order_by("username"), 30)
        page = paginator.get_page(request.GET.get("page"))
        return render(
            request,
            self.template_name,
            {"page_obj": page, "users": page.object_list, "q": q, "type_filter": type_filter, "status_filter": status_filter, "page_title": _("Accounts & roles")},
        )


class AccountFormView(AdminOnlyMixin, StepUpRequiredMixin, PermissionRequiredMixin, View):
    template_name = "accounts/form.html"
    edit = False

    def get_permission_required(self):
        return ("accounts.edit",) if self.edit else ("accounts.create",)

    def _user(self, request):
        return get_object_or_404(User.objects.select_related("partner"), pk=request.resolver_match.kwargs["pk"])

    def get(self, request, pk=None):
        user_obj = self._user(request) if pk else None
        initial = {}
        if user_obj:
            initial = {
                "username": user_obj.username,
                "email": user_obj.email,
                "first_name": user_obj.first_name,
                "last_name": user_obj.last_name,
                "phone": user_obj.phone,
                "account_type": user_obj.account_type,
                "partner": user_obj.partner_id,
                "timezone": user_obj.timezone,
                "mfa_required": user_obj.mfa_required,
                "permissions": list(user_obj.granted_permissions.values_list("permission__code", flat=True)),
                "partner_scopes": list(user_obj.partner_scopes.values_list("partner_id", flat=True)),
            }
        form = AccountForm(initial=initial, partner_queryset=scoped_partners(request.user))
        role_templates = [
            {"name": template.name_en, "codes": list(template.permissions.values_list("code", flat=True))}
            for template in RoleTemplate.objects.prefetch_related("permissions").order_by("name_en")
        ]
        return render(
            request,
            self.template_name,
            {
                "form": form,
                "user_obj": user_obj,
                "permission_groups": self._groups(),
                "role_templates": role_templates,
                "page_title": _("Edit account") if user_obj else _("New account"),
            },
        )

    def _groups(self):
        groups = {}
        for permission in Permission.objects.all():
            groups.setdefault(permission.area, []).append(permission)
        return groups

    def post(self, request, pk=None):
        user_obj = self._user(request) if pk else None
        form = AccountForm(request.POST, partner_queryset=scoped_partners(request.user))
        if form.is_valid():
            data = form.cleaned_data
            if not user_obj:
                if User.objects.filter(username__iexact=data["username"]).exists():
                    form.add_error("username", _("This username is already used."))
                    return render(request, self.template_name, {"form": form, "user_obj": None, "permission_groups": self._groups(), "page_title": _("New account")})
                if User.objects.filter(email__iexact=data["email"]).exists():
                    form.add_error("email", _("This email is already used."))
                    return render(request, self.template_name, {"form": form, "user_obj": None, "permission_groups": self._groups(), "page_title": _("New account")})
            if user_obj and user_obj.account_type == User.AccountType.ADMIN and data["account_type"] != User.AccountType.ADMIN:
                if user_obj.is_active and _active_admin_count(exclude_id=user_obj.id) == 0:
                    form.add_error("account_type", _("The last active Super Admin cannot be demoted."))
                    return render(request, self.template_name, {"form": form, "user_obj": user_obj, "permission_groups": self._groups(), "page_title": _("Edit account")})
            with transaction.atomic():
                if not user_obj:
                    user_obj = User(
                        username=data["username"],
                        email=data["email"],
                        first_name=data["first_name"],
                        last_name=data["last_name"],
                        phone=data["phone"],
                        account_type=data["account_type"],
                        partner=data.get("partner") if data["account_type"] == User.AccountType.PARTNER else None,
                        timezone=data["timezone"],
                        mfa_required=data["mfa_required"],
                        created_by=request.user,
                        is_active=True,
                    )
                    user_obj.set_unusable_password()
                    user_obj.save()
                    invitation, url = _send_invitation(request, user_obj, request.user)
                else:
                    before = snapshot(user_obj, ["username", "email", "account_type", "partner_id", "is_active", "mfa_required"])
                    user_obj.username = data["username"]
                    user_obj.email = data["email"]
                    user_obj.first_name = data["first_name"]
                    user_obj.last_name = data["last_name"]
                    user_obj.phone = data["phone"]
                    user_obj.account_type = data["account_type"]
                    user_obj.partner = data.get("partner") if data["account_type"] == User.AccountType.PARTNER else None
                    user_obj.timezone = data["timezone"]
                    user_obj.mfa_required = data["mfa_required"]
                    user_obj.save()
                    log_action(
                        actor=request.user,
                        action="account.updated",
                        entity_type="account",
                        entity_id=str(user_obj.id),
                        summary=f"Account {user_obj.username} updated",
                        before=before,
                        after=snapshot(user_obj, ["username", "email", "account_type", "partner_id", "is_active", "mfa_required"]),
                        request=request,
                        partner=user_obj.partner,
                    )

                # Permissions: admins automatically hold every permission.
                if user_obj.account_type == User.AccountType.ADMIN:
                    user_obj.granted_permissions.all().delete()
                else:
                    selected = set(data.get("permissions") or [])
                    existing = {grant.permission.code: grant for grant in user_obj.granted_permissions.select_related("permission")}
                    for code in selected - set(existing):
                        permission = Permission.objects.filter(code=code).first()
                        if permission:
                            UserPermission.objects.create(user=user_obj, permission=permission, granted_by=request.user)
                    for code in set(existing) - selected:
                        existing[code].delete()

                # Partner scopes apply to Staff accounts only.
                user_obj.partner_scopes.all().delete()
                if user_obj.account_type == User.AccountType.STAFF:
                    for partner in data.get("partner_scopes") or []:
                        AccountPartnerScope.objects.create(user=user_obj, partner=partner)

                # Permission, scope, or account-type changes revoke other sessions.
                AdminSession.objects.filter(user=user_obj, revoked_at__isnull=True).exclude(
                    session_key=request.session.session_key
                ).update(revoked_at=timezone.now())
                if user_obj.id == request.user.id:
                    old_key = request.session.session_key
                    request.session.cycle_key()
                    AdminSession.objects.filter(session_key=old_key).update(
                        session_key=request.session.session_key
                    )

                if not pk:
                    log_action(
                        actor=request.user,
                        action="account.created",
                        entity_type="account",
                        entity_id=str(user_obj.id),
                        summary=f"Account {user_obj.username} invited",
                        after=snapshot(user_obj, ["username", "email", "account_type", "partner_id"]),
                        request=request,
                        partner=user_obj.partner,
                    )
            messages.success(request, _("Account saved."))
            return redirect("dashboard:account_detail", pk=user_obj.pk)
        return render(request, self.template_name, {"form": form, "user_obj": user_obj, "permission_groups": self._groups(), "page_title": _("Edit account") if user_obj else _("New account")})


class AccountDetailView(AdminOnlyMixin, PermissionRequiredMixin, View):
    permission_required = "accounts.create"
    template_name = "accounts/detail.html"

    def get(self, request, pk):
        user_obj = get_object_or_404(User.objects.select_related("partner"), pk=pk)
        login_events = LoginEvent.objects.filter(user=user_obj).order_by("-created_at")[:20]
        sessions = AdminSession.objects.filter(user=user_obj).order_by("-last_activity")[:10]
        invitations = AccountInvitation.objects.filter(user=user_obj).order_by("-created_at")[:5]
        links = request.session.get("_invitation_links", {})
        invitation_url = links.pop(str(user_obj.id), None)
        request.session["_invitation_links"] = links
        return render(
            request,
            self.template_name,
            {
                "user_obj": user_obj,
                "permissions": user_obj.permission_codes(),
                "login_events": login_events,
                "sessions": sessions,
                "invitations": invitations,
                "invitation_url": invitation_url,
                "page_title": user_obj.username,
            },
        )


class RoleTemplateListView(AdminOnlyMixin, PermissionRequiredMixin, View):
    permission_required = "accounts.create"
    template_name = "accounts/roles.html"

    def get(self, request):
        templates = RoleTemplate.objects.prefetch_related("permissions").order_by("name_en")
        return render(request, self.template_name, {"templates": templates, "page_title": _("Role templates")})


class RoleTemplateFormView(AdminOnlyMixin, StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "accounts.edit"
    template_name = "accounts/role_form.html"

    def _template(self, request):
        return get_object_or_404(RoleTemplate, pk=request.resolver_match.kwargs["pk"])

    def get(self, request, pk=None):
        template_obj = self._template(request) if pk else None
        initial = {}
        if template_obj:
            initial = {
                "name_en": template_obj.name_en,
                "name_ar": template_obj.name_ar,
                "description_en": template_obj.description_en,
                "description_ar": template_obj.description_ar,
                "permissions": list(template_obj.permissions.values_list("code", flat=True)),
            }
        form = RoleTemplateForm(initial=initial)
        return render(
            request,
            self.template_name,
            {"form": form, "template_obj": template_obj, "permission_groups": self._groups(), "page_title": _("Edit role template") if template_obj else _("New role template")},
        )

    def _groups(self):
        groups = {}
        for permission in Permission.objects.all():
            groups.setdefault(permission.area, []).append(permission)
        return groups

    def post(self, request, pk=None):
        template_obj = self._template(request) if pk else None
        form = RoleTemplateForm(request.POST)
        if form.is_valid():
            data = form.cleaned_data
            if template_obj:
                before = snapshot(template_obj, ["name_en", "name_ar"])
                template_obj.name_en = data["name_en"]
                template_obj.name_ar = data["name_ar"]
                template_obj.description_en = data["description_en"]
                template_obj.description_ar = data["description_ar"]
                template_obj.save()
            else:
                before = None
                template_obj = RoleTemplate.objects.create(
                    name_en=data["name_en"],
                    name_ar=data["name_ar"],
                    description_en=data["description_en"],
                    description_ar=data["description_ar"],
                )
            template_obj.permissions.set(Permission.objects.filter(code__in=data.get("permissions") or []))
            log_action(
                actor=request.user,
                action="role_template.updated" if pk else "role_template.created",
                entity_type="role_template",
                entity_id=str(template_obj.id),
                summary=f"Role template {template_obj.name_en}",
                before=before,
                after=snapshot(template_obj, ["name_en", "name_ar"]),
                request=request,
            )
            messages.success(request, _("Role template saved."))
            return redirect("dashboard:role_templates")
        return render(
            request,
            self.template_name,
            {"form": form, "template_obj": template_obj, "permission_groups": self._groups(), "page_title": _("Edit role template") if template_obj else _("New role template")},
        )


class AccountToggleView(AdminOnlyMixin, StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "accounts.disable"

    def post(self, request, pk):
        user_obj = get_object_or_404(User, pk=pk)
        if user_obj.id == request.user.id:
            messages.error(request, _("You cannot disable your own account."))
            return redirect("dashboard:account_detail", pk=user_obj.pk)
        if user_obj.account_type == User.AccountType.ADMIN and user_obj.is_active and _active_admin_count(exclude_id=user_obj.id) == 0:
            messages.error(request, _("The last active Super Admin cannot be disabled."))
            return redirect("dashboard:account_detail", pk=user_obj.pk)
        before = user_obj.is_active
        user_obj.is_active = not user_obj.is_active
        user_obj.disabled_at = None if user_obj.is_active else timezone.now()
        user_obj.save(update_fields=["is_active", "disabled_at", "updated_at"])
        if not user_obj.is_active:
            AdminSession.objects.filter(user=user_obj, revoked_at__isnull=True).update(revoked_at=timezone.now())
        log_action(
            actor=request.user,
            action="account.enabled" if user_obj.is_active else "account.disabled",
            entity_type="account",
            entity_id=str(user_obj.id),
            summary=f"Account {user_obj.username} {'enabled' if user_obj.is_active else 'disabled'}",
            before={"is_active": before},
            after={"is_active": user_obj.is_active},
            request=request,
            partner=user_obj.partner,
        )
        messages.success(request, _("Account updated."))
        return redirect("dashboard:account_detail", pk=user_obj.pk)


class AccountInviteResendView(AdminOnlyMixin, StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "accounts.edit"

    def post(self, request, pk):
        user_obj = get_object_or_404(User, pk=pk)
        _send_invitation(request, user_obj, request.user)
        log_action(
            actor=request.user,
            action="account.invitation_resent",
            entity_type="account",
            entity_id=str(user_obj.id),
            summary="Invitation re-sent",
            request=request,
            partner=user_obj.partner,
        )
        messages.success(request, _("Invitation sent."))
        return redirect("dashboard:account_detail", pk=user_obj.pk)


class AccountRevokeSessionView(AdminOnlyMixin, StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "accounts.edit"

    def post(self, request, pk, session_id):
        user_obj = get_object_or_404(User, pk=pk)
        session_obj = get_object_or_404(AdminSession, id=session_id, user=user_obj)
        session_obj.revoked_at = timezone.now()
        session_obj.save(update_fields=["revoked_at"])
        log_action(
            actor=request.user,
            action="account.session_revoked",
            entity_type="account_session",
            entity_id=str(session_obj.id),
            summary=f"Session revoked for {user_obj.username}",
            request=request,
            partner=user_obj.partner,
        )
        messages.success(request, _("Session revoked."))
        return redirect("dashboard:account_detail", pk=user_obj.pk)


class AccountResetMfaView(AdminOnlyMixin, StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "accounts.edit"

    def post(self, request, pk):
        user_obj = get_object_or_404(User, pk=pk)
        if not user_obj.mfa_enabled:
            messages.info(request, _("MFA is not enabled for this account."))
            return redirect("dashboard:account_detail", pk=user_obj.pk)
        user_obj.mfa_enabled = False
        user_obj.mfa_secret_encrypted = ""
        user_obj.mfa_recovery_codes = []
        user_obj.save(update_fields=["mfa_enabled", "mfa_secret_encrypted", "mfa_recovery_codes", "updated_at"])
        AdminSession.objects.filter(user=user_obj, revoked_at__isnull=True).exclude(
            session_key=request.session.session_key
        ).update(revoked_at=timezone.now())
        log_action(
            actor=request.user,
            action="account.mfa_reset",
            entity_type="account",
            entity_id=str(user_obj.id),
            summary=f"MFA reset for {user_obj.username}",
            request=request,
            partner=user_obj.partner,
        )
        messages.success(request, _("MFA was reset. The user can enroll again at next login."))
        return redirect("dashboard:account_detail", pk=user_obj.pk)
