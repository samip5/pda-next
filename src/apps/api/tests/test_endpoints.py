from django.test import TestCase
from rest_framework.test import APIClient

from apps.api.accounts.models import Account
from apps.api.dns.models import Zone
from apps.api.templates.models import ZoneTemplate
from apps.api.tests.fake_powerdns import patch_powerdns
from apps.users.models import CustomUser


class EndpointTestCase(TestCase):
    def setUp(self):
        self.root = CustomUser.objects.create_superuser('root', 'root@example.com', 'pw')
        self.api = APIClient()
        self.api.force_authenticate(self.root)
        self.acme = Account.objects.create(name='acme')
        self.powerdns = patch_powerdns(self)
        self.powerdns.add_zone('acme.test.', str(self.acme.pk))

    def rrsets(self, zone, record_type):
        return [r for r in self.powerdns.zones[zone]['rrsets'] if r['type'] == record_type]


class ZoneEndpointTests(EndpointTestCase):
    def test_list(self):
        response = self.api.get('/api/v1/dns/zones/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual([z['name'] for z in response.json()], ['acme.test.'])
        self.assertEqual(response.json()[0]['account'], str(self.acme.pk))

    def test_create(self):
        response = self.api.post('/api/v1/dns/zones/', {
            'name': 'new.test', 'type': 'Master', 'account': str(self.acme.pk),
            'nameservers': ['ns1.example.net'],
        }, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['name'], 'new.test.')
        self.assertEqual(self.powerdns.zones['new.test.']['kind'], 'Master')
        self.assertEqual(self.rrsets('new.test.', 'NS')[0]['records'][0]['content'], 'ns1.example.net.')
        self.assertEqual(Zone.objects.get(name='new.test.').nameservers, ['ns1.example.net.'])

    def test_create_without_account_or_nameservers(self):
        response = self.api.post('/api/v1/dns/zones/', {'name': 'bare.test.'}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['nameservers'], [])

    def test_create_rejects_bad_input(self):
        for payload in ({'name': 'acme.test.'}, {'name': 'bad name!'}, {'name': 'x.test', 'type': 'Weird'},
                        {'name': 'x.test', 'account': '00000000-0000-0000-0000-000000000000'}, {}):
            with self.subTest(payload=payload):
                self.assertEqual(self.api.post('/api/v1/dns/zones/', payload, format='json').status_code, 400)

    def test_create_when_powerdns_fails(self):
        self.powerdns.fail = True
        response = self.api.post('/api/v1/dns/zones/', {'name': 'down.test.'}, format='json')
        self.assertEqual(response.status_code, 502)

    def test_retrieve_and_missing(self):
        self.assertEqual(self.api.get('/api/v1/dns/zones/acme.test/').json()['name'], 'acme.test.')
        self.assertEqual(self.api.get('/api/v1/dns/zones/nope.test./').status_code, 404)

    def test_update_account(self):
        other = Account.objects.create(name='other')
        response = self.api.post('/api/v1/dns/zones/acme.test./', {'account': str(other.pk)}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.powerdns.zones['acme.test.']['account'], str(other.pk))
        self.assertEqual(response.json()['account'], str(other.pk))

    def test_delete(self):
        self.assertEqual(self.api.delete('/api/v1/dns/zones/acme.test./').status_code, 204)
        self.assertNotIn('acme.test.', self.powerdns.zones)
        self.assertEqual(self.api.delete('/api/v1/dns/zones/acme.test./').status_code, 404)

    def test_cached_zone_is_served_while_powerdns_is_down(self):
        self.api.get('/api/v1/dns/zones/acme.test./')
        self.powerdns.fail = True
        self.assertEqual(self.api.get('/api/v1/dns/zones/acme.test./').status_code, 200)

    def test_dnssec(self):
        self.assertEqual(self.api.post('/api/v1/dns/zones/acme.test/dnssec/').status_code, 201)
        self.assertTrue(self.powerdns.zones['acme.test.']['dnssec'])
        self.assertEqual(self.api.delete('/api/v1/dns/zones/acme.test/dnssec/').status_code, 204)
        self.assertFalse(self.powerdns.zones['acme.test.']['dnssec'])
        self.assertEqual(self.api.post('/api/v1/dns/zones/nope.test/dnssec/').status_code, 404)


class RecordEndpointTests(EndpointTestCase):
    url = '/api/v1/dns/zones/acme.test./records/'

    def create(self, **record):
        return self.api.post(self.url, {'ttl': 300, **record}, format='json')

    def test_create_without_disabled_flag(self):
        response = self.create(name='www', record_type='A', content='192.0.2.1')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['fqdn'], 'www.acme.test.')
        self.assertEqual(self.rrsets('acme.test.', 'A')[0]['name'], 'www.acme.test.')

    def test_create_at_apex_and_normalised_content(self):
        self.assertEqual(self.create(name='@', record_type='TXT', content='v=spf1 -all').status_code, 201)
        self.assertEqual(self.create(name='alias', record_type='CNAME', content='www.acme.test').status_code, 201)
        txt = self.rrsets('acme.test.', 'TXT')[0]
        self.assertEqual((txt['name'], txt['records'][0]['content']), ('acme.test.', '"v=spf1 -all"'))
        self.assertEqual(self.rrsets('acme.test.', 'CNAME')[0]['records'][0]['content'], 'www.acme.test.')

    def test_create_rejects_bad_input(self):
        for record in ({'name': 'www', 'record_type': 'A', 'content': 'not-an-ip'},
                       {'name': 'www', 'record_type': 'BOGUS', 'content': 'x'},
                       {'name': 'www', 'record_type': 'A', 'content': '192.0.2.1', 'ttl': 'soon'},
                       {'record_type': 'A', 'content': '192.0.2.1'}):
            with self.subTest(record=record):
                self.assertEqual(self.api.post(self.url, record, format='json').status_code, 400)
        self.assertFalse(self.rrsets('acme.test.', 'A'))

    def test_create_when_powerdns_fails_caches_nothing(self):
        self.api.get(self.url)
        self.powerdns.fail = True
        self.assertEqual(self.create(name='www', record_type='A', content='192.0.2.1').status_code, 502)
        self.powerdns.fail = False
        names = [r['name'] for r in self.api.get(self.url).json()]
        self.assertNotIn('www', names)

    def test_list_and_lookup(self):
        self.create(name='www', record_type='A', content='192.0.2.1')
        self.assertIn('www', [r['name'] for r in self.api.get(self.url).json()])
        self.assertEqual(self.api.get(self.url + 'WWW/').json()[0]['content'], '192.0.2.1')
        self.assertEqual(self.api.get(self.url + 'nope/').status_code, 404)

    def test_update(self):
        self.create(name='www', record_type='A', content='192.0.2.1')
        response = self.api.post(self.url + 'www/', {'record_type': 'A', 'content': '192.0.2.9'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.rrsets('acme.test.', 'A')[0]['records'][0]['content'], '192.0.2.9')
        self.assertEqual(response.json()['ttl'], 300)

    def test_update_needs_content_when_ambiguous(self):
        self.create(name='www', record_type='A', content='192.0.2.1')
        self.create(name='www', record_type='A', content='192.0.2.2')
        ambiguous = self.api.post(self.url + 'www/', {'record_type': 'A', 'content': '192.0.2.9'}, format='json')
        self.assertEqual(ambiguous.status_code, 400)
        picked = self.api.post(self.url + 'www/', {'old_record_type': 'A', 'old_content': '192.0.2.2',
                                                   'content': '192.0.2.9'}, format='json')
        self.assertEqual(picked.status_code, 200, picked.content)

    def test_delete(self):
        self.create(name='www', record_type='A', content='192.0.2.1')
        self.assertEqual(self.api.delete(self.url + 'www/', {}, format='json').status_code, 400)
        self.assertEqual(self.api.delete(self.url + 'www/', {'record_type': 'MX'}, format='json').status_code, 404)
        self.assertEqual(self.api.delete(self.url + 'www/', {'record_type': 'A'}, format='json').status_code, 204)
        self.assertFalse(self.rrsets('acme.test.', 'A'))

    def test_records_of_missing_zone(self):
        self.assertEqual(self.api.get('/api/v1/dns/zones/nope.test./records/').status_code, 404)

    def test_cached_record_listing(self):
        self.create(name='www', record_type='A', content='192.0.2.1')
        response = self.api.get('/api/v1/dns/')
        self.assertEqual(response.status_code, 200)
        self.assertIn('www', [r['name'] for r in response.json()['results']])


class AccountEndpointTests(EndpointTestCase):
    def test_create_and_validate(self):
        response = self.api.post('/api/v1/accounts/manage/', {'name': 'beta', 'mail': 'ops@example.com'}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.api.post('/api/v1/accounts/manage/', {'name': 'beta'}, format='json').status_code, 400)
        self.assertEqual(self.api.post('/api/v1/accounts/manage/', {'name': 'x', 'mail': 'nope'}, format='json')
                         .status_code, 400)
        self.assertEqual(self.api.post('/api/v1/accounts/manage/', {}, format='json').status_code, 400)

    def test_update_delete_and_missing(self):
        url = f'/api/v1/accounts/manage/{self.acme.pk}/'
        response = self.api.post(url, {'description': 'Main'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['name'], 'acme')
        self.assertEqual(response.json()['description'], 'Main')
        self.assertEqual(self.api.get('/api/v1/accounts/manage/not-a-uuid/').status_code, 404)
        self.assertEqual(self.api.delete(url).status_code, 204)
        self.assertFalse(Account.objects.filter(pk=self.acme.pk).exists())

    def test_account_zones(self):
        response = self.api.get(f'/api/v1/accounts/manage/{self.acme.pk}/zones/')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([z['name'] for z in response.json()], ['acme.test.'])
        self.assertEqual(self.api.post(f'/api/v1/accounts/manage/{self.acme.pk}/zones/').status_code, 405)


class TemplateEndpointTests(EndpointTestCase):
    def test_list_and_retrieve(self):
        template = ZoneTemplate.objects.create(name='basic', kind='Native', nameservers=['ns1.example.net.'])
        self.assertEqual([t['name'] for t in self.api.get('/api/v1/templates/').json()['results']], ['basic'])
        self.assertEqual(self.api.get(f'/api/v1/templates/{template.pk}/').json()['name'], 'basic')
        self.assertEqual(self.api.get('/api/v1/templates/zones/').status_code, 404)
