import typing

from django.http import HttpRequest
from rest_framework.permissions import IsAuthenticated
from rest_framework_api_key.permissions import BaseHasAPIKey, KeyParser

from .models import UserAPIKey


class HasUserAPIKey(BaseHasAPIKey):
    model = UserAPIKey

    def has_permission(self, request: HttpRequest, view: typing.Any) -> bool:
        if not super().has_permission(request, view):
            return False
        api_key = self.model.objects.get_from_key(KeyParser().get(request))
        # The key acts as its owner, narrowed by the key's own roles and policies (apps.rbac.engine).
        request.user = api_key.user  # type: ignore[attr-defined]
        request.rbac_api_key = api_key  # type: ignore[attr-defined]
        return True


# Authentication only; what a caller may do is checked per action with apps.rbac.drf.enforce.
IsAuthenticatedOrHasUserAPIKey = IsAuthenticated | HasUserAPIKey

__all__ = ['HasUserAPIKey', 'IsAuthenticatedOrHasUserAPIKey']
