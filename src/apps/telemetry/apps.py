from django.apps import AppConfig
from django.db.models.signals import post_migrate


def _on_post_migrate(sender, **kwargs):
    if sender.name == "src.apps.telemetry":
        try:
            from src.apps.telemetry.models import AxialTaxonomyTag
            AxialTaxonomyTag.seed_default_tags(project=None)
        except Exception:
            pass


class TelemetryConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "src.apps.telemetry"
    verbose_name = "Telemetry"

    def ready(self):
        post_migrate.connect(_on_post_migrate, sender=self)
