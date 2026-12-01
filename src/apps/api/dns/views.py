import logging

from contextlib import contextmanager

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, NotFound, ValidationError
from rest_framework.response import Response
from drf_spectacular.utils import extend_schema, OpenApiParameter
from drf_spectacular.types import OpenApiTypes

from apps.rbac.drf import api_key_of, enforce, filter_allowed

from .client import PowerDNSError
from .helpers import (
    create_record, create_zone_from_template, delete_record, delete_zone, get_records, get_zone, get_zones,
    recordUpdateHelper, relative_name, update_zone, validate_record,
)
from .models.record import Record
from .models.zone import Zone
from .serializers import (
    RecordDeleteSerializer, RecordInputSerializer, RecordSerializer, RecordUpdateSerializer, ZoneCreateSerializer,
    ZoneSerializer, ZoneUpdateSerializer,
)
from .services import PowerDNSService
from ..accounts.models import Account
from ..activity.helpers import addActivityLog
from ..activity.models.activity import ActionType

logger = logging.getLogger('pda')

def _api_key_name(request) -> str:
    api_key = api_key_of(request)
    return api_key.name if api_key else ''


class PowerDNSUnavailable(APIException):
    status_code = status.HTTP_502_BAD_GATEWAY
    default_detail = 'PowerDNS did not accept the change.'
    default_code = 'powerdns_error'


@contextmanager
def _powerdns_errors():
    """Turn model validation into a 400 and a PowerDNS failure into a 502."""
    try:
        yield
    except DjangoValidationError as exc:
        raise ValidationError(exc.message_dict if hasattr(exc, 'error_dict') else exc.messages)
    except PowerDNSError as exc:
        raise PowerDNSUnavailable(str(exc))
    except Exception as exc:
        # recordUpdateHelper reports PowerDNS failures as a bare Exception.
        if str(exc) == 'Unable to update record(s)':
            raise PowerDNSUnavailable(str(exc))
        raise


def _validated(serializer_class, data):
    serializer = serializer_class(data=data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _pick_record(records, record_type, content=None):
    candidates = [r for r in records if (not record_type or r.record_type == record_type)
                  and (content is None or r.content == content)]
    if not candidates:
        raise NotFound('Record not found')
    if len(candidates) > 1:
        raise ValidationError({'old_content': 'Several records match; say which one by its content.'})
    return candidates[0]


class RecordViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Record.objects.all()
    serializer_class = RecordSerializer

    def get_queryset(self):
        queryset = Record.objects.select_related('zone').all()
        cached_zones = Zone.objects.filter(pk__in=queryset.values('zone_id')).select_related('account')
        queryset = queryset.filter(zone__in=filter_allowed(self.request, 'record.view', cached_zones))

        # Filter by zone (by zone ID or zone name)
        zone_id = getattr(self.request, 'query_params', {}).get('zone_id', None)  # type: ignore[attr-defined]
        zone_name = getattr(self.request, 'query_params', {}).get('zone_name', None)  # type: ignore[attr-defined]

        if zone_id:
            queryset = queryset.filter(zone_id=zone_id)
        elif zone_name:
            queryset = queryset.filter(zone__name=zone_name)

        # Filter by record name
        name = getattr(self.request, 'query_params', {}).get('name', None)  # type: ignore[attr-defined]
        if name:
            queryset = queryset.filter(name__icontains=name)

        # Filter by record type
        record_type = getattr(self.request, 'query_params', {}).get('type', None)  # type: ignore[attr-defined]
        if record_type:
            queryset = queryset.filter(record_type=record_type)

        # Filter by content
        content = getattr(self.request, 'query_params', {}).get('content', None)  # type: ignore[attr-defined]
        if content:
            queryset = queryset.filter(content__icontains=content)

        # Filter by disabled status
        disabled = getattr(self.request, 'query_params', {}).get('disabled', None)  # type: ignore[attr-defined]
        if disabled is not None:
            disabled_bool = str(disabled).lower() in ('true', '1', 'yes')
            queryset = queryset.filter(disabled=disabled_bool)

        return queryset.order_by('zone__name', 'name', 'record_type')

    @extend_schema(
        summary="List DNS records",
        description="List DNS records with optional filtering. Records can be filtered by zone, name, type, content, and disabled status. Results are paginated with 100 items per page.",
        parameters=[
            OpenApiParameter(
                name='page',
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                description='Page number (default: 1)',
                required=False,
            ),
            OpenApiParameter(
                name='zone_id',
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                description='Filter records by zone ID',
                required=False,
            ),
            OpenApiParameter(
                name='zone_name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                description='Filter records by zone name',
                required=False,
            ),
            OpenApiParameter(
                name='name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                description='Filter records by name (case-insensitive partial match)',
                required=False,
            ),
            OpenApiParameter(
                name='type',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                description='Filter records by record type (A, AAAA, MX, etc.)',
                required=False,
            ),
            OpenApiParameter(
                name='content',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                description='Filter records by content (case-insensitive partial match)',
                required=False,
            ),
            OpenApiParameter(
                name='disabled',
                type=OpenApiTypes.BOOL,
                location=OpenApiParameter.QUERY,
                description='Filter by disabled status (true/false/1/0/yes)',
                required=False,
            ),
        ],
        responses={
            200: RecordSerializer,
        }
    )
    def list(self, request):
        return super().list(request)

    @extend_schema(
        summary="Retrieve a specific DNS record",
        description="Retrieve a single DNS record by ID.",
        responses={
            200: RecordSerializer,
            404: OpenApiTypes.OBJECT,
        }
    )
    def retrieve(self, request, pk=None):
        return super().retrieve(request, pk)

    @extend_schema(
        methods=['GET'],
        operation_id="dns_zones_list",
        summary="List all zones",
        description="Get all zones. This endpoint fetches zones from PowerDNS API on-demand and returns them.",
        responses={
            200: ZoneSerializer,
            404: OpenApiTypes.OBJECT,
        }
    )
    @extend_schema(
        methods=['POST'],
        operation_id="dns_zones_create",
        summary="Create a new zone",
        description="Create a new DNS zone in PowerDNS.",
        request=ZoneCreateSerializer,
        responses={
            201: ZoneSerializer,
            400: OpenApiTypes.OBJECT,
            502: OpenApiTypes.OBJECT,
        }
    )
    @action(detail=False, methods=['get', 'post'], url_path='zones')
    def zones(self, request):
        if request.method == 'GET':
            zones = filter_allowed(request, 'zone.view', get_zones())
            return Response(ZoneSerializer(zones, many=True).data)

        data = _validated(ZoneCreateSerializer, request.data)
        account = None
        if data.get('account'):
            account = Account.objects.filter(id=data['account']).first()
            if account is None:
                raise ValidationError({'account': 'No such account.'})
        enforce(request, 'zone.create', account)
        zone_name = data['name'] if data['name'].endswith('.') else f"{data['name']}."
        with _powerdns_errors():
            if Zone.objects.filter(name=zone_name).exists() or PowerDNSService().get_zone(zone_name):
                raise ValidationError({'name': 'A zone with this name already exists.'})
            new_zone = Zone(name=zone_name, kind=data['type'], account=account, nameservers=data['nameservers'])
            created = create_zone_from_template(new_zone)
        addActivityLog(ActionType.ZONE_CREATE, f"{zone_name} created", 'Via API', request.user, _api_key_name(request), True)
        return Response(ZoneSerializer(created).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        methods=['GET'],
        operation_id="dns_zone_retrieve",
        summary="Retrieve a specific zone",
        description="Get zone details by zone name. Fetches from PowerDNS API on-demand.",
        parameters=[
            OpenApiParameter(
                name='zone_name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Zone name (with or without trailing dot)',
                required=True,
            ),
        ],
        responses={
            200: ZoneSerializer,
            404: OpenApiTypes.OBJECT,
        }
    )
    @extend_schema(
        methods=['POST'],
        operation_id="dns_zone_update",
        summary="Update a zone",
        description="Update zone settings (account, nameservers, DNSSEC).",
        parameters=[
            OpenApiParameter(
                name='zone_name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Zone name (with or without trailing dot)',
                required=True,
            ),
        ],
        request=ZoneUpdateSerializer,
        responses={
            200: ZoneSerializer,
            400: OpenApiTypes.OBJECT,
            404: OpenApiTypes.OBJECT,
            502: OpenApiTypes.OBJECT,
        }
    )
    @extend_schema(
        methods=['DELETE'],
        operation_id="dns_zone_destroy",
        summary="Delete a zone",
        description="Delete a zone from PowerDNS.",
        parameters=[
            OpenApiParameter(
                name='zone_name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Zone name (with or without trailing dot)',
                required=True,
            ),
        ],
        responses={
            204: None,
            404: OpenApiTypes.OBJECT,
            502: OpenApiTypes.OBJECT,
        }
    )
    @action(detail=False, methods=['get', 'post', 'delete'], url_path='zones/(?P<zone_name>[^/]+)')
    def zone(self, request, zone_name=None):
        zone = get_zone(zone_name)
        enforce(request, {'GET': 'zone.view', 'POST': 'zone.edit', 'DELETE': 'zone.delete'}[request.method], zone)
        if request.method == 'GET':
            return Response(ZoneSerializer(zone).data)

        if request.method == 'POST':
            data = _validated(ZoneUpdateSerializer, request.data)
            account = zone.account
            if 'account' in data:
                account = Account.objects.filter(id=data['account']).first() if data['account'] else None
                if data['account'] and account is None:
                    raise ValidationError({'account': 'No such account.'})
                if account is not None and account.pk != zone.account_id:
                    # Moving a zone puts it under another account's control.
                    enforce(request, 'zone.create', account)
            updated_zone = Zone(
                name=zone.name,
                kind=zone.kind,
                account=account,
                nameservers=data.get('nameservers', zone.nameservers),
                dnssec=data.get('dnssec', zone.dnssec),
            )
            if update_zone(updated_zone) is False:
                raise PowerDNSUnavailable()
            addActivityLog(ActionType.ZONE_UPDATE, f"{zone.name} updated", 'Via API', request.user, _api_key_name(request), True)
            return Response(ZoneSerializer(Zone.objects.get(name=zone.name)).data)

        if not delete_zone(zone.name):
            raise PowerDNSUnavailable()
        addActivityLog(ActionType.ZONE_DELETE, f"{zone.name} deleted", 'Via API', request.user, _api_key_name(request), True)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        methods=['GET'],
        operation_id="dns_zone_records_list",
        summary="List all records for a zone",
        description="Get all DNS records for a specific zone. Fetches from PowerDNS API on-demand.",
        parameters=[
            OpenApiParameter(
                name='zone_name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Zone name (with or without trailing dot)',
                required=True,
            ),
        ],
        responses={
            200: RecordSerializer,
            404: OpenApiTypes.OBJECT,
        }
    )
    @extend_schema(
        methods=['POST'],
        operation_id="dns_zone_records_create",
        summary="Create a new DNS record",
        description="Create a new DNS record in a zone.",
        parameters=[
            OpenApiParameter(
                name='zone_name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Zone name (with or without trailing dot)',
                required=True,
            ),
        ],
        request=RecordInputSerializer,
        responses={
            201: RecordSerializer,
            502: OpenApiTypes.OBJECT,
            400: OpenApiTypes.OBJECT,
            404: OpenApiTypes.OBJECT,
        }
    )
    @action(detail=False, methods=['get', 'post'], url_path='zones/(?P<zone_name>[^/]+)/records')
    def zone_records(self, request, zone_name=None):
        zone = get_zone(zone_name)
        if request.method == 'GET':
            enforce(request, 'record.view', zone)
            return Response(RecordSerializer(get_records(zone.name), many=True).data)

        enforce(request, 'record.create', zone)
        data = _validated(RecordInputSerializer, request.data)
        with _powerdns_errors():
            record = create_record(zone, data['name'], data['record_type'], data['content'], data['ttl'],
                                   data['disabled'])
        addActivityLog(ActionType.RECORD_CREATE, f"({record.record_type}) {record.name} - {zone.name} created",
                       'Via API', request.user, _api_key_name(request), True)
        return Response(RecordSerializer(record).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        methods=['GET'],
        operation_id="dns_zone_record_retrieve",
        summary="Get records by name",
        description="Get all DNS records with a specific name in a zone.",
        parameters=[
            OpenApiParameter(
                name='zone_name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Zone name (with or without trailing dot)',
                required=True,
            ),
            OpenApiParameter(
                name='record_id',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Record name (e.g., "www" or "@" for zone apex)',
                required=True,
            ),
        ],
        responses={
            200: RecordSerializer,
            404: {},
        }
    )
    @extend_schema(
        methods=['POST'],
        operation_id="dns_zone_record_update",
        summary="Update a DNS record",
        description="Update an existing DNS record; fields left out keep their value. old_record_type and old_content pick the record when several share the name.",
        parameters=[
            OpenApiParameter(
                name='zone_name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Zone name (with or without trailing dot)',
                required=True,
            ),
            OpenApiParameter(
                name='record_id',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Record name (e.g., "www" or "@" for zone apex)',
                required=True,
            ),
        ],
        request=RecordUpdateSerializer,
        responses={
            200: OpenApiTypes.OBJECT,
            404: OpenApiTypes.OBJECT,
            400: OpenApiTypes.OBJECT,
            502: OpenApiTypes.OBJECT,
        }
    )
    @extend_schema(
        methods=['DELETE'],
        operation_id="dns_zone_record_destroy",
        summary="Delete a DNS record",
        description="Delete a DNS record from a zone. Requires record_type, and content when several records share the name and type.",
        parameters=[
            OpenApiParameter(
                name='zone_name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Zone name (with or without trailing dot)',
                required=True,
            ),
            OpenApiParameter(
                name='record_id',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Record name (e.g., "www" or "@" for zone apex)',
                required=True,
            ),
        ],
        request=RecordDeleteSerializer,
        responses={
            204: None,
            400: OpenApiTypes.OBJECT,
            404: OpenApiTypes.OBJECT,
        }
    )
    @action(detail=False, methods=['get', 'post','delete'], url_path='zones/(?P<zone_name>[^/]+)/records/(?P<record_id>[^/]+)')
    def zone_record(self, request, zone_name=None, record_id=None):
        zone = get_zone(zone_name)
        enforce(request, {'GET': 'record.view', 'POST': 'record.edit', 'DELETE': 'record.delete'}[request.method], zone)
        wanted = relative_name(record_id, zone.name).lower()
        matching = [r for r in get_records(zone.name) if r.name.lower() == wanted]

        if request.method == 'GET':
            if not matching:
                raise NotFound('Record not found')
            return Response(RecordSerializer(matching, many=True).data)

        if request.method == 'POST':
            data = _validated(RecordUpdateSerializer, request.data)
            old_record = _pick_record(matching, data.get('old_record_type') or data.get('record_type'),
                                      data.get('old_content'))
            new_record = Record(
                zone=zone,
                name=relative_name(data.get('name', old_record.name), zone.name),
                record_type=data.get('record_type', old_record.record_type),
                content=data.get('content', old_record.content),
                ttl=data.get('ttl', old_record.ttl),
                disabled=data.get('disabled', old_record.disabled),
            )
            with _powerdns_errors():
                new_record.full_clean()
                validate_record(new_record)
                recordUpdateHelper(zone.name, old_record, new_record)
            addActivityLog(ActionType.RECORD_UPDATE, f"({new_record.record_type}) {new_record.name} - {zone.name} updated",
                           'Via API', request.user, _api_key_name(request), True)
            return Response(RecordSerializer(new_record).data)

        data = _validated(RecordDeleteSerializer, request.data or request.query_params)
        old_record = _pick_record(matching, data['record_type'], data.get('content'))
        if not delete_record(zone.name, old_record):
            raise PowerDNSUnavailable()
        addActivityLog(ActionType.RECORD_DELETE, f"({old_record.record_type}) {old_record.name} - {zone.name} deleted",
                       'Via API', request.user, _api_key_name(request), True)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        methods=['POST'],
        operation_id="dns_zone_dnssec_create",
        summary="Enable DNSSEC for a zone",
        description="Generate and enable DNSSEC keys for a zone.",
        parameters=[
            OpenApiParameter(
                name='zone_name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Zone name (with or without trailing dot)',
                required=True,
            ),
        ],
        responses={
            201: OpenApiTypes.OBJECT,
            404: OpenApiTypes.OBJECT,
            502: OpenApiTypes.OBJECT,
        }
    )
    @extend_schema(
        methods=['DELETE'],
        operation_id="dns_zone_dnssec_destroy",
        summary="Disable DNSSEC for a zone",
        description="Disable DNSSEC for a zone.",
        parameters=[
            OpenApiParameter(
                name='zone_name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description='Zone name (with or without trailing dot)',
                required=True,
            ),
        ],
        responses={
            204: None,
            404: OpenApiTypes.OBJECT,
            502: OpenApiTypes.OBJECT,
        }
    )
    @action(detail=False, methods=['post', 'delete'], url_path='zones/(?P<zone_name>[^/]+)/dnssec')
    def dnssec(self, request, zone_name=None):
        zone = get_zone(zone_name)
        enforce(request, 'zone.dnssec_edit', zone)
        service = PowerDNSService()
        with _powerdns_errors():
            if request.method == 'POST':
                return Response(service.create_dnssec_key(zone.name), status=status.HTTP_201_CREATED)
            service.disable_dnssec(zone.name)
        return Response(status=status.HTTP_204_NO_CONTENT)

