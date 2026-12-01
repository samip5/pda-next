"""RBAC checks for DRF views; the API key that authenticated a request rides on ``request.rbac_api_key``."""
from rest_framework.exceptions import PermissionDenied

from . import engine


def api_key_of(request):
    return getattr(request, 'rbac_api_key', None)


def allowed(request, key: str, obj=None) -> bool:
    return engine.has_perm(request.user, key, obj, api_key_of(request))


def enforce(request, key: str, obj=None) -> None:
    if not allowed(request, key, obj):
        raise PermissionDenied(f'Missing capability {key}')


def filter_allowed(request, key: str, objects):
    return engine.filter_allowed(request.user, key, objects, api_key_of(request))
