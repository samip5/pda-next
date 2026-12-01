from apps.rbac.registry import register

register('admin.dashboard', 'Open the admin dashboard')
register('activity.view', 'View the activity log')
register('activity.view_details', 'View activity log details')
register('settings.view', 'View settings')
register('settings.edit', 'Edit general settings', 'Enabled record types and other runtime settings.')
register('settings.auth', 'Manage authentication settings', 'LDAP and social login providers.')
register('settings.tsig', 'Manage TSIG keys')
register('cache.flush', 'Flush the zone and record cache')
