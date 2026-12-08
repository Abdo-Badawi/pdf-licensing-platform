from __future__ import annotations

import base64
import io
import time
from datetime import timedelta
from urllib.parse import urlencode

import qrcode
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import activate, gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from accounts.mfa import generate_totp_secret, totp_provisioning_uri, verify_totp
from accounts.models import (
    AccountInvitation,
    AdminSession,
    LoginEvent,
    PasswordResetToken,
    User,
)
from audit.services import log_action
from dashboard.decorators import landing_url_name, safe_next
from dashboard.forms import (
    LoginForm,
    MfaForm,
    PasswordChangeForm,
    PasswordResetConfirmForm,
    PasswordResetRequestForm,
    SetPasswordForm,
    StepUpForm,
)


def client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def _login_account_key(identifier, suffix):
    return f"login:acct:{suffix}:{identifier.lower()[:120]}"


def _login_ip_key(ip, suffix):
    return f"login:ip:{suffix}:{ip or 'unknown'}"


def _is_locked(identifier, ip) -> bool:
    return bool(
        cache.get(_login_account_key(identifier, "lock")) or cache.get(_login_ip_key(ip, "lock"))
    )


def _increment(key, limit, window):
    try:
        count = cache.incr(key)
    except ValueError:
        cache.add(key, 1, timeout=window)
        count = cache.get(key, 1)
    if count and count >= limit:
        cache.set(key.replace(":count:", ":lock:"), True, timeout=window)
    return count


def _register_failure(identifier, ip):
    _increment(_login_account_key(identifier, "count"), settings.LOGIN_MAX_FAILURES, settings.LOGIN_LOCKOUT_SECONDS)
    _increment(_login_ip_key(ip, "count"), settings.LOGIN_IP_MAX_FAILURES, settings.LOGIN_LOCKOUT_SECONDS)


def _clear_failures(identifier, ip):
    cache.delete(_login_account_key(identifier, "lock"))
    cache.delete(_login_account_key(identifier, "count"))
    cache.delete(_login_ip_key(ip, "lock"))
    cache.delete(_login_ip_key(ip, "count"))


def _cycle_session(request):
    old_key = request.session.session_key
    request.session.cycle_key()
    if old_key:
        AdminSession.objects.filter(session_key=old_key).update(session_key=request.session.session_key)


def _register_session(request, user):
    request.session.cycle_key()
    AdminSession.objects.create(
        user=user,
        session_key=request.session.session_key,
        ip_address=client_ip(request),
        user_agent=request.META.get("HTTP_USER_AGENT", "")[:400],
    )
    request.session["_session_started"] = timezone.now().timestamp()
    request.session["_last_activity"] = timezone.now().timestamp()


@never_cache
@require_http_methods(["GET", "POST"])
def login_view(request):
    if request.user.is_authenticated:
        return redirect(landing_url_name(request.user))
    form = LoginForm(request.POST or None)
    error = None
    if request.method == "POST" and form.is_valid():
        identifier = form.cleaned_data["username"].strip()
        password = form.cleaned_data["password"]
        ip = client_ip(request)
        if _is_locked(identifier, ip):
            error = _("Too many failed sign-in attempts. Please try again later.")
            LoginEvent.objects.create(
                email_attempted=identifier[:254],
                success=False,
                reason="locked",
                ip_address=ip,
                user_agent=request.META.get("HTTP_USER_AGENT", "")[:400],
            )
        else:
            user = authenticate(request, username=identifier, password=password)
            if user is None:
                _register_failure(identifier, ip)
                LoginEvent.objects.create(
                    email_attempted=identifier[:254],
                    success=False,
                    reason="invalid_credentials",
                    ip_address=ip,
                    user_agent=request.META.get("HTTP_USER_AGENT", "")[:400],
                )
                error = _("Invalid email/username or password.")
            else:
                _clear_failures(identifier, ip)
                login(request, user)
                _register_session(request, user)
                request.session["_mfa_verified"] = not user.mfa_enabled
                LoginEvent.objects.create(
                    user=user,
                    email_attempted=identifier[:254],
                    success=True,
                    reason="mfa_required" if user.mfa_enabled else "ok",
                    ip_address=ip,
                    user_agent=request.META.get("HTTP_USER_AGENT", "")[:400],
                )
                log_action(
                    actor=user,
                    action="auth.login",
                    entity_type="account",
                    entity_id=str(user.id),
                    summary="Dashboard login",
                    request=request,
                )
                if user.mfa_enabled:
                    return redirect("dashboard:mfa_verify")
                user.touch_stepup()
                if user.must_change_password:
                    return redirect("dashboard:password_change")
                if user.mfa_required and not user.mfa_enabled:
                    return redirect("dashboard:mfa_setup")
                return redirect(landing_url_name(user))
    context = {"form": form, "error": error, "timeout": request.GET.get("timeout", "")}
    return render(request, "auth/login.html", context)


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def mfa_verify_view(request):
    if not request.user.mfa_enabled:
        return redirect(landing_url_name(request.user))
    if request.session.get("_mfa_verified"):
        return redirect(landing_url_name(request.user))
    form = MfaForm(request.POST or None)
    error = None
    if request.method == "POST" and form.is_valid():
        code = form.cleaned_data["code"].strip()
        ip = client_ip(request)
        if _is_locked(request.user.email, ip):
            error = _("Too many failed codes. Please try again later.")
        else:
            secret = request.user.get_mfa_secret()
            ok = verify_totp(secret, code) or request.user.consume_recovery_code(code)
            if ok:
                _clear_failures(request.user.email, ip)
                request.session["_mfa_verified"] = True
                _cycle_session(request)
                request.user.touch_stepup()
                LoginEvent.objects.create(
                    user=request.user,
                    email_attempted=request.user.email,
                    success=True,
                    reason="mfa_ok",
                    ip_address=ip,
                    user_agent=request.META.get("HTTP_USER_AGENT", "")[:400],
                )
                log_action(
                    actor=request.user,
                    action="auth.mfa",
                    entity_type="account",
                    entity_id=str(request.user.id),
                    summary="MFA verified",
                    request=request,
                )
                if request.user.must_change_password:
                    return redirect("dashboard:password_change")
                return redirect(landing_url_name(request.user))
            _register_failure(request.user.email, ip)
            error = _("The authentication code is incorrect.")
    return render(request, "auth/mfa_verify.html", {"form": form, "error": error, "auth_shell": True})


def _qr_data_uri(text: str) -> str:
    image = qrcode.make(text)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def mfa_setup_view(request):
    if request.user.mfa_enabled:
        return redirect("dashboard:profile")
    secret = request.session.get("_mfa_setup_secret")
    if not secret:
        secret = generate_totp_secret()
        request.session["_mfa_setup_secret"] = secret
    form = MfaForm(request.POST or None)
    error = None
    recovery_codes = None
    if request.method == "POST" and form.is_valid():
        if verify_totp(secret, form.cleaned_data["code"]):
            request.user.set_mfa_secret(secret)
            request.user.mfa_enabled = True
            recovery_codes = request.user.generate_recovery_codes()
            request.user.save()
            request.session.pop("_mfa_setup_secret", None)
            request.session["_mfa_verified"] = True
            request.session["_recovery_codes_once"] = recovery_codes
            AdminSession.objects.filter(user=request.user, revoked_at__isnull=True).exclude(
                session_key=request.session.session_key
            ).update(revoked_at=timezone.now())
            log_action(
                actor=request.user,
                action="auth.mfa_enabled",
                entity_type="account",
                entity_id=str(request.user.id),
                summary="MFA enabled",
                request=request,
            )
            messages.success(request, _("Two-factor authentication is now enabled."))
        else:
            error = _("The authentication code is incorrect.")
    provisioning = totp_provisioning_uri(secret, request.user.email)
    return render(
        request,
        "auth/mfa_setup.html",
        {
            "form": form,
            "error": error,
            "secret": secret,
            "qr": _qr_data_uri(provisioning),
            "provisioning_uri": provisioning,
            "recovery_codes": recovery_codes,
        },
    )


@login_required
@require_POST
def mfa_disable_view(request):
    if not request.user.stepup_is_fresh:
        return redirect(f"{reverse('dashboard:step_up')}?next={reverse('dashboard:profile')}")
    request.user.mfa_enabled = False
    request.user.mfa_secret_encrypted = ""
    request.user.mfa_recovery_codes = []
    request.user.save()
    AdminSession.objects.filter(user=request.user, revoked_at__isnull=True).exclude(
        session_key=request.session.session_key
    ).update(revoked_at=timezone.now())
    log_action(
        actor=request.user,
        action="auth.mfa_disabled",
        entity_type="account",
        entity_id=str(request.user.id),
        summary="MFA disabled",
        request=request,
    )
    messages.success(request, _("Two-factor authentication has been disabled."))
    return redirect("dashboard:profile")


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def step_up_view(request):
    form = StepUpForm(request.POST or None)
    error = None
    if request.method == "POST" and form.is_valid():
        user = authenticate(request, username=request.user.email, password=form.cleaned_data["password"])
        if user is None:
            error = _("The password is incorrect.")
        elif request.user.mfa_enabled and not verify_totp(
            request.user.get_mfa_secret(), form.cleaned_data.get("code", "")
        ):
            error = _("The authentication code is incorrect.")
        else:
            request.user.touch_stepup()
            log_action(
                actor=request.user,
                action="auth.step_up",
                entity_type="account",
                entity_id=str(request.user.id),
                summary="Step-up re-authentication",
                request=request,
            )
            pending = request.session.pop("_stepup_pending", None)
            if (
                pending
                and pending.get("method") == "POST"
                and time.time() - float(pending.get("ts", 0)) <= 600
            ):
                return render(
                    request,
                    "auth/step_up_resume.html",
                    {
                        "action": pending["path"],
                        "fields": pending["fields"],
                    },
                )
            return redirect(safe_next(request))
    return render(request, "auth/step_up.html", {"form": form, "error": error})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def password_change_view(request):
    form = PasswordChangeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not request.user.check_password(form.cleaned_data["current_password"]):
            form.add_error("current_password", _("The current password is incorrect."))
        else:
            request.user.set_password(form.cleaned_data["new_password"])
            request.user.must_change_password = False
            request.user.last_password_change = timezone.now()
            request.user.save()
            # Revoke every other dashboard session.
            current_key = request.session.session_key
            others = AdminSession.objects.filter(user=request.user, revoked_at__isnull=True).exclude(
                session_key=current_key
            )
            for other in others:
                other.revoked_at = timezone.now()
                other.save(update_fields=["revoked_at"])
            _cycle_session(request)
            request.user.touch_stepup()
            log_action(
                actor=request.user,
                action="auth.password_changed",
                entity_type="account",
                entity_id=str(request.user.id),
                summary="Password changed; other sessions revoked",
                request=request,
            )
            messages.success(request, _("Your password has been changed."))
            return redirect(landing_url_name(request.user))
    return render(request, "auth/password_change.html", {"form": form})


@require_http_methods(["GET", "POST"])
def password_reset_request_view(request):
    form = PasswordResetRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        email = form.cleaned_data["email"].strip()
        user = User.objects.filter(email__iexact=email, is_active=True, disabled_at__isnull=True).first()
        if user:
            PasswordResetToken.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
            token, raw = PasswordResetToken.issue(user)
            url = request.build_absolute_uri(
                reverse("dashboard:password_reset_confirm", kwargs={"token": raw})
            )
            send_mail(
                _("Reset your PDF Licensing password"),
                _("Use this single-use link within 2 hours: %(url)s") % {"url": url},
                settings.DEFAULT_FROM_EMAIL,
                [user.email],
            )
        messages.success(
            request,
            _("If an account exists for that email, a reset link has been sent."),
        )
        return redirect("dashboard:login")
    return render(request, "auth/password_reset_request.html", {"form": form})


@require_http_methods(["GET", "POST"])
def password_reset_confirm_view(request, token):
    from hashlib import sha256

    token_obj = PasswordResetToken.objects.filter(token_hash=sha256(token.encode()).hexdigest()).first()
    if not token_obj or not token_obj.is_valid:
        messages.error(request, _("This reset link is invalid or has expired."))
        return redirect("dashboard:login")
    form = PasswordResetConfirmForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            token_obj.user.set_password(form.cleaned_data["new_password"])
            token_obj.user.must_change_password = False
            token_obj.user.save()
            token_obj.used_at = timezone.now()
            token_obj.save(update_fields=["used_at"])
            AdminSession.objects.filter(user=token_obj.user, revoked_at__isnull=True).update(
                revoked_at=timezone.now()
            )
        log_action(
            actor=token_obj.user,
            action="auth.password_reset",
            entity_type="account",
            entity_id=str(token_obj.user.id),
            summary="Password reset completed",
            request=request,
        )
        messages.success(request, _("Your password has been reset. Please sign in."))
        return redirect("dashboard:login")
    return render(request, "auth/password_reset_confirm.html", {"form": form})


@require_http_methods(["GET", "POST"])
def invite_accept_view(request, token):
    from hashlib import sha256

    invitation = AccountInvitation.objects.filter(token_hash=sha256(token.encode()).hexdigest()).first()
    if not invitation or not invitation.is_valid:
        messages.error(request, _("This invitation is invalid or has expired."))
        return redirect("dashboard:login")
    form = SetPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = invitation.user
        user.set_password(form.cleaned_data["new_password"])
        user.must_change_password = False
        user.is_active = True
        user.save()
        invitation.used_at = timezone.now()
        invitation.save(update_fields=["used_at"])
        log_action(
            actor=user,
            action="auth.invitation_accepted",
            entity_type="account",
            entity_id=str(user.id),
            summary="Invitation accepted",
            request=request,
        )
        messages.success(request, _("Your account is ready. Please sign in."))
        return redirect("dashboard:login")
    return render(request, "auth/invite_accept.html", {"form": form, "invitation": invitation})


@login_required
@require_POST
def logout_view(request):
    AdminSession.objects.filter(session_key=request.session.session_key).update(revoked_at=timezone.now())
    log_action(
        actor=request.user,
        action="auth.logout",
        entity_type="account",
        entity_id=str(request.user.id),
        summary="Dashboard logout",
        request=request,
    )
    logout(request)
    return redirect("dashboard:login")


@login_required
@require_http_methods(["GET", "POST"])
def profile_view(request):
    if request.method == "POST":
        request.user.timezone = request.POST.get("timezone", request.user.timezone)[:64]
        request.user.phone = request.POST.get("phone", request.user.phone)[:40]
        request.user.save(update_fields=["timezone", "phone", "updated_at"])
        messages.success(request, _("Profile updated."))
        return redirect("dashboard:profile")
    sessions = AdminSession.objects.filter(user=request.user, revoked_at__isnull=True).order_by("-last_activity")
    login_events = LoginEvent.objects.filter(user=request.user).order_by("-created_at")[:20]
    recovery_codes = request.session.pop("_recovery_codes_once", None)
    return render(
        request,
        "auth/profile.html",
        {
            "sessions": sessions,
            "login_events": login_events,
            "recovery_codes": recovery_codes,
            "current_session_key": request.session.session_key,
        },
    )


@login_required
@require_POST
def revoke_session_view(request, session_id):
    session_obj = get_object_or_404(AdminSession, id=session_id, user=request.user)
    session_obj.revoked_at = timezone.now()
    session_obj.save(update_fields=["revoked_at"])
    log_action(
        actor=request.user,
        action="auth.session_revoked",
        entity_type="account_session",
        entity_id=str(session_obj.id),
        summary="Session revoked",
        request=request,
    )
    if session_obj.session_key == request.session.session_key:
        logout(request)
        return redirect("dashboard:login")
    messages.success(request, _("Session revoked."))
    return redirect("dashboard:profile")


@require_http_methods(["GET", "POST"])
def set_language_view(request):
    language = request.POST.get("language") or request.GET.get("language")
    next_url = request.POST.get("next") or request.GET.get("next") or "/"
    if not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = "/"
    response = redirect(next_url)
    if language in dict(settings.LANGUAGES):
        request.session["_language"] = language
        activate(language)
        response.set_cookie(
            settings.LANGUAGE_COOKIE_NAME,
            language,
            max_age=365 * 24 * 60 * 60,
            samesite="Lax",
            secure=not settings.DEBUG,
        )
    return response


def csrf_failure(request, reason=""):
    return render(request, "errors/403.html", {"reason": reason}, status=403)
