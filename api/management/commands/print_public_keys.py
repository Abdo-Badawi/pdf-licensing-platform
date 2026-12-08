from django.core.management.base import BaseCommand

from api.crypto import load_signing_keys, public_key_b64_for_kid


class Command(BaseCommand):
    help = "Print active Ed25519 public keys to embed in the Android app."

    def handle(self, *args, **options):
        keys = load_signing_keys()
        for kid in keys:
            self.stdout.write(f"{kid}: {public_key_b64_for_kid(kid)}")
