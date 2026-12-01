from apps.globalSettings.registry import Setting, register, section

from .models.record import Record

section('records', 'Record types', order=20)

FORWARD_DEFAULT = ('A', 'AAAA', 'ALIAS', 'CAA', 'CNAME', 'LOC', 'MX', 'NS', 'PTR', 'SPF', 'SRV', 'TXT')
REVERSE_DEFAULT = ('LOC', 'NS', 'PTR', 'TXT')


def _flags(enabled):
    return {record_type: record_type in enabled for record_type, _ in Record.RECORD_TYPE_CHOICES}


register(Setting(
    key='dns.record_types',
    value_type=dict[str, bool],
    default=_flags(FORWARD_DEFAULT),
    label='Record types in forward zones',
    help='Record types that can be created and are shown in forward zones.',
    section='records',
    env='record_types',
    widget='flags',
    choices=tuple(Record.RECORD_TYPE_CHOICES),
    order=10,
))

register(Setting(
    key='dns.reverse_record_types',
    value_type=dict[str, bool],
    default=_flags(REVERSE_DEFAULT),
    label='Record types in reverse zones',
    help='Record types that can be created and are shown in in-addr.arpa and ip6.arpa zones.',
    section='records',
    env='reverse_record_types',
    widget='flags',
    choices=tuple(Record.RECORD_TYPE_CHOICES),
    order=20,
))


def enabled_record_types(zone_name: str) -> dict[str, bool]:
    """The record type flags that apply to a zone: reverse zones have their own list."""
    from apps.globalSettings.utils import get_setting

    reverse = zone_name.rstrip('.').endswith(('.in-addr.arpa', '.ip6.arpa'))
    return get_setting('dns.reverse_record_types' if reverse else 'dns.record_types')
