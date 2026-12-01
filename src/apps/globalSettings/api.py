"""REST endpoints for runtime settings: /api/v1/settings/."""
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status, viewsets
from rest_framework.exceptions import APIException, NotFound, ValidationError
from rest_framework.response import Response

from apps.api.activity.helpers import addActivityLog
from apps.api.activity.models.activity import ActionType
from apps.rbac.drf import api_key_of, enforce

from .registry import registry
from .utils import SettingLocked, SettingState, describe_change, get_state, reset_setting, set_setting


class SettingSerializer(serializers.Serializer):
    key = serializers.CharField(source='setting.key')
    label = serializers.CharField(source='setting.label')
    help = serializers.CharField(source='setting.help')
    section = serializers.CharField(source='setting.section')
    value = serializers.JSONField(source='display_value', allow_null=True,
                                  help_text='Null for secrets; see is_set.')
    default = serializers.SerializerMethodField()
    source = serializers.ChoiceField(choices=['environment', 'database', 'default'])
    is_set = serializers.BooleanField()
    read_only = serializers.BooleanField()
    secret = serializers.BooleanField(source='setting.secret')
    restart_required = serializers.BooleanField(source='setting.restart_required')
    capability = serializers.CharField(source='setting.capability')
    choices = serializers.SerializerMethodField()

    def get_default(self, state) -> dict | list | str | bool | int | None:
        return None if state.setting.secret else state.setting.to_json(state.setting.default)

    def get_choices(self, state) -> list[str]:
        return [choice for choice, _label in state.setting.choices]


class SettingUpdateSerializer(serializers.Serializer):
    value = serializers.JSONField()


class SettingLockedError(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = 'The environment sets this value; change it there.'
    default_code = 'setting_locked'


def _state(key) -> SettingState:
    try:
        return get_state(key)
    except KeyError:
        raise NotFound(f'Unknown setting {key}')


def _log(request, state, text):
    api_key = api_key_of(request)
    addActivityLog(ActionType.APP_SETTING_CHANGE, f'Setting {state.setting.key}', text, request.user,
                   api_key.name if api_key else '', True)


class SettingViewSet(viewsets.ViewSet):
    lookup_field = 'key'
    lookup_value_regex = r'[a-z0-9_.]+'
    serializer_class = SettingSerializer

    @extend_schema(operation_id='settings_list', summary='List runtime settings', responses={200: SettingSerializer(many=True)})
    def list(self, request):
        enforce(request, 'settings.view')
        states = [get_state(key) for key in sorted(registry.settings)]
        return Response(SettingSerializer(states, many=True).data)

    @extend_schema(operation_id='settings_retrieve', summary='Read one runtime setting',
                   responses={200: SettingSerializer, 404: OpenApiTypes.OBJECT})
    def retrieve(self, request, key=None):
        enforce(request, 'settings.view')
        return Response(SettingSerializer(_state(key)).data)

    @extend_schema(operation_id='settings_update', summary='Change a runtime setting', request=SettingUpdateSerializer,
                   responses={200: SettingSerializer, 400: OpenApiTypes.OBJECT, 409: OpenApiTypes.OBJECT})
    def update(self, request, key=None):
        state = _state(key)
        enforce(request, state.setting.capability)
        payload = SettingUpdateSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            new_value = state.setting.validate(payload.validated_data['value'])
            set_setting(key, new_value, request.user)
        except SettingLocked:
            raise SettingLockedError()
        except (ValueError, TypeError) as exc:
            raise ValidationError({'value': str(exc)})
        _log(request, state, describe_change(state, new_value))
        return Response(SettingSerializer(get_state(key)).data)

    @extend_schema(operation_id='settings_partial_update', summary='Change a runtime setting',
                   request=SettingUpdateSerializer,
                   responses={200: SettingSerializer, 400: OpenApiTypes.OBJECT, 409: OpenApiTypes.OBJECT})
    def partial_update(self, request, key=None):
        return self.update(request, key)

    @extend_schema(operation_id='settings_reset', summary='Restore the default of a runtime setting',
                   responses={204: None, 409: OpenApiTypes.OBJECT})
    def destroy(self, request, key=None):
        state = _state(key)
        enforce(request, state.setting.capability)
        try:
            reset_setting(key)
        except SettingLocked:
            raise SettingLockedError()
        _log(request, state, f'{state.setting.key}: restored the default')
        return Response(status=status.HTTP_204_NO_CONTENT)
