from __future__ import annotations

import json
from datetime import date, datetime
from uuid import UUID

from django.core.serializers.json import DjangoJSONEncoder

from audit.models import AuditLog


def _safe(value):
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder))


def snapshot(instance, fields: list[str] | None = None) -> dict:
    if instance is None:
        return {}
    result = {}
    names = fields or [field.name for field in instance._meta.fields]
    for name in names:
        try:
            value = getattr(instance, name)
        except Exception:
            continue
        if isinstance(value, (date, datetime, UUID)):
            value = str(value)
        result[name] = value
    return _safe(result)


def log_action(
    *,
    actor=None,
    action: str,
    entity_type: str,
    entity_id: str = "",
    summary: str = "",
    before: dict | None = None,
    after: dict | None = None,
    request=None,
    partner=None,
    result: str = "success",
) -> AuditLog:
    ip = None
    user_agent = ""
    if request is not None:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        ip = forwarded.split(",")[0].strip() if forwarded else request.META.get("REMOTE_ADDR")
        user_agent = request.META.get("HTTP_USER_AGENT", "")[:400]
    if partner is None and actor is not None and getattr(actor, "is_partner_user", False):
        partner = actor.partner
    return AuditLog.objects.create(
        actor=actor if getattr(actor, "pk", None) else None,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        summary=summary[:400],
        before=_safe(before) if before else None,
        after=_safe(after) if after else None,
        ip_address=ip,
        user_agent=user_agent,
        result=result,
        partner=partner,
    )
