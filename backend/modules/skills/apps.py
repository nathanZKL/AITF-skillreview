from importlib import import_module

from django.apps import AppConfig


class SkillsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "modules.skills"
    label = "skills"

    def ready(self):
        import_module("modules.skills.tasks")
        import_module("modules.skills.export")
