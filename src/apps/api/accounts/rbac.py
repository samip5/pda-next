from apps.rbac.registry import ScopeRef, ScopeType, register, register_provider, register_scope

from .models.account import Account, AccountMembership

SCOPES = ('account',)


def _describe(scope_id):
    account = Account.objects.filter(pk=scope_id).only('name').first() if _is_uuid(scope_id) else None
    return account.name if account else scope_id


def _resolve(scope_id):
    return Account.objects.filter(pk=scope_id).first() if _is_uuid(scope_id) else None


def _is_uuid(value):
    import uuid

    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


register_scope(ScopeType(
    key='account',
    label='Account',
    model=Account,
    identify=lambda account: str(account.pk) if account.pk else None,
    resolve=_resolve,
    choices=lambda: [(str(a.pk), a.name) for a in Account.objects.order_by('name')],
    describe=_describe,
))

register('account.view', 'View accounts', scopes=SCOPES)
register('account.create', 'Create accounts')
register('account.edit', 'Edit accounts', 'Name, contact details, owner and members.', scopes=SCOPES)
register('account.delete', 'Delete accounts', scopes=SCOPES)

OWNER_ROLE = 'Account Owner'
MEMBER_ROLE = 'Account Member'


def account_roles(user):
    """Owners and members of an account hold the matching built-in role within that account."""
    owned = set(Account.objects.filter(owner=user).values_list('pk', flat=True))
    owned |= set(
        AccountMembership.objects.filter(
            user=user, role__in=[AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN]
        ).values_list('account_id', flat=True)
    )
    member = set(Account.objects.filter(members=user).values_list('pk', flat=True))
    member |= set(
        AccountMembership.objects.filter(user=user, role=AccountMembership.Role.MEMBER).values_list('account_id', flat=True)
    )
    for pk in owned:
        yield OWNER_ROLE, ScopeRef('account', str(pk))
    for pk in member - owned:
        yield MEMBER_ROLE, ScopeRef('account', str(pk))


register_provider('account membership', account_roles)
