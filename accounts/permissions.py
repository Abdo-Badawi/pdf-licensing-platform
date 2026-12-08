from __future__ import annotations

from dataclasses import dataclass

from django.core.exceptions import PermissionDenied
from django.db.models import Q

from accounts.models import User


@dataclass(frozen=True)
class PermissionDef:
    code: str
    area: str
    action: str
    name_en: str
    name_ar: str
    is_write: bool = False
    sort: int = 0


PERMISSION_DEFINITIONS: list[PermissionDef] = [
    PermissionDef("partners.view", "partners", "view", "View partners", "عرض الشركاء", False, 10),
    PermissionDef("partners.create", "partners", "create", "Create partners", "إنشاء شركاء", True, 11),
    PermissionDef("partners.edit", "partners", "edit", "Edit partners", "تعديل الشركاء", True, 12),
    PermissionDef("partners.archive", "partners", "archive", "Archive partners", "أرشفة الشركاء", True, 13),
    PermissionDef("partners.import_export", "partners", "import_export", "Import/export partners", "استيراد/تصدير الشركاء", True, 14),
    PermissionDef("customers.view", "customers", "view", "View customers", "عرض العملاء", False, 20),
    PermissionDef("customers.create", "customers", "create", "Create customers", "إنشاء عملاء", True, 21),
    PermissionDef("customers.edit", "customers", "edit", "Edit customers", "تعديل العملاء", True, 22),
    PermissionDef("customers.archive", "customers", "archive", "Archive customers", "أرشفة العملاء", True, 23),
    PermissionDef("customers.import_export", "customers", "import_export", "Import/export customers", "استيراد/تصدير العملاء", True, 24),
    PermissionDef("customers.view_contact", "customers", "view_contact", "View customer contact details", "عرض بيانات اتصال العملاء", False, 25),
    PermissionDef("licenses.view", "licenses", "view", "View licenses", "عرض التراخيص", False, 30),
    PermissionDef("licenses.create", "licenses", "create", "Create licenses", "إنشاء تراخيص", True, 31),
    PermissionDef("licenses.edit", "licenses", "edit", "Edit licenses", "تعديل التراخيص", True, 32),
    PermissionDef("licenses.extend", "licenses", "extend", "Extend licenses", "تمديد التراخيص", True, 33),
    PermissionDef("licenses.suspend", "licenses", "suspend", "Suspend/resume licenses", "تعليق/استئناف التراخيص", True, 34),
    PermissionDef("licenses.revoke", "licenses", "revoke", "Revoke licenses", "إلغاء التراخيص", True, 35),
    PermissionDef("licenses.replace", "licenses", "replace", "Replace licenses", "استبدال التراخيص", True, 36),
    PermissionDef("license_codes.view", "license_codes", "view", "View activation codes", "عرض رموز التفعيل", False, 40),
    PermissionDef("license_codes.copy", "license_codes", "copy", "Copy activation codes", "نسخ رموز التفعيل", True, 41),
    PermissionDef("license_codes.export", "license_codes", "export", "Export activation codes", "تصدير رموز التفعيل", True, 42),
    PermissionDef("devices.view", "devices", "view", "View activations/devices", "عرض التفعيلات/الأجهزة", False, 50),
    PermissionDef("devices.edit", "devices", "edit", "Rename devices", "إعادة تسمية الأجهزة", True, 50),
    PermissionDef("devices.block", "devices", "block", "Block devices", "حظر الأجهزة", True, 51),
    PermissionDef("devices.release", "devices", "release", "Release activations", "تحرير التفعيلات", True, 52),
    PermissionDef("devices.view_identifiers", "devices", "view_identifiers", "View raw device identifiers", "عرض معرفات الأجهزة الخام", False, 53),
    PermissionDef("reactivation.view", "reactivation", "view", "View reactivation requests", "عرض طلبات إعادة التفعيل", False, 60),
    PermissionDef("reactivation.approve", "reactivation", "approve", "Approve reactivation requests", "الموافقة على طلبات إعادة التفعيل", True, 61),
    PermissionDef("reactivation.reject", "reactivation", "reject", "Reject reactivation requests", "رفض طلبات إعادة التفعيل", True, 62),
    PermissionDef("notifications.view", "notifications", "view", "View notifications", "عرض الإشعارات", False, 70),
    PermissionDef("notifications.create", "notifications", "create", "Compose notifications", "إنشاء الإشعارات", True, 71),
    PermissionDef("notifications.send", "notifications", "send", "Send notifications", "إرسال الإشعارات", True, 72),
    PermissionDef("updates.view", "updates", "view", "View app updates", "عرض تحديثات التطبيق", False, 80),
    PermissionDef("updates.upload", "updates", "upload", "Upload app updates", "رفع تحديثات التطبيق", True, 81),
    PermissionDef("updates.publish", "updates", "publish", "Publish/withdraw updates", "نشر/سحب التحديثات", True, 82),
    PermissionDef("reports.view", "reports", "view", "View reports", "عرض التقارير", False, 90),
    PermissionDef("reports.export", "reports", "export", "Export reports and data", "تصدير التقارير والبيانات", True, 91),
    PermissionDef("audit.view", "audit", "view", "View audit logs", "عرض سجلات التدقيق", False, 100),
    PermissionDef("audit.export", "audit", "export", "Export audit logs", "تصدير سجلات التدقيق", True, 101),
    PermissionDef("settings.view", "settings", "view", "View settings", "عرض الإعدادات", False, 110),
    PermissionDef("settings.modify", "settings", "modify", "Modify settings", "تعديل الإعدادات", True, 111),
    PermissionDef("accounts.create", "accounts", "create", "Create accounts", "إنشاء الحسابات", True, 120),
    PermissionDef("accounts.edit", "accounts", "edit", "Edit accounts and permissions", "تعديل الحسابات والصلاحيات", True, 121),
    PermissionDef("accounts.disable", "accounts", "disable", "Disable accounts", "تعطيل الحسابات", True, 122),
]

TEMPLATES = {
    "super_admin": [item.code for item in PERMISSION_DEFINITIONS],
    "license_manager": [
        "customers.view", "customers.view_contact",
        "licenses.view", "licenses.create", "licenses.edit", "licenses.extend",
        "licenses.suspend", "licenses.revoke", "licenses.replace",
        "license_codes.view", "license_codes.copy",
        "devices.view", "devices.view_identifiers", "devices.edit", "devices.release", "devices.block",
        "reactivation.view", "reactivation.approve", "reactivation.reject",
        "reports.view",
    ],
    "support_agent": [
        "customers.view", "customers.view_contact", "customers.create", "customers.edit",
        "licenses.view", "license_codes.view", "license_codes.copy",
        "devices.view", "reactivation.view", "notifications.view", "reports.view",
    ],
    "update_manager": ["updates.view", "updates.upload", "updates.publish", "reports.view"],
    "viewer": [item.code for item in PERMISSION_DEFINITIONS if not item.is_write],
    "partner_viewer": [
        "customers.view", "licenses.view", "devices.view", "reports.view",
    ],
    "partner_manager": [
        "customers.view", "customers.create", "customers.edit",
        "licenses.view", "licenses.create", "devices.view", "reports.view",
    ],
    "notification_manager": ["customers.view", "notifications.view", "notifications.create", "notifications.send"],
}


def ensure_permissions() -> None:
    from accounts.models import Permission, RoleTemplate

    for item in PERMISSION_DEFINITIONS:
        Permission.objects.update_or_create(
            code=item.code,
            defaults={
                "area": item.area,
                "action": item.action,
                "name_en": item.name_en,
                "name_ar": item.name_ar,
                "is_write": item.is_write,
                "sort_order": item.sort,
            },
        )
    for name, codes in TEMPLATES.items():
        pretty = name.replace("_", " ").title()
        template, created = RoleTemplate.objects.get_or_create(
            name_en=pretty,
            defaults={"name_ar": pretty, "is_system": True},
        )
        if created:
            template.permissions.set(Permission.objects.filter(code__in=codes))
        template.is_system = True
        template.save(update_fields=["is_system"])


def scoped_partners(user: User):
    from partners.models import Partner

    queryset = Partner.objects.all()
    if user.is_platform_admin:
        return queryset
    if user.is_partner_user:
        return queryset.filter(id=user.partner_id) if user.partner_id else queryset.none()
    scope_ids = user.partner_scope_ids
    if scope_ids:
        return queryset.filter(id__in=scope_ids)
    return queryset


def scoped_customers(user: User):
    from customers.models import Customer

    queryset = Customer.objects.select_related("partner")
    if user.is_platform_admin:
        return queryset
    if user.is_partner_user:
        return queryset.filter(partner_id=user.partner_id) if user.partner_id else queryset.none()
    scope_ids = user.partner_scope_ids
    if scope_ids:
        return queryset.filter(partner_id__in=scope_ids)
    return queryset


def scoped_licenses(user: User):
    from licenses.models import License

    queryset = License.objects.select_related("customer", "customer__partner")
    if user.is_platform_admin:
        return queryset
    if user.is_partner_user:
        return queryset.filter(customer__partner_id=user.partner_id) if user.partner_id else queryset.none()
    scope_ids = user.partner_scope_ids
    if scope_ids:
        return queryset.filter(customer__partner_id__in=scope_ids)
    return queryset


def scoped_activations(user: User):
    from licenses.models import Activation

    queryset = Activation.objects.select_related("license", "license__customer", "license__customer__partner")
    if user.is_platform_admin:
        return queryset
    if user.is_partner_user:
        return queryset.filter(license__customer__partner_id=user.partner_id) if user.partner_id else queryset.none()
    scope_ids = user.partner_scope_ids
    if scope_ids:
        return queryset.filter(license__customer__partner_id__in=scope_ids)
    return queryset


def scoped_reactivations(user: User):
    from licenses.models import ReactivationRequest

    queryset = ReactivationRequest.objects.select_related("license", "license__customer")
    if user.is_platform_admin:
        return queryset
    if user.is_partner_user:
        return queryset.filter(license__customer__partner_id=user.partner_id) if user.partner_id else queryset.none()
    scope_ids = user.partner_scope_ids
    if scope_ids:
        return queryset.filter(license__customer__partner_id__in=scope_ids)
    return queryset


def scoped_notifications(user: User):
    from notifications.models import Notification

    if user.is_platform_admin:
        return Notification.objects.all()
    scope_ids = user.partner_scope_ids
    if user.is_partner_user or scope_ids:
        query = Q(created_by=user) | Q(audience=Notification.Audience.ALL_CUSTOMERS)
        for partner_id in scope_ids:
            query |= Q(audience_ids__contains=[str(partner_id)])
        return Notification.objects.filter(query).distinct()
    return Notification.objects.all()


def scoped_audit(user: User):
    from audit.models import AuditLog

    if user.is_platform_admin:
        return AuditLog.objects.all()
    if user.is_partner_user:
        return AuditLog.objects.filter(Q(partner_id=user.partner_id) | Q(actor=user))
    scope_ids = user.partner_scope_ids
    if scope_ids:
        return AuditLog.objects.filter(Q(partner_id__in=scope_ids) | Q(actor=user))
    return AuditLog.objects.all()


def _object_partner_id(obj):
    from partners.models import Partner

    if isinstance(obj, Partner):
        return obj.id
    if hasattr(obj, "partner_id"):
        return obj.partner_id
    if hasattr(obj, "customer") and hasattr(obj.customer, "partner_id"):
        return obj.customer.partner_id
    if hasattr(obj, "license"):
        return obj.license.customer.partner_id
    return None


def assert_scoped(user: User, obj) -> None:
    """Object-level guard for detail views (defence in depth on top of scoped querysets)."""
    if user.is_platform_admin:
        return
    partner_id = _object_partner_id(obj)
    if user.is_partner_user:
        if partner_id != user.partner_id:
            raise PermissionDenied("Object is outside your scope")
        return
    scope_ids = user.partner_scope_ids
    if scope_ids and partner_id not in scope_ids:
        raise PermissionDenied("Object is outside your scope")
