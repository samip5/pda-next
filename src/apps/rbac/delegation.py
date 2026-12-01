"""Stops privilege escalation through access management.

Whoever grants access may only grant what they hold themselves at that scope; this covers adding
an allow policy, removing a deny policy, assigning a role and adding someone to a group.
Restricting (adding a deny, removing an allow, unassigning) needs no such check. Superusers may
grant anything.
"""
from __future__ import annotations

from typing import Iterable, Optional

from . import engine
from .models import Effect, Policy, Role
from .registry import ScopeRef, registry


def missing(actor, pattern: str, scope: Optional[ScopeRef]) -> list[str]:
    """Capabilities ``pattern`` covers that ``actor`` does not hold at ``scope``."""
    if actor.is_superuser:
        return []
    return [p.key for p in registry.expand(pattern) if not engine.has_perm(actor, p.key, scope)]


def _missing_for_policies(actor, policies: Iterable[Policy], scope: Optional[ScopeRef]) -> list[str]:
    gaps: list[str] = []
    for policy in policies:
        if policy.effect == Effect.ALLOW:
            gaps += missing(actor, policy.permission, policy.scope or scope)
    return sorted(set(gaps))


def missing_for_role(actor, role: Role, scope: Optional[ScopeRef]) -> list[str]:
    return _missing_for_policies(actor, role.policies.all(), scope)


def missing_for_group(actor, group) -> list[str]:
    gaps = _missing_for_policies(actor, Policy.objects.filter(group=group), None)
    for assignment in group.rbac_roles.select_related('role'):
        gaps += missing_for_role(actor, assignment.role, assignment.scope)
    return sorted(set(gaps))


def refusal(gaps: list[str]) -> str:
    return 'You can only grant what you hold yourself. Missing: ' + ', '.join(gaps)
