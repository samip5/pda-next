import logging

from apps.rbac.registry import ScopeRef, ScopeType, register, register_scope

from .models.zone import Zone

logger = logging.getLogger('pda')

SCOPES = ('zone', 'account')


def _zone_name(name):
    return name if name.endswith('.') else f'{name}.'


def _parents(zone):
    if zone.account_id:
        yield ScopeRef('account', str(zone.account_id))


def _resolve(scope_id):
    # Zones live in PowerDNS; the table is only a cache, so fall back to asking PowerDNS.
    zone = Zone.objects.filter(name=_zone_name(scope_id)).select_related('account').first()
    if zone is not None:
        return zone
    from .helpers import get_zone

    try:
        return get_zone(scope_id)
    except Exception as exc:
        logger.warning('Could not resolve zone %s for an access check: %s', scope_id, exc)
        return None


def _choices():
    from .helpers import get_zones

    return [(z.name, z.name) for z in get_zones()]


register_scope(ScopeType(
    key='zone',
    label='Zone',
    model=Zone,
    identify=lambda zone: _zone_name(zone.name) if zone.name else None,
    parents=_parents,
    resolve=_resolve,
    choices=_choices,
))

register('zone.view', 'View zones', scopes=SCOPES)
register('zone.create', 'Create zones', 'Limited to an account, it allows creating zones in that account.',
         scopes=('account',))
register('zone.edit', 'Edit zones', 'Change the account a zone belongs to.', scopes=SCOPES)
register('zone.delete', 'Delete zones', scopes=SCOPES)
register('zone.soa_edit', 'Edit the SOA-EDIT-API setting', scopes=SCOPES)
register('zone.metadata_view', 'View zone metadata', scopes=SCOPES)
register('zone.metadata_edit', 'Edit zone metadata', 'AXFR, ALSO-NOTIFY and TSIG metadata.', scopes=SCOPES)
register('zone.dnssec_view', 'View DNSSEC keys', scopes=SCOPES)
register('zone.dnssec_edit', 'Manage DNSSEC keys', scopes=SCOPES)
register('record.view', 'View records', scopes=SCOPES)
register('record.create', 'Create records', scopes=SCOPES)
register('record.edit', 'Edit records', scopes=SCOPES)
register('record.delete', 'Delete records', scopes=SCOPES)
