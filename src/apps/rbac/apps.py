from django.apps import AppConfig
from django.utils.module_loading import autodiscover_modules


class RBACConfig(AppConfig):
    name = 'apps.rbac'
    label = 'rbac'
    verbose_name = 'Access control'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        # Every installed app may declare capabilities, scope types and providers in rbac.py.
        autodiscover_modules('rbac')
