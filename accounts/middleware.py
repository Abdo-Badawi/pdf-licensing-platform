from __future__ import annotations

from django.conf import settings
from django.contrib.auth import logout
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone

from accounts.models import AdminSession


class SessionTimeoutMiddleware:
    """Idle/absolute session timeouts, server-side session registry and forced logout."""

    ALLOWED_WHEN_PASSWORD_CHANGE = {
        "dashboard:password_change",
        "dashboard:logout",
        "dashboard:set_language",
        "dashboard:mfa_setup",
        "dashboard:mfa_verify",
        "dashboard:step_up",
    }
    ALLOWED_WHEN_MFA_SETUP = {
        "dashboard:mfa_setup",
        "dashboard:logout",
        "dashboard:set_language",
        "dashboard:password_change",
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # The device API is intentionally session-free. A browser session must
        # never influence a device request (and vice versa).
        if request.path.startswith("/api/"):
            return self.get_response(request)
        if request.user.is_authenticated:
            response = self._handle(request)
            if response is not None:
                return response
        return self.get_response(request)

    def _handle(self, request):
        now = timezone.now()
        session = request.session
        if session.get("_session_started") is None:
            session["_session_started"] = now.timestamp()

        last_activity = session.get("_last_activity")
        if last_activity and now.timestamp() - float(last_activity) > settings.SESSION_IDLE_TIMEOUT_S:
            return self._timeout(request, "idle")

        absolute_limit = (
            settings.SESSION_ADMIN_ABSOLUTE_TIMEOUT_S
            if request.user.is_platform_admin
            else settings.SESSION_ABSOLUTE_TIMEOUT_S
        )
        if now.timestamp() - float(session["_session_started"]) > absolute_limit:
            return self._timeout(request, "absolute")

        session["_last_activity"] = now.timestamp()

        admin_session, _ = AdminSession.objects.get_or_create(
            session_key=session.session_key,
            defaults={
                "user": request.user,
                "ip_address": self._ip(request),
                "user_agent": request.META.get("HTTP_USER_AGENT", "")[:400],
            },
        )
        if admin_session.user_id != request.user.id or admin_session.revoked_at is not None:
            return self._timeout(request, "revoked")
        AdminSession.objects.filter(pk=admin_session.pk).update(last_activity=now)

        if request.user.is_disabled:
            return self._timeout(request, "disabled")

        try:
            from django.urls import resolve

            match = resolve(request.path_info)
            url_name = match.view_name or match.url_name or ""
        except Exception:
            url_name = getattr(request.resolver_match, "url_name", "") if request.resolver_match else ""
        if request.user.must_change_password and url_name not in self.ALLOWED_WHEN_PASSWORD_CHANGE:
            return redirect("dashboard:password_change")

        if request.user.mfa_required and not request.user.mfa_enabled:
            if url_name not in self.ALLOWED_WHEN_MFA_SETUP:
                return redirect("dashboard:mfa_setup")

        if request.user.mfa_enabled and not session.get("_mfa_verified"):
            # Password step completed but TOTP not verified yet.
            if url_name not in {"dashboard:mfa_verify", "dashboard:logout", "dashboard:set_language"}:
                return redirect("dashboard:mfa_verify")
        return None

    @staticmethod
    def _ip(request):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.META.get("REMOTE_ADDR")

    def _timeout(self, request, reason):
        try:
            AdminSession.objects.filter(session_key=request.session.session_key).update(revoked_at=timezone.now())
        except Exception:
            pass
        logout(request)
        return redirect(f"{reverse('dashboard:login')}?timeout={reason}")


class ViewOnlyGuardMiddleware:
    """Reject state-changing dashboard requests from accounts with no write permission.

    Individual views still enforce their exact permission; this is a defence in
    depth net for a true view-only account.
    """

    EXEMPT_PREFIXES = (
        "/api/",
        "/accounts/login/",
        "/accounts/logout/",
        "/accounts/mfa/",
        "/accounts/password/",
        "/accounts/step-up/",
        "/accounts/profile/",
        "/i18n/",
        "/static/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            request.user.is_authenticated
            and request.method not in {"GET", "HEAD", "OPTIONS", "TRACE"}
            and not request.path.startswith(self.EXEMPT_PREFIXES)
            and not request.user.is_platform_admin
        ):
            has_write = request.user.granted_permissions.filter(permission__is_write=True).exists()
            if not has_write:
                from django.core.exceptions import PermissionDenied

                raise PermissionDenied("View-only accounts cannot perform write actions")
        return self.get_response(request)


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault("Content-Security-Policy", settings.CSP_POLICY)
        response.setdefault("X-Content-Type-Options", "nosniff")
        response.setdefault("Referrer-Policy", "same-origin")
        response.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        if request.path.startswith("/api/"):
            response.setdefault("Cache-Control", "no-store")
        elif request.user.is_authenticated:
            response.setdefault("Cache-Control", "private, no-store")
        return response
