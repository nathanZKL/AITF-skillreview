from importlib import import_module

from django.apps import AppConfig


class SpecializationsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.specializations"
    label = "specializations"

    def ready(self):
        import_module("modules.specializations.tasks")
        import_module("modules.specializations.export")
