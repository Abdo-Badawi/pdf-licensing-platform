from __future__ import annotations

import json
from datetime import timezone as dt_timezone
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django import template
from django.utils import timezone
from django.utils.dateformat import format as date_format
from django.utils.html import format_html
from django.utils.translation import gettext as _

register = template.Library()


@register.simple_tag
def can(user, code: str) -> bool:
    return bool(user and user.is_authenticated and user.has_perm_code(code))


@register.simple_tag
def tzdt(value, tz_name: str = "Africa/Cairo", fmt: str = "Y-m-d H:i"):
    if not value:
        return "—"
    try:
        tz = ZoneInfo(tz_name or "Africa/Cairo")
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("Africa/Cairo")
    if timezone.is_naive(value):
        value = timezone.make_aware(value, dt_timezone.utc)
    localized = timezone.localtime(value, tz)
    return format_html('<span dir="ltr">{}</span>', date_format(localized, fmt))


@register.simple_tag
def tzname(tz_name: str) -> str:
    return tz_name or "Africa/Cairo"


@register.filter
def duration(seconds) -> str:
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return "—"
    if seconds % 86400 == 0:
        days = seconds // 86400
        if days == 1:
            return _("1 day")
        return _("%(days)s days") % {"days": days}
    if seconds % 3600 == 0:
        hours = seconds // 3600
        if hours == 1:
            return _("1 hour")
        return _("%(hours)s hours") % {"hours": hours}
    return f"{seconds}s"


@register.filter
def days(seconds) -> str:
    try:
        return f"{int(seconds) // 86400}"
    except (TypeError, ValueError):
        return "—"


@register.filter
def status_label(value) -> str:
    labels = {
        "active": _("Active"),
        "pending": _("Pending"),
        "suspended": _("Suspended"),
        "revoked": _("Revoked"),
        "expired": _("Expired"),
        "released": _("Released"),
        "blocked": _("Blocked"),
        "archived": _("Archived"),
        "approved": _("Approved"),
        "rejected": _("Rejected"),
    }
    return labels.get(str(value).lower(), str(value))


@register.filter
def status_class(value) -> str:
    mapping = {
        "active": "success",
        "pending": "warning",
        "scheduled": "info",
        "draft": "neutral",
        "published": "success",
        "suspended": "warning",
        "revoked": "danger",
        "expired": "danger",
        "released": "neutral",
        "blocked": "danger",
        "archived": "neutral",
        "approved": "success",
        "rejected": "danger",
        "ok": "success",
        "denied": "danger",
        "error": "warning",
        "optional": "info",
        "mandatory": "danger",
        "withdrawn": "neutral",
        "cancelled": "neutral",
        "low": "neutral",
        "normal": "info",
        "high": "warning",
        "urgent": "danger",
    }
    return mapping.get(str(value).lower(), "neutral")


@register.filter
def jsonify(value) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


@register.simple_tag(takes_context=True)
def query_replace(context, **kwargs) -> str:
    request = context.get("request")
    if not request:
        return ""
    params = request.GET.copy()
    for key, value in kwargs.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    return "?" + params.urlencode() if params else ""


@register.filter
def get_item(mapping, key):
    if hasattr(mapping, "get"):
        return mapping.get(key)
    return None


@register.filter
def percent(part, total) -> str:
    try:
        part = float(part)
        total = float(total)
        if total <= 0:
            return "0%"
        return f"{part / total * 100:.0f}%"
    except (TypeError, ValueError):
        return "0%"


@register.filter
def initials(value) -> str:
    text = str(value or "").strip()
    if not text:
        return "?"
    parts = text.split()
    return "".join(part[0].upper() for part in parts[:2])


@register.filter
def widget_type(field) -> str:
    try:
        return field.field.widget.__class__.__name__.lower()
    except AttributeError:
        return ""


@register.filter
def is_checkbox(field) -> bool:
    from django.forms import CheckboxInput

    return isinstance(field.field.widget, CheckboxInput)


@register.filter
def page_window(page_obj, radius: int = 2):
    try:
        current = page_obj.number
        total = page_obj.paginator.num_pages
    except AttributeError:
        return []
    start = max(current - radius, 1)
    end = min(current + radius, total)
    return range(start, end + 1)
