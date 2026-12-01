"""Evaluates capabilities for users and API keys.

Rules: an explicit deny beats any allow, and nothing is allowed by default. A grant bound to a
scope applies only to an object inside that scope (a zone inside an account counts), so a check
without an object sees unscoped grants alone. Superusers are allowed everything. An API key with
roles or policies of its own is limited to what both the key and its owner are allowed; a key
without any acts with its owner's capabilities.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from django.db.models import Q

from .models import Effect, Policy, Role, RoleAssignment
from .registry import ScopeRef, matches, registry

logger = logging.getLogger('pda')

CACHE_ATTR = '_rbac_grants'


@dataclass(frozen=True)
class Grant:
    pattern: str
    effect: str
    scopes: frozenset[ScopeRef]
    source: str

    def applies(self, key: str, targets: frozenset[ScopeRef]) -> bool:
        return matches(self.pattern, key) and self.scopes <= targets

    @property
    def scope_label(self) -> str:
        if not self.scopes:
            return 'Global'
        return ', '.join(registry.describe_scope(s) for s in sorted(self.scopes, key=str))


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    grants: tuple[Grant, ...] = ()


def _policy_grant(policy: Policy, extra_scope: Optional[ScopeRef], source: str) -> Grant:
    scopes = {s for s in (policy.scope, extra_scope) if s is not None}
    return Grant(policy.permission, policy.effect, frozenset(scopes), source)


def _role_grants(assignments: Iterable[tuple[int, Optional[ScopeRef], str]]) -> list[Grant]:
    assignments = list(assignments)
    role_ids = {role_id for role_id, _, _ in assignments}
    by_role: dict[int, list[Policy]] = {}
    for policy in Policy.objects.filter(role_id__in=role_ids):
        by_role.setdefault(policy.role_id, []).append(policy)
    grants = []
    for role_id, scope, source in assignments:
        for policy in by_role.get(role_id, ()):
            grants.append(_policy_grant(policy, scope, source))
    return grants


def implicit_assignments(user) -> list[tuple[str, Optional[ScopeRef], str]]:
    """``(role name, scope, provider name)`` for every role a provider grants the user."""
    found = []
    for provider_name, provider in registry.providers:
        for role_name, scope in provider(user):
            found.append((role_name, scope, provider_name))
    return found


def _user_grants(user) -> list[Grant]:
    group_ids = list(user.groups.values_list('id', flat=True))
    grants = [
        _policy_grant(p, None, f'Direct policy on user {user}')
        for p in Policy.objects.filter(user=user)
    ]
    grants += [
        _policy_grant(p, None, f'Policy on group {p.group}')
        for p in Policy.objects.filter(group_id__in=group_ids).select_related('group')
    ]

    assignments = []
    for a in RoleAssignment.objects.filter(Q(user=user) | Q(group_id__in=group_ids)).select_related('role', 'group'):
        via = f'group {a.group}' if a.group_id else 'user'
        assignments.append((a.role_id, a.scope, f'Role {a.role} (assigned to {via})'))

    implicit = implicit_assignments(user)
    if implicit:
        roles = {r.name: r.id for r in Role.objects.filter(name__in={name for name, _, _ in implicit})}
        for role_name, scope, provider_name in implicit:
            if role_name in roles:
                assignments.append((roles[role_name], scope, f'Role {role_name} ({provider_name})'))
            else:
                logger.warning('RBAC provider %s names unknown role %r', provider_name, role_name)

    return grants + _role_grants(assignments)


def _api_key_grants(api_key) -> list[Grant]:
    grants = [
        _policy_grant(p, None, f'Policy on API key {api_key.name}')
        for p in Policy.objects.filter(api_key=api_key)
    ]
    assignments = [
        (a.role_id, a.scope, f'Role {a.role} (assigned to API key {api_key.name})')
        for a in RoleAssignment.objects.filter(api_key=api_key).select_related('role')
    ]
    return grants + _role_grants(assignments)


def grants_for(subject) -> list[Grant]:
    """Every grant that applies to a user or an API key, cached on the object for its lifetime."""
    cached = getattr(subject, CACHE_ATTR, None)
    if cached is None:
        from apps.api.models import UserAPIKey

        cached = _api_key_grants(subject) if isinstance(subject, UserAPIKey) else _user_grants(subject)
        setattr(subject, CACHE_ATTR, cached)
    return cached


def invalidate(*subjects) -> None:
    for subject in subjects:
        if subject is not None and hasattr(subject, CACHE_ATTR):
            delattr(subject, CACHE_ATTR)


def _decide(grants: list[Grant], key: str, targets: frozenset[ScopeRef]) -> Decision:
    applicable = tuple(g for g in grants if g.applies(key, targets))
    denies = tuple(g for g in applicable if g.effect == Effect.DENY)
    if denies:
        return Decision(False, 'Denied by ' + '; '.join(g.source for g in denies), applicable)
    allows = tuple(g for g in applicable if g.effect == Effect.ALLOW)
    if allows:
        return Decision(True, 'Allowed by ' + '; '.join(g.source for g in allows), applicable)
    return Decision(False, 'No policy grants it', applicable)


def _is_active_user(user) -> bool:
    return bool(user is not None and getattr(user, 'is_authenticated', False) and getattr(user, 'is_active', False))


def explain(user, key: str, obj: Any = None, api_key=None) -> Decision:
    """The decision for ``key`` on ``obj`` with the grants that produced it, for auditing."""
    if registry.get(key) is None:
        logger.warning('RBAC check for unregistered capability %r', key)
        return Decision(False, f'Unknown capability {key}')
    if not _is_active_user(user):
        return Decision(False, 'Not signed in or inactive')

    targets = registry.scopes_of(obj)
    if user.is_superuser:
        decision = Decision(True, 'Superuser')
    else:
        decision = _decide(grants_for(user), key, targets)

    if decision.allowed and api_key is not None:
        key_grants = grants_for(api_key)
        if key_grants:
            key_decision = _decide(key_grants, key, targets)
            if not key_decision.allowed:
                return Decision(False, f'API key {api_key.name}: {key_decision.reason}', key_decision.grants)
    return decision


def has_perm(user, key: str, obj: Any = None, api_key=None) -> bool:
    return explain(user, key, obj, api_key).allowed


def has_area_perm(user, area: str, api_key=None) -> bool:
    """True when any capability of ``area`` is allowed without a scope."""
    return any(has_perm(user, p.key, None, api_key) for p in registry.areas().get(area, ()))


def filter_allowed(user, key: str, objects: Iterable[Any], api_key=None) -> list[Any]:
    return [obj for obj in objects if has_perm(user, key, obj, api_key)]
