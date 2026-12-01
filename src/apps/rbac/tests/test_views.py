from unittest import mock

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.api.accounts.models import Account
from apps.api.dns.models import Zone
from apps.api.models import UserAPIKey
from apps.rbac.models import Effect, Policy, Role, RoleAssignment
from apps.users.models import CustomUser
from apps.api.tests.fake_powerdns import patch_powerdns

NO_POWERDNS = mock.patch('apps.api.dns.helpers.get_zones', return_value=[])


class ViewTestCase(TestCase):
    def setUp(self):
        self.acme = Account.objects.create(name='acme')
        self.other = Account.objects.create(name='other')
        self.zone = Zone.objects.create(name='acme.test.', account=self.acme)
        self.foreign = Zone.objects.create(name='other.test.', account=self.other)
        self.member = CustomUser.objects.create_user('member', 'm@example.com', 'pw')
        self.acme.members.add(self.member)
        self.admin = CustomUser.objects.create_user('admin', 'a@example.com', 'pw')
        self.root = CustomUser.objects.create_superuser('root', 'r@example.com', 'pw')

    def zone_by_name(self, name):
        return Zone.objects.get(name=name if name.endswith('.') else f'{name}.')


class OperatorZoneViewTests(ViewTestCase):
    def setUp(self):
        super().setUp()
        patches = [
            mock.patch('apps.pdadns.views.get_zone', side_effect=self.zone_by_name),
            mock.patch('apps.pdadns.views.get_records', return_value=Zone.objects.none()),
            mock.patch('apps.pdadns.views.get_zones', return_value=[self.zone, self.foreign]),
            mock.patch('apps.pdadns.views.create_record'),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.client.force_login(self.member)

    def test_domain_list_shows_only_visible_zones(self):
        response = self.client.get(reverse('pdadns:domains'))
        self.assertEqual([z.name for z in response.context['zones']], ['acme.test.'])

    def test_foreign_zone_is_hidden(self):
        self.assertEqual(self.client.get(reverse('pdadns:domain', args=['other.test.'])).status_code, 404)
        self.assertEqual(self.client.get(reverse('pdadns:domain', args=['acme.test.'])).status_code, 200)

    def test_record_creation_needs_the_capability(self):
        Policy.objects.create(role=Role.objects.get(name='Account Member'), permission='record.create',
                              effect=Effect.DENY)
        response = self.client.post(reverse('pdadns:domain', args=['acme.test.']),
                                    {'formName': 'createForm', 'name': 'www', 'record_type': 'A',
                                     'content': '192.0.2.1', 'ttl': '3600'})
        self.assertEqual(response.status_code, 403)
        page = self.client.get(reverse('pdadns:domain', args=['acme.test.']))
        self.assertFalse(page.context['can']['record_create'])
        self.assertTrue(page.context['can']['record_edit'])


class AdminViewTests(ViewTestCase):
    def test_admin_pages_need_capabilities(self):
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse('pdaAdmin:dashboard')).status_code, 403)
        self.assertEqual(self.client.get(reverse('rbac:permissions')).status_code, 403)
        Policy.objects.create(user=self.member, permission='role.view')
        self.assertEqual(self.client.get(reverse('rbac:permissions')).status_code, 200)
        self.assertEqual(self.client.get(reverse('rbac:permission', args=['zone.view'])).status_code, 200)

    def test_zone_page_post_checks_the_action_not_just_view(self):
        Policy.objects.create(user=self.admin, permission='zone.view')
        self.client.force_login(self.admin)
        with mock.patch('apps.pdaAdmin.views.get_zone', side_effect=self.zone_by_name), \
                mock.patch('apps.pdaAdmin.views.create_record') as create:
            response = self.client.post(reverse('pdaAdmin:zone', args=['acme.test.']),
                                        {'form_type': 'recordCreate', 'name': 'www', 'record_type': 'A',
                                         'content': '192.0.2.1', 'ttl': '3600'})
        self.assertEqual(response.status_code, 403)
        create.assert_not_called()

    def test_cache_flush_needs_the_capability(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(reverse('pdaAdmin:clear_cache')).status_code, 403)
        Policy.objects.create(user=self.admin, permission='cache.flush')
        self.assertEqual(self.client.post(reverse('pdaAdmin:clear_cache')).status_code, 302)

    def test_only_superusers_grant_superuser(self):
        Policy.objects.create(user=self.admin, permission='user.*')
        self.client.force_login(self.admin)
        with NO_POWERDNS:
            self.client.post(reverse('pdaAdmin:user', args=[self.member.pk]),
                             {'form_type': 'user', 'username': 'member', 'email': 'm@example.com',
                              'is_superuser': 'on', 'is_active': 'on'})
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_superuser)
        response = self.client.post(reverse('pdaAdmin:user', args=[self.root.pk]),
                                    {'form_type': 'user', 'username': 'root2', 'email': 'r@example.com',
                                     'is_active': 'on'})
        self.assertEqual(response.status_code, 403)

    def test_builtin_roles_cannot_be_deleted(self):
        self.client.force_login(self.root)
        role = Role.objects.get(name='Account Member')
        self.client.post(reverse('rbac:delete_role', args=[role.pk]))
        self.assertTrue(Role.objects.filter(pk=role.pk).exists())
        custom = Role.objects.create(name='Temp')
        self.client.post(reverse('rbac:delete_role', args=[custom.pk]))
        self.assertFalse(Role.objects.filter(pk=custom.pk).exists())


class AccessManagementTests(ViewTestCase):
    def grant(self, kind, holder, **data):
        with NO_POWERDNS:
            return self.client.post(reverse('rbac:access', args=[kind, holder.pk]), data)

    def test_access_management_needs_the_capability(self):
        self.client.force_login(self.admin)
        response = self.grant('user', self.member, action='add_policy', permission='zone.view', effect='allow')
        self.assertEqual(response.status_code, 403)

    def test_cannot_grant_what_you_do_not_hold(self):
        Policy.objects.create(user=self.admin, permission='user.manage_access')
        Policy.objects.create(user=self.admin, permission='zone.view')
        self.client.force_login(self.admin)
        self.grant('user', self.member, action='add_policy', permission='zone.view', effect='allow')
        self.grant('user', self.member, action='add_policy', permission='zone.delete', effect='allow')
        self.grant('user', self.admin, action='add_role', role=Role.objects.get(name='Administrator').pk)
        self.assertEqual(list(Policy.objects.filter(user=self.member).values_list('permission', flat=True)),
                         ['zone.view'])
        self.assertFalse(RoleAssignment.objects.filter(user=self.admin).exists())

    def test_superuser_grants_scoped_role_and_policy(self):
        self.client.force_login(self.root)
        self.grant('user', self.admin, action='add_role', role=Role.objects.get(name='Zone Editor').pk,
                   scope='zone:other.test.')
        self.grant('user', self.admin, action='add_policy', permission='record.delete', effect='deny',
                   scope='zone:other.test.')
        assignment = RoleAssignment.objects.get(user=self.admin)
        self.assertEqual(assignment.scope_id, 'other.test.')
        self.assertTrue(Policy.objects.filter(user=self.admin, effect='deny').exists())

    def test_invalid_scope_is_refused(self):
        self.client.force_login(self.root)
        self.grant('user', self.admin, action='add_policy', permission='user.view', effect='allow',
                   scope='zone:other.test.')
        self.assertFalse(Policy.objects.filter(user=self.admin).exists())

    def test_user_page_renders_access_panel(self):
        self.client.force_login(self.root)
        UserAPIKey.objects.create_key(name='ci', user=self.member)
        with NO_POWERDNS:
            response = self.client.get(reverse('pdaAdmin:user', args=[self.member.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Roles and policies')
        self.assertContains(response, 'API key ci')
        self.assertContains(response, 'Account Member')


class ApiTests(ViewTestCase):
    def setUp(self):
        super().setUp()
        self.api = APIClient()
        self.powerdns = patch_powerdns(self)
        self.powerdns.add_zone('acme.test.', str(self.acme.pk))
        self.powerdns.add_zone('other.test.', str(self.other.pk))

    def use_key(self, user, **policy):
        key, raw = UserAPIKey.objects.create_key(name='ci', user=user)
        if policy:
            Policy.objects.create(api_key=key, **policy)
        self.api.credentials(HTTP_AUTHORIZATION=f'Api-Key {raw}')
        return key

    def test_zone_list_is_filtered(self):
        self.use_key(self.member)
        response = self.api.get('/api/v1/dns/zones/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([z['name'] for z in response.json()], ['acme.test.'])

    def test_record_creation_is_checked_per_zone(self):
        self.use_key(self.member)
        record = {'name': 'www', 'record_type': 'A', 'content': '192.0.2.1', 'ttl': 3600, 'disabled': False}
        post = lambda zone: self.api.post(f'/api/v1/dns/zones/{zone}/records/', record, format='json')
        self.assertEqual(post('other.test.').status_code, 403)
        self.assertEqual(post('acme.test.').status_code, 201)

    def test_api_key_policies_narrow_a_superuser(self):
        self.use_key(self.root, permission='zone.view')
        self.assertEqual(self.api.get('/api/v1/dns/zones/acme.test./').status_code, 200)
        self.assertEqual(self.api.delete('/api/v1/dns/zones/acme.test./').status_code, 403)
        self.assertIn('acme.test.', self.powerdns.zones)

    def test_accounts_api(self):
        self.use_key(self.member)
        self.assertEqual([a['name'] for a in self.api.get('/api/v1/accounts/').json()['results']], ['acme'])
        self.assertEqual(self.api.get(f'/api/v1/accounts/{self.other.pk}/').status_code, 404)
        self.assertEqual(self.api.post('/api/v1/accounts/manage/', {'name': 'new'}).status_code, 403)
