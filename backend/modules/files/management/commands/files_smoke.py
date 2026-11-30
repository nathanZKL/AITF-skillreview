from uuid import uuid4

from django.core.management.base import BaseCommand, CommandError

from modules.files import services


class Command(BaseCommand):
    help = "Put, read and delete one synthetic object in the configured file store."

    def handle(self, *args, **options):
        key = f"smoke/{uuid4().hex}.bin"
        content = b"AITF synthetic storage smoke test\n"
        try:
            services.put(key, content, "application/octet-stream")
            if services.open(key) != content:
                raise CommandError("File storage smoke test read different bytes")
        finally:
            services.delete(key)
        self.stdout.write(self.style.SUCCESS("File storage smoke test succeeded"))
