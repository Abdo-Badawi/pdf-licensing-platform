from __future__ import annotations

from datetime import timedelta

from django.core.cache import cache
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import AdminSession
from api.models import ActivationAttempt, ChallengeNonce, IdempotencyRecord, SyncEvent
from licenses.models import License
from licenses.services import refresh_expiry_status
from notifications.models import Notification


class Command(BaseCommand):
    help = "Run scheduled platform maintenance. Invoke from cron/systemd timer."

    def handle(self, *args, **options):
        now = timezone.now()
        expired = 0
        for license_obj in License.objects.filter(
            status__in=[License.Status.PENDING, License.Status.ACTIVE],
            expires_at__lte=now,
        ).only("id", "status", "expires_at"):
            if refresh_expiry_status(license_obj):
                expired += 1

        published = Notification.objects.filter(
            status=Notification.Status.SCHEDULED, publish_at__lte=now
        ).update(status=Notification.Status.PUBLISHED)
        expired_notifications = Notification.objects.filter(
            status=Notification.Status.PUBLISHED, expires_at__lte=now
        ).update(status=Notification.Status.EXPIRED)

        challenges, _ = ChallengeNonce.objects.filter(expires_at__lt=now - timedelta(days=1)).delete()
        idempotency, _ = IdempotencyRecord.objects.filter(created_at__lt=now - timedelta(days=7)).delete()
        unmatched, _ = ActivationAttempt.objects.filter(
            activation__isnull=True, received_at__lt=now - timedelta(days=30)
        ).delete()
        sessions, _ = AdminSession.objects.filter(
            last_activity__lt=now - timedelta(days=30), revoked_at__isnull=True
        ).update(revoked_at=now)

        self.stdout.write(
            self.style.SUCCESS(
                f"Maintenance complete: {expired} licenses expired, {published} notifications published, "
                f"{expired_notifications} notifications expired, {challenges} challenges removed, "
                f"{idempotency} idempotency rows removed, {unmatched} unmatched attempts removed, "
                f"{sessions} stale sessions revoked."
            )
        )
