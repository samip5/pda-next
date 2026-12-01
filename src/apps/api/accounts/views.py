import uuid

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from drf_spectacular.utils import extend_schema, OpenApiParameter
from drf_spectacular.types import OpenApiTypes

from rest_framework.exceptions import NotFound

from apps.rbac.drf import api_key_of, enforce, filter_allowed

from .models.account import Account
from .serializers import AccountSerializer
from ..activity.helpers import addActivityLog
from ..activity.models.activity import ActionType
from ..dns.helpers import get_zones
from ..dns.serializers import ZoneSerializer


def _api_key_name(request) -> str:
    api_key = api_key_of(request)
    return api_key.name if api_key else ''


def _visible_accounts(request, queryset):
    return queryset.filter(pk__in=[a.pk for a in filter_allowed(request, 'account.view', queryset)])


def _account_or_404(account_id):
    try:
        account = Account.objects.filter(id=uuid.UUID(str(account_id))).first()
    except ValueError:
        account = None
    if account is None:
        raise NotFound('Account not found')
    return account


class AccountViewSet(viewsets.ReadOnlyModelViewSet):

    queryset = Account.objects.all()
    serializer_class = AccountSerializer

    def get_queryset(self):
        queryset = _visible_accounts(self.request, Account.objects.all())

        # Filter by record name
        name = getattr(self.request, 'query_params', {}).get('name', None)  # type: ignore[attr-defined]
        if name:
            queryset = queryset.filter(name__icontains=name)

        return queryset.order_by('name')

    @extend_schema(
        summary="List all accounts",
        description="Returns a paginated list of all accounts the authenticated user has access to. Results are paginated with 100 items per page.",
        parameters=[
            OpenApiParameter(
                name='page',
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                description='Page number (default: 1)',
                required=False,
            ),
            OpenApiParameter(
                name='name',
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                description='Filter accounts by name (case-insensitive partial match)',
                required=False,
            ),
        ],
        responses={
            200: AccountSerializer,
        },
    )
    def list(self, request):
        return super().list(request)

    @extend_schema(
        summary="Retrieve a specific account",
        description="Returns details of a single account by ID.",
        responses={
            200: AccountSerializer,
            404: OpenApiTypes.OBJECT,
        },
    )
    def retrieve(self, request, pk=None):
        return super().retrieve(request, pk)

    @extend_schema(
        methods=['GET'],
        operation_id="accounts_manage_list",
        summary="List all accounts (manage endpoint)",
        description="List all accounts (same as list endpoint).",
        responses={
            200: AccountSerializer,
        },
    )
    @extend_schema(
        methods=['POST'],
        operation_id="accounts_manage_create",
        summary="Create a new account",
        description="Create a new account with the specified name.",
        request=AccountSerializer,
        responses={
            201: AccountSerializer,
            400: OpenApiTypes.OBJECT,
        },
    )
    @action(detail=False, methods=['get', 'post'], url_path='manage')
    def accounts(self, request):
        if request.method == 'GET':
            serializer = AccountSerializer(_visible_accounts(request, Account.objects.all()), many=True)
            return Response(serializer.data)
        elif request.method == 'POST':
            enforce(request, 'account.create')
            serializer = AccountSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            account = serializer.save()
            account_name = account.name
            addActivityLog(ActionType.ACCOUNT_CREATE,
                           f"{account_name} created",
                           'Via API', request.user, _api_key_name(request), True)

            return Response(AccountSerializer(account).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        methods=['GET'],
        operation_id="accounts_manage_account_retrieve",
        summary="Retrieve a specific account by ID",
        description="Retrieve account details by account ID.",
        parameters=[
            OpenApiParameter(
                name='user_id',
                type=OpenApiTypes.INT,
                location=OpenApiParameter.PATH,
                description='Account ID',
                required=True,
            ),
        ],
        responses={
            200: AccountSerializer,
            404: OpenApiTypes.OBJECT,
        },
    )
    @extend_schema(
        methods=['POST'],
        operation_id="accounts_manage_account_update",
        summary="Update an existing account",
        description="Update account details. All fields are optional.",
        parameters=[
            OpenApiParameter(
                name='user_id',
                type=OpenApiTypes.INT,
                location=OpenApiParameter.PATH,
                description='Account ID',
                required=True,
            ),
        ],
        request=AccountSerializer,
        responses={
            200: AccountSerializer,
        },
    )
    @extend_schema(
        methods=['DELETE'],
        operation_id="accounts_manage_account_destroy",
        summary="Delete an account",
        description="Delete an account by ID.",
        parameters=[
            OpenApiParameter(
                name='user_id',
                type=OpenApiTypes.INT,
                location=OpenApiParameter.PATH,
                description='Account ID',
                required=True,
            ),
        ],
        responses={
            204: None,
            404: OpenApiTypes.OBJECT,
        },
    )
    @action(detail=False, methods=['get', 'post', 'delete'], url_path='manage/(?P<user_id>[^/]+)')
    def account(self, request, user_id=None):
        """
        Manage a specific account by ID.

        GET /api/v1/accounts/manage/{user_id}/
            Retrieve a specific account.

            Path Parameters:
                - user_id (int): Account ID

            Response:
                200 OK: Account object
                {
                    "id": 1,
                    "name": "example-account",
                    "description": "Example account description",
                    "contact": "admin@example.com",
                    "mail": "admin@example.com"
                }

                404 Not Found: Account does not exist or user lacks access

            Permissions:
                - Requires account.view on the account

        POST /api/v1/accounts/manage/{user_id}/
            Update an existing account.

            Path Parameters:
                - user_id (int): Account ID

            Request Body:
                {
                    "name": "updated-name",           # Optional
                    "description": "Updated description",  # Optional
                    "contact": "new-contact@example.com",  # Optional
                    "mail": "new-mail@example.com"    # Optional
                }

            Response:
                200 OK: Updated account object
                {
                    "id": 1,
                    "name": "updated-name",
                    "description": "Updated description",
                    "contact": "new-contact@example.com",
                    "mail": "new-mail@example.com"
                }

            Permissions:
                - Requires account.edit (POST) or account.delete (DELETE) on the account

        DELETE /api/v1/accounts/manage/{user_id}/
            Delete an account.

            Path Parameters:
                - user_id (int): Account ID

            Response:
                200 OK: "Account deleted"

                404 Not Found: Account does not exist or user lacks access

            Permissions:
                - Requires account.delete on the account
        """
        target = _account_or_404(user_id)
        enforce(request, {'GET': 'account.view', 'POST': 'account.edit', 'DELETE': 'account.delete'}[request.method], target)
        if request.method == 'GET':
            account = target
            serializer = AccountSerializer(account, many=False)
            return Response(serializer.data)

        elif request.method == 'POST':
            serializer = AccountSerializer(target, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            account = serializer.save()
            addActivityLog(ActionType.ACCOUNT_UPDATE,
                           f"{request.data.get('name')} updated",
                           'Via API', request.user, _api_key_name(request), True)
            serializer = AccountSerializer(account)
            return Response(serializer.data)

        elif request.method == 'DELETE':
            account = target
            addActivityLog(ActionType.ACCOUNT_DELETE,
                           f"{account} deleted",
                           'Via API', request.user, _api_key_name(request), True)
            account.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)


    @extend_schema(
        methods=['GET'],
        operation_id="accounts_manage_account_zones_list",
        summary="List zones for an account",
        description="List all zones associated with a specific account.",
        parameters=[
            OpenApiParameter(
                name='user_id',
                type=OpenApiTypes.INT,
                location=OpenApiParameter.PATH,
                description='Account ID',
                required=True,
            ),
        ],
        responses={
            200: ZoneSerializer,
        },
    )
    @action(detail=False, methods=['get'], url_path='manage/(?P<user_id>[^/]+)/zones')
    def account_zones(self, request, user_id=None):
        """
        List the zones of a specific account. Create zones through /api/v1/dns/zones/.

        GET /api/v1/accounts/manage/{user_id}/zones/
            List all zones associated with an account.

            Path Parameters:
                - user_id (int): Account ID

            Response:
                200 OK: List of zone objects
                [
                    {
                        "id": 1,
                        "name": "example.com.",
                        "account": "<account uuid>",
                        "dnssec": false,
                        "nameservers": ["ns1.example.com.", "ns2.example.com."],
                        "server_id": "localhost",
                        "powerdns_id": "abc123",
                        "created_at": "2024-01-01T00:00:00Z"
                    }
                ]

            Permissions:
                - Requires zone.view on the account
        """
        account = _account_or_404(user_id)
        enforce(request, 'zone.view', account)
        zones = filter_allowed(request, 'zone.view', get_zones().filter(account=account))
        return Response(ZoneSerializer(zones, many=True).data)
