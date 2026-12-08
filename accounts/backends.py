from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q


class EmailOrUsernameBackend(ModelBackend):
    """Single login form accepting either username or email, with identical errors."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        User = get_user_model()
        identifier = (username or kwargs.get("email") or "").strip()
        if not identifier or password is None:
            return None
        try:
            user = User.objects.get(Q(username__iexact=identifier) | Q(email__iexact=identifier))
        except User.DoesNotExist:
            User().set_password(password)  # constant-time-ish work for unknown users
            return None
        except User.MultipleObjectsReturned:
            return None
        if user.is_disabled:
            return None
        if user.is_partner_user and (not user.partner_id or user.partner.status != "active"):
            return None
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
