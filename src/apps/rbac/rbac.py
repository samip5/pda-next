from .registry import register

register('role.view', 'View roles and capabilities', 'Open the permissions manager and the role list.')
register('role.create', 'Create roles')
register('role.edit', 'Edit roles', 'Rename a role and change its policies.')
register('role.delete', 'Delete roles', 'Built-in roles cannot be deleted.')
