import logging
import uuid
import ipaddress
import re
from typing import Any, Dict, List

from django.db.models import QuerySet
from django.http import Http404

from apps.api.accounts.models import Account
from apps.api.dns.client import PowerDNSError
from apps.api.dns.models import Record, Zone, record
from apps.api.dns.services import PowerDNSService
from apps.api.templates.models import ZoneTemplate, RecordTemplate
from django.core.exceptions import ValidationError
logger = logging.getLogger('pda')

service = PowerDNSService()


class ZoneNotFound(Http404):
    """The zone exists neither in PowerDNS nor in the cache; views answer it with a 404."""


def normalize_content(record_type: str, content: str) -> str:
    """PowerDNS wants CNAME and NS targets fully qualified and TXT data quoted."""
    content = str(content)
    if record_type in ("CNAME", "NS") and not content.endswith('.'):
        content = f"{content}."
    if record_type == "TXT":
        if not content.startswith('"'):
            content = f'"{content}'
        if not content.endswith('"') or content == '"':
            content = f'{content}"'
    return content


def _zone_name(zone_name: str) -> str:
    return zone_name if zone_name.endswith('.') else f"{zone_name}."


def _apex_nameservers(zone_data: dict) -> list:
    """The NS records at the zone apex; only a full zone response carries rrsets."""
    apex = zone_data.get('name', '')
    return [
        record.get('content', '')
        for rrset in zone_data.get('rrsets', []) or []
        if rrset.get('type') == 'NS' and rrset.get('name') == apex
        for record in rrset.get('records', [])
    ]


def _account_for(zone_data: dict):
    account_id = zone_data.get('account', '')
    return Account.objects.filter(id=account_id).first() if _is_valid_uuid(account_id) else None


def _cache_zone(zone_data: dict) -> Zone:
    """Store PowerDNS's view of a zone in the cache and return the cached row."""
    name = zone_data.get('name', '')
    cached = Zone.objects.filter(name=name).first()
    nameservers = _apex_nameservers(zone_data) or (cached.nameservers if cached else [])
    fields = {
        'kind': zone_data.get('kind', Zone.ZONE_KIND_NATIVE),
        'nameservers': nameservers,
        'server_id': zone_data.get('server_id', 'localhost') or 'localhost',
        'powerdns_id': zone_data.get('id'),
        'account': _account_for(zone_data),
        'dnssec': bool(zone_data.get('dnssec', False)),
    }
    if cached is None:
        zone = Zone(name=name, **fields)
        zone.full_clean()
        zone.save()
        return zone
    Zone.objects.filter(pk=cached.pk).update(**fields)
    cached.refresh_from_db()
    return cached

def recordUpdateHelper(zone_name: str, oldRecord: Record, newRecord: Record):

    # try:
    #     newRecord.full_clean()
    #     oldRecord.full_clean()
    # except ValidationError as e:
    #     logger.error(e)
    #     raise Exception("Invalid record(s)")

    new_record_name = str(newRecord.name).replace("@", zone_name)
    old_record_name = str(oldRecord.name).replace("@", zone_name)

    oldRecord.content = normalize_content(oldRecord.record_type, oldRecord.content)
    newRecord.content = normalize_content(newRecord.record_type, newRecord.content)
    
    zone = get_zone(zone_name)
    if oldRecord.name == newRecord.name and oldRecord.record_type == newRecord.record_type:
        try:
            cache_record = Record.objects.filter(name=oldRecord.name, record_type=oldRecord.record_type, zone=zone).first()
            if cache_record:
                cache_record.delete()
            service.update_record(zone_name, old_record_name, newRecord.record_type, oldRecord.content, newRecord.content, ttl=newRecord.ttl)
            return f"Updated {old_record_name} {oldRecord.record_type}"
        except PowerDNSError as e:
            logger.error(e)
            raise Exception("Unable to update record(s)")
    elif oldRecord.name != newRecord.name or oldRecord.record_type != newRecord.record_type:
        try:
            cache_record = Record.objects.filter(name=oldRecord.name, record_type=oldRecord.record_type, zone=zone).first()
            if cache_record:
                cache_record.delete()
            service.delete_record(zone_name, old_record_name, oldRecord.record_type, oldRecord.content)
        except PowerDNSError as e:
            logger.error(e)
            raise Exception("Unable to update record(s)")
        try:
            cache_record = Record.objects.filter(name=oldRecord.name, record_type=oldRecord.record_type, zone=zone).first()
            if cache_record:
                cache_record.delete()
            service.create_record(zone_name, new_record_name, newRecord.record_type, newRecord.content, newRecord.ttl)
            return f"Updated {old_record_name} {oldRecord.record_type}"
        except PowerDNSError as e:
            logger.error(e)
            raise Exception("Unable to update record(s)")



def get_zones() -> QuerySet[Zone, Zone]:
    """Refresh the cache from PowerDNS and return it; when PowerDNS is unreachable, the cache as it is."""
    try:
        for zone_data in service.get_zones("localhost"):
            _cache_zone(zone_data)
    except PowerDNSError as e:
        logger.error(e)
    return Zone.objects.all()


def get_zone(zone_name: str) -> Zone:
    """The zone from PowerDNS, falling back to the cache when PowerDNS cannot be reached.

    Raises ZoneNotFound when the zone does not exist.
    """
    zone_name = _zone_name(zone_name)
    try:
        zone_data = service.get_zone(zone_name)
    except PowerDNSError as e:
        logger.error(e)
        cached = Zone.objects.filter(name=zone_name).first()
        if cached is None:
            raise ZoneNotFound(f"Zone {zone_name} not found")
        return cached
    if zone_data is None:
        Zone.objects.filter(name=zone_name).delete()
        raise ZoneNotFound(f"Zone {zone_name} not found")
    return _cache_zone(zone_data)


def update_zone(updated_zone: Zone):
    try:
        cache_zone = Zone.objects.filter(name=updated_zone.name).first()
        cache_zone.delete()

        updated_zone.full_clean()
        updated_zone.save()
        account_id = str(updated_zone.account.id) if updated_zone.account else ''
        return service.update_zone(zone_name=updated_zone.name, account=account_id,
                                   nameservers=updated_zone.nameservers,
                                   dnssec=updated_zone.dnssec)
    except Exception as e:
        logger.error(e)
        return False

def get_records(zone_name: str) -> QuerySet[Record, Record] | None:
    try:
        zone = get_zone(zone_name)
        records = service.get_records(zone_name, zone.server_id)
        record_instances = []
        for rrset in records:
            rrset_name = rrset.get('name', '')
            rrset_type = rrset.get('type', '')
            rrset_ttl = rrset.get('ttl', 3600)

            for record_data in rrset.get('records', []):
                content = record_data.get('content', '')
                disabled = record_data.get('disabled', False)

                # Normalize name (remove zone suffix if present)
                normalized_name = rrset_name
                if normalized_name.endswith('.'):
                    normalized_name = normalized_name.rstrip('.')
                zone_name_clean = zone_name.rstrip('.')
                if normalized_name == zone_name_clean:
                    normalized_name = '@'
                elif normalized_name.endswith(f".{zone_name_clean}"):
                    normalized_name = normalized_name[:-len(f".{zone_name_clean}")]

                record = Record(
                    zone=zone,
                    name=normalized_name,
                    record_type=rrset_type,
                    content=content,
                    ttl=rrset_ttl,
                    disabled=disabled,
                )
                cache_record = Record.objects.filter(name=normalized_name, zone=zone, content=content).first()
                if not cache_record:
                    record.full_clean()
                    record.save()
                elif cache_record:
                    Record.objects.filter(name=normalized_name, zone=zone, content=content).update(content=record.content,
                                                              ttl=record.ttl, disabled=record.disabled)
                if record.record_type == Record.RECORD_TYPE_SOA and not cache_record:
                    Record.objects.filter(name=normalized_name, zone=zone).delete()
                    record.full_clean()
                    record.save()

                record_instances.append(record)
        return Record.objects.filter(zone=zone).all()
    except PowerDNSError as e:
        logger.error(e)
        return Record.objects.filter(zone__name=_zone_name(zone_name)).all()

def get_record(zone_name: str, record_name: str, record_type: str, record_content: str = None) -> QuerySet[Record, Record] | None:
    try:
        zone = get_zone(zone_name)
        records = service.get_records(zone_name, zone.server_id)
        record_instances = []
        for rrset in records:
            rrset_name = rrset.get('name', '')
            rrset_type = rrset.get('type', '')
            rrset_ttl = rrset.get('ttl', 3600)

            for record_data in rrset.get('records', []):
                content = record_data.get('content', '')
                disabled = record_data.get('disabled', False)

                # Normalize name (remove zone suffix if present)
                normalized_name = rrset_name
                if normalized_name.endswith('.'):
                    normalized_name = normalized_name.rstrip('.')
                zone_name_clean = zone_name.rstrip('.')
                if normalized_name == zone_name_clean:
                    normalized_name = '@'
                elif normalized_name.endswith(f".{zone_name_clean}"):
                    normalized_name = normalized_name[:-len(f".{zone_name_clean}")]

                record = Record(
                    zone=zone,
                    name=normalized_name,
                    record_type=rrset_type,
                    content=content,
                    ttl=rrset_ttl,
                    disabled=disabled,
                )
                cache_record = Record.objects.filter(name=normalized_name, zone=zone, content=content).first()
                if not cache_record:
                    record.full_clean()
                    record.save()
                elif cache_record:
                    Record.objects.filter(name=normalized_name, zone=zone, content=content).update(content=record.content,
                                                              ttl=record.ttl, disabled=record.disabled)
                if record.record_type == Record.RECORD_TYPE_SOA and not cache_record:
                    Record.objects.filter(name=normalized_name, zone=zone).delete()
                    record.full_clean()
                    record.save()

                record_instances.append(record)
        if record_content:
            return Record.objects.filter(name=record_name, record_type=record_type, zone=zone, content=record_content).first()
        return Record.objects.filter(name=record_name, record_type=record_type, zone=zone).first()
    except PowerDNSError as e:
        zone = get_zone(zone_name)
        logger.error(e)
        if record_content:
            return Record.objects.filter(name=record_name, record_type=record_type, zone=zone, content=record_content).first()
        return Record.objects.filter(name=record_name, record_type=record_type, zone=zone).first()

def _is_valid_uuid(value):
    try:
        uuid_obj = uuid.UUID(str(value))
        return True
    except ValueError:
        return False

def delete_record(zone_name: str, record: Record) -> bool:
    """False when the record does not exist or PowerDNS refused the change."""
    try:
        zone = get_zone(zone_name)
        records = get_records(zone_name=zone.name)
        crecord = records.filter(name=record.name, content=record.content, record_type=record.record_type).first()
        if crecord is None:
            return False
        record_name = _record_fqdn(crecord.name, zone.name)
        service.delete_record(zone.name, record_name, crecord.record_type, crecord.content)
        crecord.delete()
        return True
    except PowerDNSError as e:
        logger.error(e)
        return False


def relative_name(name: str, zone_name: str) -> str:
    """A record name as get_records caches it: relative to the zone, "@" for the apex."""
    name = str(name).strip()
    bare_zone = zone_name.rstrip('.')
    bare = name.rstrip('.')
    if name in ('', '@') or bare == bare_zone:
        return '@'
    if bare.endswith(f".{bare_zone}"):
        return bare[:-len(bare_zone) - 1]
    return bare


def _record_fqdn(name: str, zone_name: str) -> str:
    if name in ('@', '', zone_name):
        return zone_name
    return name if name.endswith('.') else f"{name}.{zone_name}"


def delete_zone(zone_name: str):
    try:
        zone = get_zone(zone_name)
        service.delete_zone(zone.name)
        zone.delete()
        return True
    except PowerDNSError as e:
        logger.error(e)
        return False


def get_dnssec_keys(zone_name: str):
    try:
        return service.get_dnssec_keys(zone_name)
    except PowerDNSError as e:
        logger.error(e)
        return False

def create_dnssec_key(zone_name: str):
    try:
        return service.create_dnssec_key(zone_name)
    except PowerDNSError as e:
        logger.error(e)
        return False

def delete_dnssec_key(zone_name: str, key_id: str):
    try:
        return service.delete_dnssec_key(zone_name, key_id)
    except PowerDNSError as e:
        logger.error(e)
        return False

DIGEST_TYPE_MAP = {
    1: "SHA-1 (Deprecated)",
    2: "SHA-256 (Recommended)",
    3: "GOST R 34.11-94",
    4: "SHA-384",
}
def parse_dnssec_keys(dnssec_keys: str):
    processed_keys = []
    keys_list = dnssec_keys if isinstance(dnssec_keys, list) else [dnssec_keys]

    for key_data in keys_list:
        key_data.pop("privatekey", None)
        parsed_ds_records = []
        for ds_string in key_data.get("ds", []):
            parts = ds_string.split(" ")
            if len(parts) >= 4:
                digest_type_num = int(parts[2])
                parsed_ds_records.append({
                    "raw": ds_string,
                    "key_tag": parts[0],
                    "algorithm": parts[1],
                    "digest_type": parts[2],
                    "digest_type_name": DIGEST_TYPE_MAP.get(
                        digest_type_num, "Unknown"
                    ),
                    "digest": parts[3],
                })

        # Attach the structured array back to the key object
        key_data["parsed_ds"] = parsed_ds_records
        processed_keys.append(key_data)
    return processed_keys


def get_zone_metadata(
        zone_name: str,
        metadata_kind:str = None
):
    try:
        return service.get_zone_metadata(zone_name, metadata_kind)
    except PowerDNSError as e:
        logger.error(e)
        return False

def set_zone_metadata(
        zone_name: str,
        metadata: List[Any],
        metadata_kind: str = None
):
    try:
        return service.set_zone_metadata(zone_name, metadata, metadata_kind)
    except PowerDNSError as e:
        logger.error(e)
        return False

def delete_zone_metadata(zone_name: str, metadata_kind: str = None):
    try:
        return service.delete_zone_metadata(zone_name, metadata_kind)
    except PowerDNSError as e:
        logger.error(e)
        return False

def create_zone_from_template(zone: Zone, template=None):
    """Create the zone in PowerDNS, with the template's kind, nameservers and records when one is given.

    ``template`` is a ZoneTemplate or its id. Raises PowerDNSError or ValidationError on failure.
    """
    if template is not None and not isinstance(template, ZoneTemplate):
        template = ZoneTemplate.objects.filter(id=template).first() if str(template).isdigit() else None
    zone.name = _zone_name(zone.name)
    account_id = str(zone.account.id) if zone.account else ''
    kind = template.kind if template is not None else zone.kind
    nameservers = list(template.nameservers or []) if template is not None else list(zone.nameservers or [])
    service.create_zone(zone_name=zone.name, kind=kind, account=account_id,
                        nameservers=[normalize_content('NS', ns) for ns in nameservers])
    zone = get_zone(zone.name)
    if template is not None:
        for record in RecordTemplate.objects.filter(zone_template=template):
            record_name = str(record.name).replace("@", zone.name)
            record_content = record.content.replace("@", zone.name)
            create_record(zone, record_name, record.record_type, record_content, record.ttl)
    return zone


def create_record(zone: Zone, name: str, record_type: str, content: str, ttl: int = 3600, disabled: bool = False):
    """Create the record in PowerDNS, then cache it. Raises ValidationError or PowerDNSError."""
    _record = Record(
        zone=zone,
        name=relative_name(name, zone.name),
        record_type=record_type,
        content=normalize_content(record_type, content),
        ttl=ttl,
        disabled=disabled,
    )
    _record.full_clean()
    validate_record(_record)
    service.create_record(zone.name, _record_fqdn(_record.name, zone.name), record_type, _record.content,
                          _record.ttl)
    _record.save()
    return _record


def validate_ip_v4(value):
    try:
        ip = ipaddress.ip_address(value)
        if ip.version != 4:
            raise ValueError
    except ValueError as e:
        logger.error(e)
        raise ValidationError("Invalid Ipv4 address.")

def validate_ip_v6(value):
    try:
        ip = ipaddress.ip_address(value)
        if ip.version != 6:
            raise ValueError
    except ValueError as e:
        logger.error(e)
        raise ValidationError("Invalid Ipv6 address.")

def validate_domain(value):
    domain_pattern = re.compile(
        r'^(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.[A-Za-z0-9-]{1,63})*$'
    )
    try:
        # A trailing dot only marks the name as fully qualified.
        if not domain_pattern.match(value[:-1] if value.endswith('.') else value):
            raise ValueError
    except ValueError as e:
        logger.error(e)
        raise ValidationError("Invalid Domain name.")

VALIDATORS = {
    'A': validate_ip_v4,
    'AAAA': validate_ip_v6,
    'CNAME': validate_domain,
    'NS': validate_domain,
}

def validate_record(_record: Record):
    validator = VALIDATORS.get(_record.record_type.upper())
    if validator:
        validator(_record.content)
    else:
        pass

TSIG_ALGORITHMS = ["hmac-md5", "hmac-sha1", "hmac-sha224", "hmac-sha256", "hmac-sha384", "hmac-sha512"]
def get_tsig_keys():
    try:
        return service.get_tsig_keys()
    except PowerDNSError as e:
        logger.error(e)
        return False

def get_tsig_key(key_id: str):
    try:
        return service.get_tsig_key(key_id)
    except PowerDNSError as e:
        logger.error(e)
        return False

def create_tsig_key(name: str, key: str = None, algorithm: str = 'hmac-sha-256'):
    if algorithm not in TSIG_ALGORITHMS:
        raise ValueError(f"Algorithm must be one of {TSIG_ALGORITHMS}")
    try:
        return service.create_tsig_key(name, key, algorithm)
    except PowerDNSError as e:
        logger.error(e)
        return False

def edit_tsig_key(key_id: str, name: str, key: str = None, algorithm: str = 'hmac-sha-256'):
    if algorithm not in TSIG_ALGORITHMS:
        raise ValueError(f"Algorithm must be one of {TSIG_ALGORITHMS}")
    try:
        return service.edit_tsig_key(key_id, name, key, algorithm)
    except PowerDNSError as e:
        logger.error(e)
        return False

def delete_tsig_key(key_id: str):
    try:
        return service.delete_tsig_key(key_id)
    except PowerDNSError as e:
        logger.error(e)
        return False
