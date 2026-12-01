"""Permissions manager, roles and the access panel (upstream PowerDNS-Admin/pda-next#3 and #4)."""
from __future__ import annotations

from typing import Optional

from django.contrib import messages
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from apps.api.activity.helpers import addActivityLog
from apps.api.activity.models.activity import ActionType
from apps.api.models import UserAPIKey
from apps.users.models import CustomUser

from . import delegation, engine
from .decorators import rbac_required, require
from .forms import RoleForm
from .models import Effect, Policy, Role, RoleAssignment
from .registry import ScopeRef, matches, registry

HOLDER_MODELS = {'user': CustomUser, 'group': Group, 'api_key': UserAPIKey, 'role': Role}


def manage_capability(kind: str) -> str:
    return {'user': 'user.manage_access', 'api_key': 'user.manage_access',
            'group': 'group.manage_access', 'role': 'role.edit'}[kind]


def _owner(kind: str, holder):
    if kind == 'user':
        return holder
    if kind == 'api_key':
        return holder.user
    return None


def can_manage(request, kind: str, holder) -> bool:
    owner = _owner(kind, holder)
    if owner is not None and owner.is_superuser and not request.user.is_superuser:
        return False
    if kind == 'role' and holder.name == 'Administrator' and not request.user.is_superuser:
        return False
    return engine.has_perm(request.user, manage_capability(kind))


def permission_choices() -> list[tuple[str, str]]:
    choices = [('*', 'Every capability (*)')]
    for area, perms in registry.areas().items():
        choices.append((f'{area}.*', f'Every {area} capability ({area}.*)'))
        choices += [(p.key, f'{p.key} - {p.label}') for p in perms]
    return choices


def _panel(request, kind: str, holder, scope_choices) -> dict:
    holder_filter = {kind: holder}
    panel = {
        'kind': kind,
        'holder': holder,
        'can_manage': can_manage(request, kind, holder),
        'policies': Policy.objects.filter(**holder_filter),
        'assignments': RoleAssignment.objects.filter(**holder_filter).select_related('role') if kind != 'role' else [],
        'roles': Role.objects.all(),
        'permission_choices': permission_choices(),
        'scope_choices': scope_choices,
        'effects': Effect.choices,
    }
    return panel


def access_context(request, kind: str, holder) -> dict:
    """Template context for a holder's access panel; for a user also its API keys and an audit."""
    scope_choices = registry.scope_choices()
    context = {'access': _panel(request, kind, holder, scope_choices)}
    if kind == 'user':
        context['implicit_roles'] = [
            {'role': role, 'scope': registry.describe_scope(scope), 'source': source}
            for role, scope, source in engine.implicit_assignments(holder)
        ]
        context['api_key_panels'] = [
            _panel(request, 'api_key', key, scope_choices) for key in holder.api_keys.filter(revoked=False)
        ]
        context['effective'] = [
            (perm, engine.explain(holder, perm.key)) for perm in sorted(registry.permissions.values(), key=lambda p: p.key)
        ]
    return context


def _scope_from(data) -> Optional[ScopeRef]:
    raw = data.get('scope', '')
    if not raw:
        return None
    try:
        scope = ScopeRef.parse(raw)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    if scope.type not in registry.scope_types:
        raise ValidationError(f'Unknown scope type {scope.type}')
    return scope


def _back(request, fallback: str):
    target = request.POST.get('next') or request.META.get('HTTP_REFERER', '')
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()},
                                                   require_https=request.is_secure()):
        return redirect(target)
    return redirect(fallback)


@rbac_required('role.view')
def permissions(request):
    policies = list(Policy.objects.select_related('role'))
    rows = []
    for area, perms in registry.areas().items():
        for perm in perms:
            matching = [p for p in policies if matches(p.permission, perm.key)]
            rows.append({
                'perm': perm,
                'scopes': [registry.scope_types[s].label for s in perm.scopes if s in registry.scope_types],
                'roles': sorted({p.role.name for p in matching if p.role_id}),
                'direct_allow': sum(1 for p in matching if not p.role_id and p.effect == Effect.ALLOW),
                'deny': sum(1 for p in matching if p.effect == Effect.DENY),
            })
    return render(request, 'web/app/admin/rbac/permissions.html', {
        'active_tab': 'rbac_permissions',
        'page_title': _('Permissions'),
        'rows': rows,
    })


@rbac_required('role.view')
def permission(request, key):
    perm = registry.get(key)
    if perm is None:
        raise Http404
    candidates = {'*', f'{perm.area}.*', perm.key}
    policies = Policy.objects.filter(permission__in=candidates).select_related('role', 'user', 'group', 'api_key__user')
    role_ids = {p.role_id for p in policies if p.role_id}
    assignments = RoleAssignment.objects.filter(role_id__in=role_ids).select_related('role', 'user', 'group', 'api_key__user')
    implicit_roles = [name for name in Role.objects.filter(pk__in=role_ids).values_list('name', flat=True)
                      if name in ('User', 'Account Owner', 'Account Member')]
    return render(request, 'web/app/admin/rbac/permission.html', {
        'active_tab': 'rbac_permissions',
        'page_title': perm.key,
        'perm': perm,
        'scopes': [registry.scope_types[s].label for s in perm.scopes if s in registry.scope_types],
        'role_policies': [p for p in policies if p.role_id],
        'direct_policies': [p for p in policies if not p.role_id],
        'assignments': assignments,
        'implicit_roles': implicit_roles,
    })


@rbac_required('role.view')
def roles(request):
    form = RoleForm()
    if request.method == 'POST':
        require(request, 'role.create')
        form = RoleForm(request.POST)
        if form.is_valid():
            role = form.save()
            addActivityLog(ActionType.ROLE_CREATE, role.name, f'Description: {role.description}', request.user)
            return redirect('rbac:role', role.pk)
    listing = Role.objects.annotate(
        policy_count=Count('policies', distinct=True),
        assignment_count=Count('assignments', distinct=True),
    )
    return render(request, 'web/app/admin/rbac/roles.html', {
        'active_tab': 'rbac_roles',
        'page_title': _('Roles'),
        'roles': listing,
        'form': form,
    })


def _role(id) -> Role:
    role = Role.objects.filter(pk=id).first() if str(id).isdigit() else None
    if role is None:
        raise Http404
    return role


@rbac_required('role.view')
def role(request, id):
    role = _role(id)
    form = RoleForm(instance=role)
    if request.method == 'POST' and request.POST.get('form_type') == 'role':
        require(request, 'role.edit')
        if role.is_system:
            messages.error(request, _('Built-in roles cannot be renamed.'))
            return redirect('rbac:role', role.pk)
        old = (role.name, role.description)
        form = RoleForm(request.POST, instance=role)
        if form.is_valid():
            form.save()
            addActivityLog(ActionType.ROLE_UPDATE, role.name,
                           f'Name: {old[0]} -> {role.name}\nDescription: {old[1]} -> {role.description}', request.user)
            return redirect('rbac:role', role.pk)
    assignments = role.assignments.select_related('user', 'group', 'api_key__user')
    return render(request, 'web/app/admin/rbac/role.html', {
        'active_tab': 'rbac_roles',
        'page_title': role.name,
        'role': role,
        'form': form,
        'assignments': assignments,
        'users': CustomUser.objects.order_by('username'),
        'groups': Group.objects.order_by('name'),
        **access_context(request, 'role', role),
    })


@rbac_required('role.delete')
@require_POST
def delete_role(request, id):
    role = _role(id)
    if role.is_system:
        messages.error(request, _('Built-in roles cannot be deleted.'))
        return redirect('rbac:role', role.pk)
    name = role.name
    role.delete()
    addActivityLog(ActionType.ROLE_DELETE, name, f'Role {name} deleted', request.user)
    return redirect('rbac:roles')


def _holder(kind: str, id):
    model = HOLDER_MODELS.get(kind)
    holder = model.objects.filter(pk=id).first() if model is not None and str(id).isdigit() else None
    if holder is None:
        raise Http404
    return holder


@require_POST
def access(request, kind, id):
    """Grant or revoke a role or policy for a user, group, API key or (policies only) a role."""
    if not request.user.is_authenticated:
        raise PermissionDenied
    return _change(request, kind, _holder(kind, id), request.POST)


@require_POST
def assign_role(request, id):
    """Assign this role to the user or group picked on the role page."""
    if not request.user.is_authenticated:
        raise PermissionDenied
    role = _role(id)
    kind, _sep, holder_id = request.POST.get('holder', '').partition(':')
    if kind not in ('user', 'group'):
        messages.error(request, _('Choose a user or a group.'))
        return redirect('rbac:role', role.pk)
    data = request.POST.copy()
    data['action'], data['role'] = 'add_role', str(role.pk)
    return _change(request, kind, _holder(kind, holder_id), data)


def _change(request, kind, holder, data):
    if not can_manage(request, kind, holder):
        raise PermissionDenied(f'Missing capability {manage_capability(kind)}')
    action = data.get('action', '')
    fallback = {'user': 'pdaAdmin:users', 'group': 'pdaAdmin:groups', 'api_key': 'pdaAdmin:users',
                'role': 'rbac:roles'}[kind]
    try:
        summary = _apply(request, kind, holder, action, data)
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
        return _back(request, fallback)
    except PermissionDenied as exc:
        messages.error(request, str(exc))
        return _back(request, fallback)
    if summary:
        grant, text = summary
        addActivityLog(ActionType.ACCESS_GRANT if grant else ActionType.ACCESS_REVOKE, text[:255], text, request.user)
        messages.success(request, text)
    return _back(request, fallback)


def _holder_label(kind: str, holder) -> str:
    if kind == 'api_key':
        return f'API key {holder.name} of {holder.user}'
    return f'{kind.replace("_", " ")} {holder}'


def _apply(request, kind: str, holder, action: str, data):
    label = _holder_label(kind, holder)
    if action == 'add_policy':
        pattern = data.get('permission', '')
        effect = data.get('effect', Effect.ALLOW)
        scope = _scope_from(data)
        policy = Policy(permission=pattern, effect=effect, **{kind: holder})
        policy.scope = scope
        policy.full_clean()
        if effect == Effect.ALLOW:
            gaps = delegation.missing(request.user, pattern, scope)
            if gaps:
                raise PermissionDenied(delegation.refusal(gaps))
        _, created = Policy.objects.get_or_create(permission=pattern, effect=effect, scope_type=policy.scope_type,
                                                  scope_id=policy.scope_id, **{kind: holder})
        return (True, f'{effect} {pattern} ({policy.scope_label}) for {label}') if created else None

    if action == 'remove_policy':
        policy = Policy.objects.filter(pk=data.get('policy'), **{kind: holder}).first()
        if policy is None:
            raise ValidationError('That policy does not exist.')
        if policy.effect == Effect.DENY:
            gaps = delegation.missing(request.user, policy.permission, policy.scope)
            if gaps:
                raise PermissionDenied(delegation.refusal(gaps))
        text = f'Removed {policy.effect} {policy.permission} ({policy.scope_label}) from {label}'
        policy.delete()
        return False, text

    if kind == 'role':
        raise ValidationError('Roles hold policies, not other roles.')

    if action == 'add_role':
        role = Role.objects.filter(pk=data.get('role')).first()
        if role is None:
            raise ValidationError('Choose a role.')
        scope = _scope_from(data)
        assignment = RoleAssignment(role=role, **{kind: holder})
        assignment.scope = scope
        assignment.full_clean()
        gaps = delegation.missing_for_role(request.user, role, scope)
        if gaps:
            raise PermissionDenied(delegation.refusal(gaps))
        _, created = RoleAssignment.objects.get_or_create(role=role, scope_type=assignment.scope_type,
                                                          scope_id=assignment.scope_id, **{kind: holder})
        return (True, f'Assigned role {role} ({assignment.scope_label}) to {label}') if created else None

    if action == 'remove_role':
        assignment = RoleAssignment.objects.filter(pk=data.get('assignment'), **{kind: holder}).first()
        if assignment is None:
            raise ValidationError('That assignment does not exist.')
        text = f'Removed role {assignment.role} ({assignment.scope_label}) from {label}'
        assignment.delete()
        return False, text

    raise ValidationError(f'Unknown action {action!r}.')
