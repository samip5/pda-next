"""LDAP sign-in configured by runtime settings, so changes apply without a restart."""
import ldap
from django_auth_ldap.backend import LDAPBackend
from django_auth_ldap.config import LDAPSearch, LDAPSettings

from apps.globalSettings.utils import get_setting


def runtime_ldap_settings(prefix='AUTH_LDAP_', defaults=None) -> LDAPSettings:
    settings = LDAPSettings(prefix, defaults or {})
    settings.SERVER_URI = get_setting('auth.ldap.server_uri')
    settings.START_TLS = get_setting('auth.ldap.start_tls')
    settings.BIND_DN = get_setting('auth.ldap.bind_dn')
    settings.BIND_PASSWORD = get_setting('auth.ldap.bind_password')
    search_base = get_setting('auth.ldap.user_search_base')
    settings.USER_SEARCH = (
        LDAPSearch(search_base, ldap.SCOPE_SUBTREE, get_setting('auth.ldap.user_search_filter'))
        if search_base else None
    )
    settings.NO_NEW_USERS = not get_setting('auth.ldap.create_users')
    return settings


class RuntimeLDAPBackend(LDAPBackend):
    """Always installed; does nothing until LDAP sign-in is enabled in the settings."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not get_setting('auth.ldap.enabled') or not get_setting('auth.ldap.server_uri'):
            return None
        self.settings = runtime_ldap_settings(self.settings_prefix, self.default_settings)
        return super().authenticate(request, username=username, password=password, **kwargs)
