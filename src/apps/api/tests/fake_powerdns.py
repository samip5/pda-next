"""In-memory stand-in for PowerDNSService, so API tests never reach a real PowerDNS."""
from contextlib import ExitStack
from unittest import mock

from apps.api.dns.client import PowerDNSError


class FakePowerDNS:
    def __init__(self):
        self.zones = {}
        self.fail = False

    def _check(self):
        if self.fail:
            raise PowerDNSError('PowerDNS is down')

    def add_zone(self, name, account=''):
        self.zones[name] = {'name': name, 'id': name, 'kind': 'Native', 'account': account, 'dnssec': False,
                            'rrsets': [{'name': name, 'type': 'SOA', 'ttl': 3600,
                                        'records': [{'content': f'ns1.{name} admin.{name} 1 10800 3600 604800 3600',
                                                     'disabled': False}]}]}

    def _fqdn(self, zone_name, name):
        return name if name.endswith('.') else f'{name}.{zone_name}'

    # Read side: the real service turns client errors into empty results.
    def get_zones(self, server_id='localhost'):
        return [] if self.fail else [{k: v for k, v in z.items() if k != 'rrsets'} for z in self.zones.values()]

    def get_zone(self, zone_name, server_id='localhost'):
        # Like the real service: None for a missing zone, an error when PowerDNS is unreachable.
        self._check()
        zone = self.zones.get(zone_name)
        return dict(zone) if zone else None

    def get_records(self, zone_name, server_id='localhost'):
        self._check()
        return self.zones[zone_name]['rrsets']

    # Write side.
    def create_zone(self, zone_name, nameservers, kind='Native', server_id='localhost', account=None, **kwargs):
        self._check()
        self.add_zone(zone_name, account or '')
        self.zones[zone_name]['kind'] = kind
        if nameservers:
            self.zones[zone_name]['rrsets'].append({'name': zone_name, 'type': 'NS', 'ttl': 3600, 'records': [
                {'content': ns, 'disabled': False} for ns in nameservers]})
        return {'name': zone_name, 'kind': kind, 'account': account}

    def update_zone(self, zone_name, server_id='localhost', **kwargs):
        self._check()
        if 'account' in kwargs:
            self.zones[zone_name]['account'] = kwargs['account']
        return {}

    def delete_zone(self, zone_name, server_id='localhost'):
        self._check()
        self.zones.pop(zone_name, None)
        return True

    def create_record(self, zone_name, name, record_type, content, ttl=3600, server_id='localhost'):
        self._check()
        self.zones[zone_name]['rrsets'].append({'name': self._fqdn(zone_name, name), 'type': record_type, 'ttl': ttl,
                                                'records': [{'content': content, 'disabled': False}]})
        return {}

    def update_record(self, zone_name, name, record_type, old_content, new_content, ttl=3600, server_id='localhost'):
        self._check()
        for rrset in self.zones[zone_name]['rrsets']:
            if rrset['name'] == self._fqdn(zone_name, name) and rrset['type'] == record_type:
                for record in rrset['records']:
                    if record['content'] == old_content:
                        record['content'] = new_content
                rrset['ttl'] = ttl
        return {}

    def delete_record(self, zone_name, name, record_type, content, server_id='localhost'):
        self._check()
        rrsets = self.zones[zone_name]['rrsets']
        for rrset in rrsets:
            if rrset['name'] == self._fqdn(zone_name, name) and rrset['type'] == record_type:
                rrset['records'] = [r for r in rrset['records'] if r['content'] != content]
        self.zones[zone_name]['rrsets'] = [r for r in rrsets if r['records']]
        return {}

    def create_dnssec_key(self, zone_name, keytype='ksk', server_id='localhost'):
        self._check()
        self.zones[zone_name]['dnssec'] = True
        return {'id': 1, 'keytype': keytype, 'active': True}

    def disable_dnssec(self, zone_name, server_id='localhost'):
        self._check()
        self.zones[zone_name]['dnssec'] = False
        return {}


def patch_powerdns(test_case, fake=None):
    """Route every PowerDNS call of the DNS helpers and API views to ``fake`` for one test."""
    fake = fake or FakePowerDNS()
    stack = ExitStack()
    stack.enter_context(mock.patch('apps.api.dns.helpers.service', fake))
    stack.enter_context(mock.patch('apps.api.dns.views.PowerDNSService', return_value=fake))
    test_case.addCleanup(stack.close)
    return fake
