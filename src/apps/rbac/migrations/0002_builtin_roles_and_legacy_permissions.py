"""Creates the built-in roles and carries the old Django model permissions over as policies.

The old ``pdaAdmin.*`` permissions on users and groups become direct allow policies with the same
meaning; the ``pdadns.*`` "owned zone" permissions are replaced by the Account Owner and Account
Member roles, which members of an account now hold implicitly. The old permission rows and their
content types are removed, together with the placeholder models that declared them.
"""
from django.db import migrations

BUILTIN_ROLES = {
    'Administrator': ('Everything, on every object.', True, ['*']),
    'User': ('Held by every signed-in user.', True, ['apikey.manage_own']),
    'Account Owner': (
        'Held within an account by its owner.', True,
        ['account.view', 'account.edit', 'zone.*', 'record.*'],
    ),
    'Account Member': (
        'Held within an account by its members.', True,
        ['account.view', 'zone.view', 'zone.metadata_view', 'zone.dnssec_view', 'record.*'],
    ),
    'Zone Editor': (
        'Manage the records of the zones or accounts it is assigned for.', False,
        ['zone.view', 'zone.metadata_view', 'zone.dnssec_view', 'record.*'],
    ),
    'Auditor': (
        'Read-only access to the admin area, the activity log and the permissions manager.', False,
        ['admin.dashboard', 'activity.view', 'activity.view_details', 'settings.view', 'role.view',
         'user.view', 'group.view', 'account.view', 'zone.view', 'zone.metadata_view',
         'zone.dnssec_view', 'record.view', 'template.view'],
    ),
}

LEGACY = {
    'zones_view': 'zone.view',
    'zones_create': 'zone.create',
    'zones_delete': 'zone.delete',
    'zones_edit': 'zone.edit',
    'zones_soa_edit_api': 'zone.soa_edit',
    'zones_metadata_view': 'zone.metadata_view',
    'zones_metadata_edit': 'zone.metadata_edit',
    'zones_dnssec_view': 'zone.dnssec_view',
    'zones_dnssec_edit': 'zone.dnssec_edit',
    'records_view': 'record.view',
    'records_create': 'record.create',
    'records_delete': 'record.delete',
    'records_edit': 'record.edit',
    'users_view': 'user.view',
    'users_create': 'user.create',
    'users_delete': 'user.delete',
    'users_edit': 'user.edit',
    'users_permissions': 'user.manage_access',
    'users_groups': 'user.manage_access',
    'groups_view': 'group.view',
    'groups_create': 'group.create',
    'groups_delete': 'group.delete',
    'groups_edit': 'group.edit',
    'groups_permissions': 'group.manage_access',
    'accounts_view': 'account.view',
    'accounts_create': 'account.create',
    'accounts_delete': 'account.delete',
    'accounts_edit': 'account.edit',
    'templates_view': 'template.view',
    'templates_create': 'template.create',
    'templates_delete': 'template.delete',
    'templates_edit': 'template.edit',
    'activity_log_view': 'activity.view',
    'activity_log_details': 'activity.view_details',
    'cache_flush': 'cache.flush',
    'settings_view': 'settings.view',
    'settings_edit': 'settings.edit',
    'settings_auth': 'settings.auth',
    'settings_tsig': 'settings.tsig',
    'dashboard': 'admin.dashboard',
}

LEGACY_MODELS = (('pdaAdmin', 'adminpermissions'), ('pdadns', 'pdapermissions'))


def forwards(apps, schema_editor):
    Role = apps.get_model('rbac', 'Role')
    Policy = apps.get_model('rbac', 'Policy')
    ContentType = apps.get_model('contenttypes', 'ContentType')
    Permission = apps.get_model('auth', 'Permission')

    for name, (description, is_system, patterns) in BUILTIN_ROLES.items():
        role, _ = Role.objects.get_or_create(name=name, defaults={'description': description, 'is_system': is_system})
        for pattern in patterns:
            Policy.objects.get_or_create(role=role, permission=pattern, effect='allow', scope_type='', scope_id='')

    for app_label, model in LEGACY_MODELS:
        content_type = ContentType.objects.filter(app_label=app_label, model=model).first()
        if content_type is None:
            continue
        if app_label == 'pdaAdmin':
            for perm in Permission.objects.filter(content_type=content_type, codename__in=LEGACY):
                key = LEGACY[perm.codename]
                for user in perm.user_set.all():
                    Policy.objects.get_or_create(user=user, permission=key, effect='allow', scope_type='', scope_id='')
                for group in perm.group_set.all():
                    Policy.objects.get_or_create(group=group, permission=key, effect='allow', scope_type='', scope_id='')
        content_type.delete()


class Migration(migrations.Migration):

    dependencies = [
        ('rbac', '0001_initial'),
        ('contenttypes', '0002_remove_content_type_name'),
        ('pdaAdmin', '0003_alter_adminpermissions_options'),
        ('pdadns', '0002_alter_pdapermissions_options'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
