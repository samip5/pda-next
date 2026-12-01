from . import engine

ADMIN_AREAS = ('admin', 'settings', 'account', 'zone', 'template', 'user', 'group', 'role')


def rbac(request):
    user = getattr(request, 'user', None)
    # Callables are only evaluated when a template reads them.
    return {'rbac_admin_area': lambda: any(engine.has_area_perm(user, area) for area in ADMIN_AREAS)}
