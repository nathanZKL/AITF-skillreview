from importlib import import_module
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Load module configuration in installed-app order."

    def handle(self, *args, **options):
        config_dir = Path(settings.AITF_CONFIG_DIR)
        for app in apps.get_app_configs():
            if not app.name.startswith("modules."):
                continue
            try:
                services = import_module(f"{app.name}.services")
                loader = getattr(services, "load_config", None)
                if loader is not None:
                    loader(config_dir)
            except Exception as exc:
                raise CommandError(f"{app.name} configuration failed: {exc}") from exc
