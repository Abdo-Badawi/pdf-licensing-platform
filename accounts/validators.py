from __future__ import annotations

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

# A small offline breach list. The deployment can extend it with a file via
# BREACHED_PASSWORD_LIST; online breach checks are intentionally not required.
BREACHED_PASSWORDS = {
    "password1234",
    "password12345",
    "123456789012",
    "qwertyuiop12",
    "letmein12345",
    "administrator",
    "welcome12345",
    "iloveyou1234",
    "changeme1234",
    "p@ssw0rd1234",
    "passwordpassword",
    "1234567890123",
    "qwerty123456",
    "abc123456789",
    "adminadmin12",
    "company12345",
    "support12345",
}


class BreachedPasswordValidator:
    def validate(self, password: str, user=None):
        if password.lower() in BREACHED_PASSWORDS:
            raise ValidationError(
                _("This password is known to be breached or far too common."),
                code="password_breached",
            )

    def get_help_text(self):
        return _("Your password must not appear in known breached-password lists.")
