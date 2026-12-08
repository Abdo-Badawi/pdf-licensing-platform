from __future__ import annotations

from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import get_language

from accounts.permissions import scoped_activations, scoped_customers, scoped_licenses
from platform_settings.services import all_settings


def platform_context(request):
    user = getattr(request, "user", None)
    lang = get_language() or "en"
    context = {
        "current_language": lang,
        "is_rtl": lang == "ar",
        "brand_name": _("PDF Licensing"),
        "platform_settings": all_settings() if user and user.is_authenticated else {},
    }
    if not user or not user.is_authenticated:
        return context

    def item(label, url_name, permission=None, icon=""):
        if permission and not user.has_perm_code(permission):
            return None
        return {"label": label, "url": reverse(url_name), "icon": icon, "active": False}

    nav = [
        item(_("Overview"), "dashboard:home", "reports.view", "grid"),
        item(_("Partners"), "dashboard:partners", "partners.view", "layers"),
        item(_("Customers"), "dashboard:customers", "customers.view", "users"),
        item(_("Licenses"), "dashboard:licenses", "licenses.view", "key"),
        item(_("Activations & Devices"), "dashboard:activations", "devices.view", "monitor"),
        item(_("Reactivation Requests"), "dashboard:reactivations", "reactivation.view", "refresh"),
        item(_("Expiring Licenses"), "dashboard:expiring", "licenses.view", "clock"),
        item(_("Notifications"), "dashboard:notifications", "notifications.view", "bell"),
        item(_("App Releases"), "dashboard:releases", "updates.view", "download"),
        item(_("Reports"), "dashboard:reports", "reports.view", "chart"),
        item(_("Activity Logs"), "dashboard:audit", "audit.view", "list"),
        item(_("Accounts & Roles"), "dashboard:accounts", "accounts.create", "shield"),
        item(_("System Settings"), "dashboard:settings", "settings.view", "settings"),
    ]
    nav = [entry for entry in nav if entry]
    current_path = request.path
    for entry in nav:
        entry["active"] = current_path == entry["url"] or (
            entry["url"] != reverse("dashboard:home") and current_path.startswith(entry["url"])
        )
    context.update(
        {
            "nav_items": nav,
            "sidebar_counts": {
                "customers": scoped_customers(user).count() if user.has_perm_code("customers.view") else 0,
                "licenses": scoped_licenses(user).count() if user.has_perm_code("licenses.view") else 0,
                "activations": scoped_activations(user).count() if user.has_perm_code("devices.view") else 0,
            },
        }
    )
    return context
