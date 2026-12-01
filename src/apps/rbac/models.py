"""Roles, policies and role assignments (upstream PowerDNS-Admin/pda-next#2).

A policy allows or denies one capability pattern for exactly one holder: a role, a user, a group
or a user API key. A role assignment gives a role to a user, group or API key. Both may be bound
to a scope (an account, zone or template); unscoped means everywhere.
"""
from __future__ import annotations

from typing import Optional

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.api.models import UserAPIKey

from .registry import ScopeRef, registry


class Effect(models.TextChoices):
    ALLOW = 'allow', 'Allow'
    DENY = 'deny', 'Deny'


class Role(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.CharField(max_length=255, blank=True, default='')
    is_system = models.BooleanField(
        default=False,
        help_text='Built-in role: its policies can be edited, but it cannot be renamed or deleted.',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'pda_rbac_roles'
        ordering = ['name']

    def __str__(self) -> str:
        return self.name


HOLDER_FIELDS = ('role', 'user', 'group', 'api_key')
SUBJECT_FIELDS = ('user', 'group', 'api_key')


def _exactly_one(fields: tuple[str, ...]) -> Q:
    condition = Q()
    for chosen in fields:
        branch = Q(**{f'{chosen}__isnull': False})
        for other in fields:
            if other != chosen:
                branch &= Q(**{f'{other}__isnull': True})
        condition |= branch
    return condition


class ScopedMixin(models.Model):
    scope_type = models.CharField(max_length=50, blank=True, default='')
    scope_id = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        abstract = True

    @property
    def scope(self) -> Optional[ScopeRef]:
        return ScopeRef(self.scope_type, self.scope_id) if self.scope_type else None

    @scope.setter
    def scope(self, value: Optional[ScopeRef]) -> None:
        self.scope_type = value.type if value else ''
        self.scope_id = value.id if value else ''

    @property
    def scope_label(self) -> str:
        return registry.describe_scope(self.scope)

    def _clean_scope(self) -> None:
        if bool(self.scope_type) != bool(self.scope_id):
            raise ValidationError('A scope needs both a type and an id.')
        if self.scope_type and self.scope_type not in registry.scope_types:
            raise ValidationError(f'Unknown scope type {self.scope_type!r}.')


class HolderMixin:
    @property
    def holder(self):
        for name in HOLDER_FIELDS:
            value = getattr(self, f'{name}_id', None)
            if value is not None:
                return getattr(self, name)
        return None

    @property
    def holder_kind(self) -> str:
        for name in HOLDER_FIELDS:
            if getattr(self, f'{name}_id', None) is not None:
                return name
        return ''

    @property
    def holder_label(self) -> str:
        kind = self.holder_kind
        holder = self.holder
        if kind == 'api_key':
            return f'API key {holder.name} ({holder.prefix}) of {holder.user}'
        return f'{kind.replace("_", " ").capitalize()} {holder}'


class Policy(HolderMixin, ScopedMixin):
    permission = models.CharField(
        max_length=150,
        help_text='A capability key ("zone.edit") or wildcard ("zone.*", "*").',
    )
    effect = models.CharField(max_length=5, choices=Effect.choices, default=Effect.ALLOW)
    role = models.ForeignKey(Role, null=True, blank=True, on_delete=models.CASCADE, related_name='policies')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name='rbac_policies'
    )
    group = models.ForeignKey(Group, null=True, blank=True, on_delete=models.CASCADE, related_name='rbac_policies')
    api_key = models.ForeignKey(
        UserAPIKey, null=True, blank=True, on_delete=models.CASCADE, related_name='rbac_policies'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'pda_rbac_policies'
        ordering = ['permission', 'effect']
        constraints = [
            models.CheckConstraint(condition=_exactly_one(HOLDER_FIELDS), name='rbac_policy_one_holder'),
        ]

    def __str__(self) -> str:
        return f'{self.effect} {self.permission} ({self.scope_label}) for {self.holder_label}'

    def clean(self) -> None:
        super().clean()
        if sum(getattr(self, f'{n}_id', None) is not None for n in HOLDER_FIELDS) != 1:
            raise ValidationError('A policy belongs to exactly one role, user, group or API key.')
        try:
            registry.validate_pattern(self.permission)
        except ValueError as exc:
            raise ValidationError({'permission': str(exc)}) from exc
        self._clean_scope()
        if not registry.scope_allowed(self.permission, self.scope):
            raise ValidationError(f'{self.permission} cannot be limited to a {self.scope_type}.')


class RoleAssignment(HolderMixin, ScopedMixin):
    role = models.ForeignKey(Role, on_delete=models.CASCADE, related_name='assignments')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name='rbac_roles'
    )
    group = models.ForeignKey(Group, null=True, blank=True, on_delete=models.CASCADE, related_name='rbac_roles')
    api_key = models.ForeignKey(UserAPIKey, null=True, blank=True, on_delete=models.CASCADE, related_name='rbac_roles')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'pda_rbac_role_assignments'
        ordering = ['role__name']
        constraints = [
            models.CheckConstraint(condition=_exactly_one(SUBJECT_FIELDS), name='rbac_assignment_one_subject'),
        ]

    # The role itself is not the holder of an assignment; the subject is.
    @property
    def holder(self):
        for name in SUBJECT_FIELDS:
            if getattr(self, f'{name}_id', None) is not None:
                return getattr(self, name)
        return None

    @property
    def holder_kind(self) -> str:
        for name in SUBJECT_FIELDS:
            if getattr(self, f'{name}_id', None) is not None:
                return name
        return ''

    def __str__(self) -> str:
        return f'{self.role} ({self.scope_label}) for {self.holder_label}'

    def clean(self) -> None:
        super().clean()
        if sum(getattr(self, f'{n}_id', None) is not None for n in SUBJECT_FIELDS) != 1:
            raise ValidationError('A role is assigned to exactly one user, group or API key.')
        self._clean_scope()
