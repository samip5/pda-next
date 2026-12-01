from django.contrib.auth.models import Group
from django.test import TestCase

from apps.api.accounts.models import Account
from apps.api.dns.models import Zone
from apps.api.models import UserAPIKey
from apps.rbac import engine
from apps.rbac.models import Effect, Policy, Role, RoleAssignment
from apps.rbac.registry import ScopeRef, registry
from apps.users.models import CustomUser


class EngineTests(TestCase):
    def setUp(self):
        self.alice = CustomUser.objects.create_user('alice', 'alice@example.com', 'pw')
        self.bob = CustomUser.objects.create_user('bob', 'bob@example.com', 'pw')
        self.root = CustomUser.objects.create_superuser('root', 'root@example.com', 'pw')
        self.acme = Account.objects.create(name='acme')
        self.other = Account.objects.create(name='other')
        # PowerDNS hands zones out unsaved; the checks must work on those.
        self.zone = Zone(name='acme.test.', account=self.acme)
        self.foreign_zone = Zone(name='other.test.', account=self.other)

    def allowed(self, user, key, obj=None, api_key=None):
        engine.invalidate(user, api_key)
        return engine.has_perm(user, key, obj, api_key)

    def test_nothing_is_allowed_by_default(self):
        self.assertFalse(self.allowed(self.alice, 'zone.view', self.zone))
        self.assertFalse(self.allowed(self.alice, 'admin.dashboard'))

    def test_superuser_is_allowed_everything(self):
        self.assertTrue(self.allowed(self.root, 'zone.delete', self.zone))
        self.assertTrue(self.allowed(self.root, 'role.edit'))

    def test_unknown_capability_is_refused(self):
        self.assertFalse(self.allowed(self.root, 'zone.fly'))

    def test_inactive_user_is_refused(self):
        Policy.objects.create(user=self.alice, permission='*')
        self.alice.is_active = False
        self.assertFalse(self.allowed(self.alice, 'zone.view'))

    def test_global_policy_applies_everywhere(self):
        Policy.objects.create(user=self.alice, permission='zone.view')
        self.assertTrue(self.allowed(self.alice, 'zone.view'))
        self.assertTrue(self.allowed(self.alice, 'zone.view', self.zone))
        self.assertFalse(self.allowed(self.alice, 'zone.edit', self.zone))

    def test_wildcards(self):
        Policy.objects.create(user=self.alice, permission='record.*')
        self.assertTrue(self.allowed(self.alice, 'record.delete', self.zone))
        self.assertFalse(self.allowed(self.alice, 'zone.view', self.zone))

    def test_deny_beats_allow(self):
        Policy.objects.create(user=self.alice, permission='zone.*')
        Policy.objects.create(user=self.alice, permission='zone.delete', effect=Effect.DENY,
                              scope_type='zone', scope_id='acme.test.')
        self.assertFalse(self.allowed(self.alice, 'zone.delete', self.zone))
        self.assertTrue(self.allowed(self.alice, 'zone.delete', self.foreign_zone))
        self.assertTrue(self.allowed(self.alice, 'zone.edit', self.zone))

    def test_zone_scope_applies_to_that_zone_only(self):
        Policy.objects.create(user=self.alice, permission='record.edit', scope_type='zone', scope_id='acme.test.')
        self.assertTrue(self.allowed(self.alice, 'record.edit', self.zone))
        self.assertFalse(self.allowed(self.alice, 'record.edit', self.foreign_zone))
        self.assertFalse(self.allowed(self.alice, 'record.edit'))

    def test_account_scope_covers_its_zones(self):
        role = Role.objects.get(name='Zone Editor')
        RoleAssignment.objects.create(role=role, user=self.alice, scope_type='account', scope_id=str(self.acme.pk))
        self.assertTrue(self.allowed(self.alice, 'record.create', self.zone))
        self.assertFalse(self.allowed(self.alice, 'record.create', self.foreign_zone))
        self.assertFalse(self.allowed(self.alice, 'zone.delete', self.zone))

    def test_account_membership_grants_builtin_roles(self):
        self.acme.owner = self.alice
        self.acme.save()
        self.acme.members.add(self.bob)
        self.assertTrue(self.allowed(self.alice, 'zone.delete', self.zone))
        self.assertTrue(self.allowed(self.alice, 'zone.create', self.acme))
        self.assertTrue(self.allowed(self.bob, 'record.edit', self.zone))
        self.assertFalse(self.allowed(self.bob, 'zone.delete', self.zone))
        self.assertFalse(self.allowed(self.bob, 'record.view', self.foreign_zone))
        self.assertFalse(self.allowed(self.bob, 'record.view'))

    def test_builtin_role_edits_change_what_members_get(self):
        self.acme.members.add(self.bob)
        Policy.objects.create(role=Role.objects.get(name='Account Member'), permission='record.delete',
                              effect=Effect.DENY)
        self.assertFalse(self.allowed(self.bob, 'record.delete', self.zone))
        self.assertTrue(self.allowed(self.bob, 'record.edit', self.zone))

    def test_group_roles_and_policies(self):
        ops = Group.objects.create(name='ops')
        self.alice.groups.add(ops)
        RoleAssignment.objects.create(role=Role.objects.get(name='Auditor'), group=ops)
        Policy.objects.create(group=ops, permission='cache.flush')
        self.assertTrue(self.allowed(self.alice, 'activity.view'))
        self.assertTrue(self.allowed(self.alice, 'cache.flush'))
        self.assertFalse(self.allowed(self.alice, 'zone.edit', self.zone))

    def test_every_user_holds_the_user_role(self):
        self.assertTrue(self.allowed(self.alice, 'apikey.manage_own'))

    def test_api_key_without_rules_acts_as_its_owner(self):
        key, _ = UserAPIKey.objects.create_key(name='ci', user=self.root)
        self.assertTrue(self.allowed(self.root, 'zone.delete', self.zone, key))

    def test_api_key_rules_narrow_its_owner(self):
        key, _ = UserAPIKey.objects.create_key(name='ci', user=self.root)
        Policy.objects.create(api_key=key, permission='record.*', scope_type='zone', scope_id='acme.test.')
        self.assertTrue(self.allowed(self.root, 'record.edit', self.zone, key))
        self.assertFalse(self.allowed(self.root, 'record.edit', self.foreign_zone, key))
        self.assertFalse(self.allowed(self.root, 'zone.delete', self.zone, key))

    def test_api_key_cannot_exceed_its_owner(self):
        key, _ = UserAPIKey.objects.create_key(name='ci', user=self.alice)
        Policy.objects.create(api_key=key, permission='*')
        self.assertFalse(self.allowed(self.alice, 'zone.delete', self.zone, key))

    def test_django_has_perm_and_module_perms(self):
        Policy.objects.create(user=self.alice, permission='zone.view')
        self.assertTrue(self.alice.has_perm('zone.view'))
        self.assertTrue(self.alice.has_module_perms('zone'))
        self.assertFalse(self.alice.has_perm('zone.edit'))
        self.assertFalse(self.alice.has_module_perms('user'))

    def test_explain_names_the_source(self):
        Policy.objects.create(user=self.alice, permission='zone.view')
        decision = engine.explain(self.alice, 'zone.view', self.zone)
        self.assertTrue(decision.allowed)
        self.assertIn('Direct policy on user alice', decision.reason)

    def test_scope_ref_resolves_parents(self):
        self.assertIn(ScopeRef('account', str(self.acme.pk)), registry.scopes_of(self.zone))


class RegistryTests(TestCase):
    def test_policy_validation(self):
        policy = Policy(user=CustomUser.objects.create_user('carol'), permission='zone.view',
                        scope_type='template', scope_id='1')
        with self.assertRaises(Exception):
            policy.full_clean()
        policy.scope_type, policy.scope_id = 'zone', 'x.test.'
        policy.full_clean()

    def test_wildcard_must_match_something(self):
        with self.assertRaises(ValueError):
            registry.validate_pattern('nothing.*')
        registry.validate_pattern('zone.*')
        registry.validate_pattern('*')
