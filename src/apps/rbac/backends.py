"""Lets Django's ``user.has_perm`` and the templates' ``perms`` see RBAC capabilities.

It authenticates nobody. ``perms.zone.edit`` asks for ``zone.edit`` without an object; pass an
object through ``apps.rbac.engine.has_perm`` or the ``rbac_tags`` template tags instead.
"""
from . import engine
from .registry import registry


class RBACBackend:
    def authenticate(self, request, **credentials):
        return None

    def has_perm(self, user_obj, perm, obj=None):
        if registry.get(perm) is None:
            return False
        return engine.has_perm(user_obj, perm, obj)

    def has_module_perms(self, user_obj, app_label):
        return engine.has_area_perm(user_obj, app_label)
