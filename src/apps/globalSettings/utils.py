"""Reading and changing runtime settings.

Precedence: a value pinned by the environment or config file, then the stored value, then the
declared default. Stored values are cached per process for ``CACHE_SECONDS`` so every worker sees
a change within that time without a restart.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from .registry import Setting, registry

logger = logging.getLogger('pda')

CACHE_SECONDS = 2.0
SOURCE_ENV, SOURCE_DATABASE, SOURCE_DEFAULT = 'environment', 'database', 'default'

_cache_lock = threading.Lock()
_cache: dict[str, Any] = {'loaded': 0.0, 'values': None}


@dataclass(frozen=True)
class SettingState:
    setting: Setting
    value: Any
    source: str

    @property
    def read_only(self) -> bool:
        return self.source == SOURCE_ENV

    @property
    def is_set(self) -> bool:
        return self.source != SOURCE_DEFAULT or bool(self.value)

    @property
    def display_value(self) -> Any:
        """The value as it may be shown; a secret only says whether it is set."""
        return None if self.setting.secret else self.value


def _stored_values() -> dict[str, Any]:
    from .models import SettingValue

    with _cache_lock:
        now = time.monotonic()
        if _cache['values'] is None or now - _cache['loaded'] > CACHE_SECONDS:
            _cache['values'] = dict(SettingValue.objects.values_list('key', 'value'))
            _cache['loaded'] = now
        return _cache['values']


def invalidate_cache() -> None:
    with _cache_lock:
        _cache['values'] = None


def _env_pin(setting: Setting) -> tuple[bool, Any]:
    if not setting.env:
        return False, None
    import config

    value = getattr(config.app_settings, setting.env, None)
    return value is not None, value


def get_state(key: str) -> SettingState:
    setting = registry.get(key)
    pinned, value = _env_pin(setting)
    if pinned:
        try:
            return SettingState(setting, setting.validate(value), SOURCE_ENV)
        except Exception as exc:
            logger.error('Ignoring invalid PDA_%s for setting %s: %s', setting.env.upper(), key, exc)
    stored = _stored_values()
    if key in stored:
        try:
            return SettingState(setting, setting.validate(stored[key]), SOURCE_DATABASE)
        except Exception as exc:
            logger.error('Ignoring invalid stored value for setting %s: %s', key, exc)
    return SettingState(setting, setting.default, SOURCE_DEFAULT)


def get_setting(key: str) -> Any:
    """The typed value of a runtime setting."""
    return get_state(key).value


def all_states() -> list[SettingState]:
    return [get_state(key) for key in sorted(registry.settings)]


class SettingLocked(Exception):
    """The environment pins this setting, so it cannot be changed at runtime."""


def set_setting(key: str, value: Any, user=None) -> SettingState:
    """Validate and store a value; returns the previous state. Raises ``SettingLocked`` or a validation error."""
    from .models import SettingValue

    setting = registry.get(key)
    previous = get_state(key)
    if previous.read_only:
        raise SettingLocked(key)
    value = setting.validate(value)
    stored = setting.to_json(value)
    if stored == setting.to_json(setting.default):
        SettingValue.objects.filter(key=key).delete()
    else:
        SettingValue.objects.update_or_create(key=key, defaults={'value': stored, 'updated_by': user})
    invalidate_cache()
    return previous


def reset_setting(key: str) -> SettingState:
    """Restore the declared default; returns the previous state."""
    from .models import SettingValue

    previous = get_state(key)
    if previous.read_only:
        raise SettingLocked(key)
    SettingValue.objects.filter(key=key).delete()
    invalidate_cache()
    return previous


def describe_change(state: SettingState, new_value: Any) -> str:
    """One activity log line; secrets are masked."""
    if state.setting.secret:
        return f'{state.setting.key}: secret changed'
    if isinstance(state.value, dict) and isinstance(new_value, dict):
        def word(value):
            return 'on' if value is True else 'off' if value is False else repr(value)
        changed = [f'{k} {word(state.value.get(k))} -> {word(new_value.get(k))}'
                   for k in sorted(set(state.value) | set(new_value)) if state.value.get(k) != new_value.get(k)]
        return f'{state.setting.key}: ' + (', '.join(changed) or 'unchanged')
    return f'{state.setting.key}: {state.value!r} -> {new_value!r}'
