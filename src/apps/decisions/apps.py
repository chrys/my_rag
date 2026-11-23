"""Django application configuration for Gemini Decisions API integration."""

from django.apps import AppConfig


class DecisionsConfig(AppConfig):
    """Configuration for the `decisions` Django app."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "src.apps.decisions"
    label = "decisions"
    verbose_name = "Gemini Decisions API"
