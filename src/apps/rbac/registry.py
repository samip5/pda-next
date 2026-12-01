"""Pluggable catalogue of capabilities, scope types and implicit role providers.

Each app declares what it offers in its own ``rbac.py`` module, which ``RBACConfig.ready``
imports. Nothing here touches the database.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

KEY_RE = re.compile(r'^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$')
PATTERN_RE = re.compile(r'^(\*|[a-z][a-z0-9_]*\.\*|[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*)$')


@dataclass(frozen=True)
class ScopeRef:
    """One concrete object a policy or assignment can be bound to, e.g. ``("zone", "example.com.")``."""

    type: str
    id: str

    def __str__(self) -> str:
        return f'{self.type}:{self.id}'

    @classmethod
    def parse(cls, value: str) -> 'ScopeRef':
        scope_type, sep, scope_id = (value or '').partition(':')
        if not sep or not scope_type or not scope_id:
            raise ValueError(f'Invalid scope reference: {value!r}')
        return cls(scope_type, scope_id)


@dataclass(frozen=True)
class Permission:
    key: str
    label: str
    description: str = ''
    scopes: tuple[str, ...] = ()

    @property
    def area(self) -> str:
        return self.key.split('.', 1)[0]


@dataclass(frozen=True)
class ScopeType:
    """How objects of one model are identified and which broader scopes contain them.

    ``identify(obj)`` returns the object's scope id; ``parents(obj)`` the ``ScopeRef``s that
    enclose it (a zone's account); ``resolve(id)`` loads the object back, or ``None``;
    ``choices()`` lists ``(id, label)`` pairs for pickers.
    """

    key: str
    label: str
    model: Optional[type] = None
    identify: Callable[[Any], Optional[str]] = lambda obj: str(obj.pk) if obj.pk is not None else None
    parents: Callable[[Any], Iterable[ScopeRef]] = lambda obj: ()
    resolve: Callable[[str], Any] = lambda scope_id: None
    choices: Callable[[], Iterable[tuple[str, str]]] = lambda: ()
    describe: Callable[[str], str] = lambda scope_id: scope_id


# A provider maps a user to the roles they hold implicitly, as ``(role name, ScopeRef or None)``.
AssignmentProvider = Callable[[Any], Iterable[tuple[str, Optional[ScopeRef]]]]


@dataclass
class Registry:
    permissions: dict[str, Permission] = field(default_factory=dict)
    scope_types: dict[str, ScopeType] = field(default_factory=dict)
    providers: list[tuple[str, AssignmentProvider]] = field(default_factory=list)

    def register(self, key: str, label: str, description: str = '', scopes: Iterable[str] = ()) -> Permission:
        if not KEY_RE.match(key):
            raise ValueError(f'Capability keys are "area.action": {key!r}')
        if key in self.permissions:
            raise ValueError(f'Capability {key!r} is already registered')
        perm = Permission(key, label, description, tuple(scopes))
        self.permissions[key] = perm
        return perm

    def register_scope(self, scope_type: ScopeType) -> ScopeType:
        if scope_type.key in self.scope_types:
            raise ValueError(f'Scope type {scope_type.key!r} is already registered')
        self.scope_types[scope_type.key] = scope_type
        return scope_type

    def register_provider(self, name: str, provider: AssignmentProvider) -> None:
        self.providers.append((name, provider))

    def get(self, key: str) -> Optional[Permission]:
        return self.permissions.get(key)

    def areas(self) -> dict[str, list[Permission]]:
        grouped: dict[str, list[Permission]] = {}
        for perm in sorted(self.permissions.values(), key=lambda p: p.key):
            grouped.setdefault(perm.area, []).append(perm)
        return grouped

    def expand(self, pattern: str) -> list[Permission]:
        """Registered capabilities a policy pattern (``*``, ``zone.*`` or a key) covers."""
        return [p for key, p in sorted(self.permissions.items()) if matches(pattern, key)]

    def validate_pattern(self, pattern: str) -> None:
        if not PATTERN_RE.match(pattern or ''):
            raise ValueError(f'Not a capability or wildcard: {pattern!r}')
        if not self.expand(pattern):
            raise ValueError(f'{pattern!r} matches no registered capability')

    def scope_allowed(self, pattern: str, scope: Optional[ScopeRef]) -> bool:
        """A scoped policy only makes sense when every capability it covers accepts that scope."""
        if scope is None:
            return True
        if scope.type not in self.scope_types:
            return False
        return all(scope.type in perm.scopes for perm in self.expand(pattern))

    def scope_type_for(self, obj: Any) -> Optional[ScopeType]:
        for scope_type in self.scope_types.values():
            if scope_type.model is not None and isinstance(obj, scope_type.model):
                return scope_type
        return None

    def scopes_of(self, obj: Any) -> frozenset[ScopeRef]:
        """The object's own scope plus every scope enclosing it; empty when it is not scopable."""
        if obj is None:
            return frozenset()
        if isinstance(obj, ScopeRef):
            scope_type = self.scope_types.get(obj.type)
            resolved = scope_type.resolve(obj.id) if scope_type else None
            return frozenset({obj, *(self.scopes_of(resolved) if resolved is not None else ())})
        scope_type = self.scope_type_for(obj)
        if scope_type is None:
            return frozenset()
        own_id = scope_type.identify(obj)
        refs = set(scope_type.parents(obj))
        if own_id:
            refs.add(ScopeRef(scope_type.key, own_id))
        return frozenset(refs)

    def describe_scope(self, scope: Optional[ScopeRef]) -> str:
        if scope is None:
            return 'Global'
        scope_type = self.scope_types.get(scope.type)
        if scope_type is None:
            return str(scope)
        return f'{scope_type.label}: {scope_type.describe(scope.id)}'

    def scope_choices(self) -> list[tuple[str, list[tuple[str, str]]]]:
        """Grouped ``(label, [("type:id", name), ...])`` for a scope picker."""
        groups = []
        for scope_type in self.scope_types.values():
            try:
                items = list(scope_type.choices())
            except Exception:  # A picker must still render when PowerDNS is unreachable.
                items = []
            groups.append((scope_type.label, [(str(ScopeRef(scope_type.key, i)), name) for i, name in items]))
        return groups


def matches(pattern: str, key: str) -> bool:
    return pattern == key or pattern == '*' or (pattern.endswith('.*') and fnmatch.fnmatchcase(key, pattern))


registry = Registry()

register = registry.register
register_scope = registry.register_scope
register_provider = registry.register_provider
