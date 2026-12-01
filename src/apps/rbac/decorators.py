from functools import wraps
from typing import Callable, Optional

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from . import engine


def rbac_required(key: str, obj: Optional[Callable] = None):
    """Require a signed-in user holding ``key``; ``obj(request, **kwargs)`` returns the object it is checked on."""

    def decorator(view):
        @login_required
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            target = obj(request, *args, **kwargs) if obj is not None else None
            if not engine.has_perm(request.user, key, target):
                raise PermissionDenied(f'Missing capability {key}')
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


def require(request, key: str, obj=None) -> None:
    """Raise ``PermissionDenied`` unless the request's user holds ``key`` on ``obj``."""
    if not engine.has_perm(request.user, key, obj, getattr(request, 'rbac_api_key', None)):
        raise PermissionDenied(f'Missing capability {key}')
