from __future__ import annotations

import time
from functools import wraps

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _


def landing_url_name(user) -> str:
    if user.is_platform_admin:
        return "dashboard:home"
    ordered = [
        ("reports.view", "dashboard:home"),
        ("licenses.view", "dashboard:licenses"),
        ("customers.view", "dashboard:customers"),
        ("devices.view", "dashboard:activations"),
        ("partners.view", "dashboard:partners"),
        ("notifications.view", "dashboard:notifications"),
        ("updates.view", "dashboard:releases"),
        ("audit.view", "dashboard:audit"),
    ]
    for permission, url_name in ordered:
        if user.has_perm_code(permission):
            return url_name
    return "dashboard:profile"


class PermissionRequiredMixin(LoginRequiredMixin):
    permission_required: str | tuple[str, ...] = ()
    raise_exception = True
    any_permission = False

    def get_permission_required(self):
        if isinstance(self.permission_required, str):
            return (self.permission_required,) if self.permission_required else ()
        return tuple(self.permission_required)

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(
                request.get_full_path(),
                self.get_login_url(),
                self.get_redirect_field_name(),
            )
        permissions = self.get_permission_required()
        if permissions:
            check = request.user.has_any_perm if self.any_permission else None
            if check:
                allowed = check(*permissions)
            else:
                allowed = all(request.user.has_perm_code(code) for code in permissions)
            if not allowed:
                raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class StepUpRequiredMixin:
    step_up_url = "dashboard:step_up"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.stepup_is_fresh:
            if request.method == "POST" and not request.FILES:
                request.session["_stepup_pending"] = {
                    "path": request.get_full_path(),
                    "method": "POST",
                    "fields": {
                        key: value
                        for key, value in request.POST.items()
                        if key != "csrfmiddlewaretoken"
                    },
                    "ts": time.time(),
                }
            messages.warning(request, _("Please re-authenticate to continue with this sensitive action."))
            return redirect(f"{reverse(self.step_up_url)}?next={request.get_full_path()}")
        return super().dispatch(request, *args, **kwargs)


def step_up_required(view_func):
    @wraps(view_func)
    def inner(request, *args, **kwargs):
        if request.user.is_authenticated and not request.user.stepup_is_fresh:
            if request.method == "POST" and not request.FILES:
                request.session["_stepup_pending"] = {
                    "path": request.get_full_path(),
                    "method": "POST",
                    "fields": {
                        key: value
                        for key, value in request.POST.items()
                        if key != "csrfmiddlewaretoken"
                    },
                    "ts": time.time(),
                }
            messages.warning(request, _("Please re-authenticate to continue with this sensitive action."))
            return redirect(f"{reverse('dashboard:step_up')}?next={request.get_full_path()}")
        return view_func(request, *args, **kwargs)

    return inner


def safe_next(request, fallback_name="dashboard:home") -> str:
    candidate = request.GET.get("next") or request.POST.get("next") or ""
    if candidate and url_has_allowed_host_and_scheme(candidate, allowed_hosts={request.get_host()}):
        return candidate
    return reverse(fallback_name)
