from __future__ import annotations

import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from accounts.models import User


class Command(BaseCommand):
    help = "Create the first Super Admin account (or another Super Admin)."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--email", required=True)
        parser.add_argument("--password", required=False)
        parser.add_argument("--first-name", default="")
        parser.add_argument("--last-name", default="")
        parser.add_argument("--require-mfa", action="store_true")

    def handle(self, *args, **options):
        if User.objects.filter(username__iexact=options["username"]).exists():
            raise CommandError("That username already exists.")
        if User.objects.filter(email__iexact=options["email"]).exists():
            raise CommandError("That email already exists.")
        password = options.get("password")
        if not password:
            password = getpass.getpass("Password: ")
            if password != getpass.getpass("Confirm password: "):
                raise CommandError("Passwords do not match.")
        try:
            validate_password(password)
        except ValidationError as exc:
            raise CommandError("; ".join(exc.messages))
        user = User.objects.create_superuser(
            username=options["username"],
            email=options["email"],
            password=password,
            first_name=options.get("first_name", ""),
            last_name=options.get("last_name", ""),
            mfa_required=bool(options.get("require_mfa")),
        )
        self.stdout.write(self.style.SUCCESS(f"Super Admin {user.username} created."))
