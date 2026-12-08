from __future__ import annotations

import logging
import uuid

from django.utils.translation import get_language
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

logger = logging.getLogger(__name__)

MESSAGES = {
    "INVALID_CODE": ("The activation code is invalid.", "رمز التفعيل غير صالح."),
    "LICENSE_EXPIRED": ("This license has expired.", "انتهت صلاحية هذا الترخيص."),
    "LICENSE_SUSPENDED": ("This license is suspended.", "تم تعليق هذا الترخيص."),
    "LICENSE_REVOKED": ("This license has been revoked.", "تم إلغاء هذا الترخيص."),
    "DEVICE_LIMIT_REACHED": (
        "License already in use. The device limit has been reached.",
        "الترخيص قيد الاستخدام بالفعل. تم الوصول إلى الحد الأقصى للأجهزة.",
    ),
    "REACTIVATION_PENDING": (
        "Your reactivation request is pending administrator review.",
        "طلب إعادة التفعيل الخاص بك قيد مراجعة المسؤول.",
    ),
    "REACTIVATION_REJECTED": (
        "Your reactivation request was rejected. Please contact support.",
        "تم رفض طلب إعادة التفعيل. يرجى التواصل مع الدعم.",
    ),
    "RATE_LIMITED": ("Too many requests. Try again later.", "طلبات كثيرة جدًا. حاول لاحقًا."),
    "INVALID_CHALLENGE": ("The challenge is invalid or expired.", "التحدي غير صالح أو منتهي الصلاحية."),
    "INVALID_PROOF": ("The request signature is invalid.", "توقيع الطلب غير صالح."),
    "IDEMPOTENCY_CONFLICT": (
        "The request ID was already used with different content.",
        "تم استخدام معرف الطلب مسبقًا بمحتوى مختلف.",
    ),
    "INCOMPATIBLE_API_VERSION": (
        "This API version is no longer supported.",
        "إصدار واجهة البرمجة هذا لم يعد مدعومًا.",
    ),
    "INVALID_REQUEST": ("The request is malformed.", "الطلب غير صالح."),
    "ACTIVATION_BLOCKED": ("This device is blocked.", "تم حظر هذا الجهاز."),
    "ACTIVATION_RELEASED": ("This activation has been released.", "تم تحرير هذا التفعيل."),
    "API_VERSION_REQUIRED": (
        "A supported X-Api-Version header is required.",
        "مطلوب رأس X-Api-Version بإصدار مدعوم.",
    ),
    "INTERNAL_ERROR": ("An unexpected error occurred.", "حدث خطأ غير متوقع."),
    "UPDATE_REQUIRED": ("A mandatory application update is required.", "مطلوب تحديث إلزامي للتطبيق."),
}


def localized_message(code: str) -> str:
    english, arabic = MESSAGES.get(code, MESSAGES["INTERNAL_ERROR"])
    return arabic if get_language() == "ar" else english


def request_id_for(request) -> str:
    incoming = (request.headers.get("X-Request-ID") or "").strip()
    return incoming[:80] if incoming else str(uuid.uuid4())


class ApiError(Exception):
    def __init__(self, code: str, http_status: int = 400, details=None, message: str | None = None):
        self.code = code
        self.http_status = http_status
        self.details = details or {}
        self.message = message
        super().__init__(code)

    def to_response(self, request) -> Response:
        request_id = getattr(request, "request_id", None) or request_id_for(request)
        body = {
            "error": {
                "code": self.code,
                "message": self.message or localized_message(self.code),
                "request_id": request_id,
                "details": self.details,
            }
        }
        response = Response(body, status=self.http_status)
        if self.code == "RATE_LIMITED" and self.details.get("retry_after_s"):
            response["Retry-After"] = str(int(self.details["retry_after_s"]))
        return response


def platform_exception_handler(exc, context):
    request = context.get("request")
    if isinstance(exc, ApiError):
        return exc.to_response(request)
    if isinstance(exc, ValidationError):
        return ApiError(
            "INVALID_REQUEST",
            status.HTTP_400_BAD_REQUEST,
            details={"fields": exc.detail},
        ).to_response(request)
    response = drf_exception_handler(exc, context)
    if response is not None:
        request_id = getattr(request, "request_id", None) or request_id_for(request)
        detail = response.data
        response.data = {
            "error": {
                "code": "INVALID_REQUEST" if response.status_code < 500 else "INTERNAL_ERROR",
                "message": localized_message("INVALID_REQUEST" if response.status_code < 500 else "INTERNAL_ERROR"),
                "request_id": request_id,
                "details": detail if isinstance(detail, dict) else {"detail": detail},
            }
        }
        return response
    logger.exception("Unhandled API exception", exc_info=exc)
    return ApiError("INTERNAL_ERROR", 500).to_response(request)
