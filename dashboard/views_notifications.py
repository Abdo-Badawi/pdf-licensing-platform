from __future__ import annotations

from datetime import timezone as dt_timezone

from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views import View

from accounts.permissions import (
    assert_scoped,
    scoped_activations,
    scoped_customers,
    scoped_notifications,
    scoped_partners,
)
from audit.services import log_action, snapshot
from dashboard.decorators import PermissionRequiredMixin, StepUpRequiredMixin
from dashboard.forms import NotificationForm
from notifications.models import Notification, NotificationRecipient


class NotificationListView(PermissionRequiredMixin, View):
    permission_required = "notifications.view"
    template_name = "notifications/list.html"

    def get(self, request):
        notifications = scoped_notifications(request.user).select_related("created_by")
        status_filter = (request.GET.get("status") or "").strip()
        type_filter = (request.GET.get("type") or "").strip()
        if status_filter:
            notifications = notifications.filter(status=status_filter)
        if type_filter:
            notifications = notifications.filter(notification_type=type_filter)
        paginator = Paginator(notifications.order_by("-created_at"), 25)
        page = paginator.get_page(request.GET.get("page"))
        return render(
            request,
            self.template_name,
            {
                "page_obj": page,
                "notifications": page.object_list,
                "status_filter": status_filter,
                "type_filter": type_filter,
                "page_title": _("Notifications"),
            },
        )


class NotificationCreateView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "notifications.create"
    template_name = "notifications/form.html"

    def get(self, request):
        form = NotificationForm(
            customer_queryset=scoped_customers(request.user),
            partner_queryset=scoped_partners(request.user),
            activation_queryset=scoped_activations(request.user),
        )
        return render(request, self.template_name, {"form": form, "page_title": _("Compose notification")})

    def post(self, request):
        form = NotificationForm(
            request.POST,
            customer_queryset=scoped_customers(request.user),
            partner_queryset=scoped_partners(request.user),
            activation_queryset=scoped_activations(request.user),
        )
        if form.is_valid():
            data = form.cleaned_data
            audience = data["audience"]
            selected = data.get("audience_ids") or []
            if not request.user.has_global_scope:
                if audience in {Notification.Audience.ALL_CUSTOMERS, Notification.Audience.ALL_ACTIVATIONS}:
                    messages.error(request, _("Scoped accounts cannot send to all customers."))
                    return render(request, self.template_name, {"form": form, "page_title": _("Compose notification")})
            ids = [str(item) for item in selected]
            if audience in {
                Notification.Audience.CUSTOMERS,
                Notification.Audience.PARTNER,
                Notification.Audience.ACTIVATIONS,
                Notification.Audience.PARTNER_ACTIVATIONS,
            } and not ids:
                messages.error(request, _("Select at least one audience item."))
                return render(request, self.template_name, {"form": form, "page_title": _("Compose notification")})
            if audience == Notification.Audience.CUSTOMERS:
                allowed = set(str(item.id) for item in scoped_customers(request.user).filter(id__in=ids))
                if set(ids) - allowed:
                    messages.error(request, _("Some selected customers are outside your scope."))
                    return render(request, self.template_name, {"form": form, "page_title": _("Compose notification")})
            elif audience in {Notification.Audience.PARTNER, Notification.Audience.PARTNER_ACTIVATIONS}:
                allowed = set(str(item.id) for item in scoped_partners(request.user).filter(id__in=ids))
                if set(ids) - allowed:
                    messages.error(request, _("Some selected partners are outside your scope."))
                    return render(request, self.template_name, {"form": form, "page_title": _("Compose notification")})
            elif audience == Notification.Audience.ACTIVATIONS:
                allowed = set(str(item.id) for item in scoped_activations(request.user).filter(id__in=ids))
                if set(ids) - allowed:
                    messages.error(request, _("Some selected devices are outside your scope."))
                    return render(request, self.template_name, {"form": form, "page_title": _("Compose notification")})

            action = data["action"]
            if action in {"publish", "schedule"} and not request.user.has_perm_code("notifications.send"):
                messages.error(request, _("You do not have permission to send notifications."))
                return render(request, self.template_name, {"form": form, "page_title": _("Compose notification")})
            if action == "publish" and audience == Notification.Audience.ALL_CUSTOMERS and request.POST.get("confirm_all") != "on":
                messages.error(request, _("Confirm that you intend to send this message to all customers."))
                return render(request, self.template_name, {"form": form, "page_title": _("Compose notification")})
            publish_at = data.get("publish_at") or timezone.now()
            if timezone.is_naive(publish_at):
                publish_at = timezone.make_aware(publish_at, dt_timezone.utc)
            status_map = {
                "draft": Notification.Status.DRAFT,
                "publish": Notification.Status.PUBLISHED,
                "schedule": Notification.Status.SCHEDULED,
            }
            notification = Notification.objects.create(
                title_en=data["title_en"],
                title_ar=data["title_ar"],
                body_en=data["body_en"],
                body_ar=data["body_ar"],
                notification_type=data["notification_type"],
                priority=data["priority"],
                audience=audience,
                audience_ids=ids,
                status=status_map[action],
                publish_at=publish_at,
                expires_at=data.get("expires_at"),
                created_by=request.user,
            )
            log_action(
                actor=request.user,
                action="notification.created",
                entity_type="notification",
                entity_id=str(notification.id),
                summary=f"Notification '{notification.title_en}' created ({notification.status})",
                after=snapshot(notification, ["title_en", "audience", "status", "publish_at", "expires_at"]),
                request=request,
            )
            messages.success(request, _("Notification saved."))
            return redirect("dashboard:notification_detail", pk=notification.pk)
        return render(request, self.template_name, {"form": form, "page_title": _("Compose notification")})


class NotificationDetailView(PermissionRequiredMixin, View):
    permission_required = "notifications.view"
    template_name = "notifications/detail.html"

    def get(self, request, pk):
        notification = get_object_or_404(scoped_notifications(request.user).select_related("created_by"), pk=pk)
        recipients = notification.recipients.select_related("activation", "activation__license", "activation__license__customer").order_by("-created_at")
        if not request.user.has_global_scope:
            recipients = recipients.filter(activation__in=scoped_activations(request.user))
        stats = {
            "recipients": recipients.count(),
            "delivered": recipients.filter(delivered_at__isnull=False).count(),
            "received": recipients.filter(received_at__isnull=False).count(),
            "read": recipients.filter(read_at__isnull=False).count(),
        }
        paginator = Paginator(recipients, 30)
        page = paginator.get_page(request.GET.get("page"))
        return render(
            request,
            self.template_name,
            {
                "notification": notification,
                "recipients": page.object_list,
                "page_obj": page,
                "stats": stats,
                "is_global_scope": request.user.has_global_scope,
                "page_title": notification.title_localized,
            },
        )


class NotificationActionView(StepUpRequiredMixin, PermissionRequiredMixin, View):
    permission_required = "notifications.send"

    def post(self, request, pk, action):
        notification = get_object_or_404(Notification, pk=pk)
        if not request.user.has_global_scope and notification.audience in {
            Notification.Audience.ALL_CUSTOMERS,
            Notification.Audience.ALL_ACTIVATIONS,
        }:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied
        if not request.user.has_global_scope:
            allowed = set(scoped_notifications(request.user).values_list("id", flat=True))
            if notification.id not in allowed:
                from django.core.exceptions import PermissionDenied

                raise PermissionDenied
        before = snapshot(notification, ["status", "publish_at"])
        if action == "publish":
            notification.status = Notification.Status.PUBLISHED
            notification.publish_at = timezone.now()
        elif action == "cancel":
            notification.status = Notification.Status.CANCELLED
        else:
            messages.error(request, _("Unknown action."))
            return redirect("dashboard:notification_detail", pk=notification.pk)
        notification.save(update_fields=["status", "publish_at", "updated_at"])
        log_action(
            actor=request.user,
            action=f"notification.{action}",
            entity_type="notification",
            entity_id=str(notification.id),
            summary=f"Notification {action}",
            before=before,
            after=snapshot(notification, ["status", "publish_at"]),
            request=request,
        )
        messages.success(request, _("Notification updated."))
        return redirect("dashboard:notification_detail", pk=notification.pk)
