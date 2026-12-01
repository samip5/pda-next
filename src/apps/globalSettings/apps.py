from django.apps import AppConfig
from django.utils.module_loading import autodiscover_modules


class GlobalSettingsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = "apps.globalSettings"
    verbose_name = "Runtime settings"

    def ready(self):
        # Every installed app may declare runtime settings in runtime_settings.py.
        autodiscover_modules('runtime_settings')
