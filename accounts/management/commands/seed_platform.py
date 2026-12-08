from django.core.management.base import BaseCommand

from accounts.permissions import ensure_permissions
from platform_settings.models import SystemSetting
from platform_settings.services import DEFAULT_SETTINGS, set_setting


class Command(BaseCommand):
    help = "Seed granular permissions, role templates, and default system settings."

    def handle(self, *args, **options):
        ensure_permissions()
        for key, value in DEFAULT_SETTINGS.items():
            if not SystemSetting.objects.filter(key=key).exists():
                set_setting(key, value)
        self.stdout.write(self.style.SUCCESS("Permissions, role templates, and default settings are ready."))
