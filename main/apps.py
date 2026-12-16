from django.apps import AppConfig


class MainConfig(AppConfig):
    name = 'main'

    def ready(self):
        # Connect the signals that keep the PO summary table up to date.
        from main import signals  # noqa: F401