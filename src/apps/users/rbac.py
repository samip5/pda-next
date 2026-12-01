from apps.rbac.registry import register, register_provider

register('user.view', 'View users')
register('user.create', 'Create users')
register('user.edit', 'Edit users', 'Name, email and active status. Only a superuser grants superuser.')
register('user.delete', 'Delete users')
register('user.manage_access', 'Manage user access',
         'Assign roles, policies and groups to users and to their API keys.')
register('group.view', 'View groups')
register('group.create', 'Create groups')
register('group.edit', 'Edit groups')
register('group.delete', 'Delete groups')
register('group.manage_access', 'Manage group access', 'Assign roles and policies to groups.')
register('apikey.manage_own', 'Manage own API keys', 'Create and revoke API keys for oneself.')

DEFAULT_ROLE = 'User'


def everyone(user):
    """Every active user holds the built-in User role, so the baseline is edited in one place."""
    if user.is_active:
        yield DEFAULT_ROLE, None


register_provider('every signed-in user', everyone)
