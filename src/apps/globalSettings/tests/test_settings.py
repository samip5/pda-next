from unittest import mock

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from rest_framework.test import APIClient

import config
from apps.api.activity.models import Activity
from apps.api.dns.runtime_settings import enabled_record_types
from apps.globalSettings import utils
from apps.globalSettings.models import SettingValue
from apps.globalSettings.registry import Setting, registry
from apps.rbac.models import Policy
from apps.users.ldap import RuntimeLDAPBackend, runtime_ldap_settings
from apps.users.models import CustomUser


def pin(**values):
    """Pretend the environment sets these AppSettings fields."""
    return mock.patch.multiple(config.app_settings, **values)


class SettingsTestCase(TestCase):
    def setUp(self):
        utils.invalidate_cache()
        self.addCleanup(utils.invalidate_cache)


class RegistryTests(SettingsTestCase):
    def test_every_declared_default_is_valid_and_needs_no_row(self):
        self.assertTrue(registry.settings)
        for key, setting in registry.settings.items():
            with self.subTest(key=key):
                self.assertEqual(utils.get_state(key).source, utils.SOURCE_DEFAULT)
                setting.validate(setting.default)
        self.assertFalse(SettingValue.objects.exists())

    def test_declarations_are_checked(self):
        with self.assertRaises(ValueError):
            Setting(key='NoDots', value_type=bool, default=False, label='x', section='general')
        with self.assertRaises(Exception):
            Setting(key='ui.x', value_type=bool, default='maybe', label='x', section='general')
        with self.assertRaises(KeyError):
            utils.get_setting('ui.does_not_exist')


class PrecedenceTests(SettingsTestCase):
    def test_default_then_database(self):
        self.assertFalse(utils.get_setting('ui.disable_landing_page'))
        utils.set_setting('ui.disable_landing_page', True)
        self.assertTrue(utils.get_setting('ui.disable_landing_page'))
        self.assertEqual(utils.get_state('ui.disable_landing_page').source, utils.SOURCE_DATABASE)

    def test_setting_the_default_removes_the_row(self):
        utils.set_setting('ui.disable_landing_page', True)
        utils.set_setting('ui.disable_landing_page', False)
        self.assertFalse(SettingValue.objects.exists())
        utils.set_setting('ui.disable_landing_page', True)
        utils.reset_setting('ui.disable_landing_page')
        self.assertFalse(SettingValue.objects.exists())

    def test_environment_pins_and_locks(self):
        utils.set_setting('auth.ldap.server_uri', 'ldap://db.example')
        with pin(auth_ldap_server_uri='ldaps://env.example'):
            state = utils.get_state('auth.ldap.server_uri')
            self.assertEqual((state.value, state.source, state.read_only), ('ldaps://env.example', 'environment', True))
            with self.assertRaises(utils.SettingLocked):
                utils.set_setting('auth.ldap.server_uri', 'ldap://other')
        self.assertEqual(utils.get_setting('auth.ldap.server_uri'), 'ldap://db.example')

    def test_values_are_validated(self):
        with self.assertRaises(Exception):
            utils.set_setting('ui.disable_landing_page', 'sometimes')
        with self.assertRaises(ValueError):
            utils.set_setting('dns.record_types', {'BOGUS': True})
        utils.set_setting('ui.disable_landing_page', 'true')
        self.assertIs(utils.get_setting('ui.disable_landing_page'), True)

    def test_invalid_stored_value_falls_back_to_default(self):
        SettingValue.objects.create(key='ui.disable_landing_page', value='garbage')
        self.assertFalse(utils.get_setting('ui.disable_landing_page'))

    def test_change_reaches_other_workers_once_the_cache_expires(self):
        clock = [1000.0]
        with mock.patch('apps.globalSettings.utils.time.monotonic', side_effect=lambda: clock[0]):
            self.assertFalse(utils.get_setting('ui.disable_landing_page'))
            # Another worker writes the row directly.
            SettingValue.objects.create(key='ui.disable_landing_page', value=True)
            self.assertFalse(utils.get_setting('ui.disable_landing_page'))
            clock[0] += utils.CACHE_SECONDS + 0.1
            self.assertTrue(utils.get_setting('ui.disable_landing_page'))

    def test_reverse_zones_use_their_own_record_types(self):
        utils.set_setting('dns.reverse_record_types', {'PTR': True})
        self.assertTrue(enabled_record_types('2.0.192.in-addr.arpa.')['PTR'])
        self.assertFalse(enabled_record_types('2.0.192.in-addr.arpa.')['A'])
        self.assertTrue(enabled_record_types('example.com.')['A'])

    def test_secrets_are_masked_in_change_lines(self):
        state = utils.get_state('auth.ldap.bind_password')
        self.assertNotIn('hunter2', utils.describe_change(state, 'hunter2'))


class LdapBackendTests(SettingsTestCase):
    def test_disabled_backend_does_nothing(self):
        with mock.patch('django_auth_ldap.backend.LDAPBackend.authenticate') as parent:
            self.assertIsNone(RuntimeLDAPBackend().authenticate(None, username='a', password='b'))
        parent.assert_not_called()

    def test_runtime_values_reach_the_backend_without_a_restart(self):
        for key, value in (('auth.ldap.enabled', True), ('auth.ldap.server_uri', 'ldaps://ldap.example'),
                           ('auth.ldap.bind_dn', 'cn=reader'), ('auth.ldap.bind_password', 's3cret'),
                           ('auth.ldap.user_search_base', 'ou=people,dc=example'), ('auth.ldap.create_users', False)):
            utils.set_setting(key, value)
        settings = runtime_ldap_settings()
        self.assertEqual((settings.SERVER_URI, settings.BIND_DN, settings.BIND_PASSWORD),
                         ('ldaps://ldap.example', 'cn=reader', 's3cret'))
        self.assertEqual(settings.USER_SEARCH.base_dn, 'ou=people,dc=example')
        self.assertTrue(settings.NO_NEW_USERS)
        with mock.patch('django_auth_ldap.backend.LDAPBackend.authenticate', return_value=None) as parent:
            backend = RuntimeLDAPBackend()
            backend.authenticate(None, username='a', password='b')
        parent.assert_called_once()
        self.assertEqual(backend.settings.SERVER_URI, 'ldaps://ldap.example')


class SettingsPageTests(SettingsTestCase):
    def setUp(self):
        super().setUp()
        self.root = CustomUser.objects.create_superuser('root', 'root@example.com', 'pw')
        self.viewer = CustomUser.objects.create_user('viewer', 'v@example.com', 'pw')
        Policy.objects.create(user=self.viewer, permission='settings.view')
        Policy.objects.create(user=self.viewer, permission='settings.edit')
        self.tsig = mock.patch('apps.pdaAdmin.views.get_tsig_keys', return_value=[])
        self.tsig.start()
        self.addCleanup(self.tsig.stop)

    def post(self, section, **data):
        fields = {f'{section}-{k.replace(".", "__")}': v for k, v in data.items()}
        return self.client.post(reverse('pdaAdmin:settings'), {'form_type': f'section:{section}', **fields})

    def test_saving_a_section_stores_and_logs(self):
        self.client.force_login(self.root)
        response = self.post('general', **{'ui.disable_landing_page': 'on'})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(utils.get_setting('ui.disable_landing_page'))
        entry = Activity.objects.get(action='app_setting_change')
        self.assertIn('ui.disable_landing_page: False -> True', entry.details)

    def test_flags_round_trip(self):
        self.client.force_login(self.root)
        self.post('records', **{'dns.record_types': ['A', 'TXT']})
        enabled = {k for k, v in utils.get_setting('dns.record_types').items() if v}
        self.assertEqual(enabled, {'A', 'TXT'})
        self.assertIn('MX on -> off', Activity.objects.get(action='app_setting_change').details)

    def test_secret_is_never_rendered_and_empty_keeps_it(self):
        utils.set_setting('auth.ldap.bind_password', 'hunter2')
        self.client.force_login(self.root)
        page = self.client.get(reverse('pdaAdmin:settings'))
        self.assertNotContains(page, 'hunter2')
        self.assertContains(page, 'A value is stored.')
        self.post('ldap', **{'auth.ldap.server_uri': 'ldaps://x', 'auth.ldap.bind_password': ''})
        self.assertEqual(utils.get_setting('auth.ldap.bind_password'), 'hunter2')
        self.assertNotIn('hunter2', Activity.objects.get(action='app_setting_change').details)

    def test_section_without_capability_is_read_only(self):
        self.client.force_login(self.viewer)
        page = self.client.get(reverse('pdaAdmin:settings'))
        self.assertEqual(page.status_code, 200)
        ldap_form = next(f for f in page.context['section_forms'] if f.section.key == 'ldap')
        self.assertFalse(ldap_form.editable)
        self.assertEqual(self.post('ldap', **{'auth.ldap.server_uri': 'ldaps://x'}).status_code, 403)
        self.assertEqual(utils.get_setting('auth.ldap.server_uri'), '')

    def test_pinned_setting_is_shown_read_only_and_not_changed(self):
        self.client.force_login(self.root)
        with pin(disable_landing_page=True):
            page = self.client.get(reverse('pdaAdmin:settings'))
            self.assertContains(page, 'PDA_DISABLE_LANDING_PAGE')
            self.post('general', **{})
        self.assertFalse(SettingValue.objects.exists())

    def test_landing_page_follows_the_setting(self):
        self.assertEqual(self.client.get('/').status_code, 200)
        utils.set_setting('ui.disable_landing_page', True)
        self.assertEqual(self.client.get('/').status_code, 302)


class SettingsApiTests(SettingsTestCase):
    def setUp(self):
        super().setUp()
        self.api = APIClient()
        self.user = CustomUser.objects.create_user('ops', 'o@example.com', 'pw')
        self.grant('settings.view')

    def grant(self, permission=None):
        if permission:
            Policy.objects.create(user=self.user, permission=permission)
        # A real request loads the user afresh; RBAC caches grants on the user object.
        self.api.force_authenticate(CustomUser.objects.get(pk=self.user.pk))

    def test_reading_needs_settings_view_and_hides_secrets(self):
        utils.set_setting('auth.ldap.bind_password', 'hunter2')
        response = self.api.get('/api/v1/settings/')
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('hunter2', response.content.decode())
        secret = next(s for s in response.json() if s['key'] == 'auth.ldap.bind_password')
        self.assertEqual((secret['value'], secret['is_set'], secret['source']), (None, True, 'database'))
        Policy.objects.filter(user=self.user).delete()
        self.grant()
        self.assertEqual(self.api.get('/api/v1/settings/').status_code, 403)

    def test_update_needs_the_settings_capability(self):
        url = '/api/v1/settings/ui.disable_landing_page/'
        self.assertEqual(self.api.put(url, {'value': True}, format='json').status_code, 403)
        self.grant('settings.edit')
        response = self.api.put(url, {'value': True}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual((response.json()['value'], response.json()['source']), (True, 'database'))
        self.assertTrue(Activity.objects.filter(action='app_setting_change', api=True).exists())

    def test_invalid_locked_unknown_and_reset(self):
        self.grant('settings.*')
        self.assertEqual(self.api.put('/api/v1/settings/ui.disable_landing_page/', {'value': 'perhaps'},
                                      format='json').status_code, 400)
        self.assertEqual(self.api.put('/api/v1/settings/dns.record_types/', {'value': {'NOPE': True}},
                                      format='json').status_code, 400)
        self.assertEqual(self.api.get('/api/v1/settings/ui.nothing/').status_code, 404)
        with pin(disable_landing_page=True):
            self.assertEqual(self.api.put('/api/v1/settings/ui.disable_landing_page/', {'value': False},
                                          format='json').status_code, 409)
        utils.set_setting('ui.disable_landing_page', True)
        self.assertEqual(self.api.delete('/api/v1/settings/ui.disable_landing_page/').status_code, 204)
        self.assertFalse(utils.get_setting('ui.disable_landing_page'))


class CarryOverMigrationTests(TransactionTestCase):
    migrate_from = [('globalSettings', '0002_alter_globalsetting_table')]
    migrate_to = [('globalSettings', '0003_runtime_settings')]

    def test_runtime_values_move_and_the_rest_is_dropped(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps
        GlobalSetting = old_apps.get_model('globalSettings', 'GlobalSetting')
        GlobalSetting.objects.create(key='disable_landing_page', value='True', setting_type='boolean')
        GlobalSetting.objects.create(key='record_types', value='{"A": true, "MX": false}', setting_type='json')
        GlobalSetting.objects.create(key='auth_ldap_bind_dn', value='None', setting_type='string')
        GlobalSetting.objects.create(key='secret_key', value='leaked', setting_type='string')

        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(self.migrate_to)
        new_apps = executor.loader.project_state(self.migrate_to).apps
        SettingValueModel = new_apps.get_model('globalSettings', 'SettingValue')
        self.assertEqual(dict(SettingValueModel.objects.values_list('key', 'value')),
                         {'ui.disable_landing_page': True, 'dns.record_types': {'A': True, 'MX': False}})

        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())
