"""Catalogue of runtime settings: each app declares its own in ``runtime_settings.py``.

A runtime setting is something an administrator may change while the application runs. What is
needed to start the application (database, secret key, paths) is installation config and lives
in ``config.AppSettings`` only. See kryptonian/pda-next#3.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from pydantic import TypeAdapter

KEY_RE = re.compile(r'^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$')

WIDGETS = ('text', 'textarea', 'checkbox', 'password', 'flags', 'select', 'number')


@dataclass(frozen=True)
class Section:
    key: str
    label: str
    order: int = 100


@dataclass(frozen=True)
class Setting:
    """One runtime setting.

    ``value_type`` is any type pydantic validates (``bool``, ``str``, ``dict[str, bool]``).
    ``env`` names the ``config.AppSettings`` field that pins it from the environment or config
    file; a pinned setting is read-only in the UI and API. ``secret`` makes it write-only.
    ``restart_required`` marks a setting Django only reads at start-up.
    """

    key: str
    value_type: Any
    default: Any
    label: str
    section: str
    help: str = ''
    capability: str = 'settings.edit'
    secret: bool = False
    restart_required: bool = False
    env: Optional[str] = None
    widget: str = 'text'
    choices: tuple[tuple[str, str], ...] = ()
    order: int = 100
    adapter: TypeAdapter = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        if not KEY_RE.match(self.key):
            raise ValueError(f'Setting keys are dotted lowercase names: {self.key!r}')
        if self.widget not in WIDGETS:
            raise ValueError(f'Unknown widget {self.widget!r} for {self.key}')
        object.__setattr__(self, 'adapter', TypeAdapter(self.value_type))
        self.adapter.validate_python(self.default)

    def validate(self, value: Any) -> Any:
        """The value converted to the setting's type; raises ``pydantic.ValidationError``."""
        value = self.adapter.validate_python(value)
        if self.widget == 'select' and value not in {c for c, _ in self.choices}:
            raise ValueError(f'{value!r} is not one of the choices of {self.key}')
        if self.widget == 'flags':
            allowed = {c for c, _ in self.choices}
            unknown = set(value) - allowed
            if unknown:
                raise ValueError(f'Unknown entries for {self.key}: {", ".join(sorted(unknown))}')
            # Entries left out are off, so every choice always has an answer.
            value = {choice: bool(value.get(choice, False)) for choice, _label in self.choices}
        return value

    def to_json(self, value: Any) -> Any:
        return self.adapter.dump_python(value, mode='json')


class Registry:
    def __init__(self):
        self.settings: dict[str, Setting] = {}
        self.sections: dict[str, Section] = {}

    def section(self, key: str, label: str, order: int = 100) -> Section:
        section = self.sections.setdefault(key, Section(key, label, order))
        return section

    def register(self, setting: Setting) -> Setting:
        if setting.key in self.settings:
            raise ValueError(f'Setting {setting.key!r} is already registered')
        if setting.section not in self.sections:
            raise ValueError(f'Register section {setting.section!r} before {setting.key}')
        self.settings[setting.key] = setting
        return setting

    def get(self, key: str) -> Setting:
        try:
            return self.settings[key]
        except KeyError:
            raise KeyError(f'Unknown runtime setting {key!r}') from None

    def grouped(self) -> list[tuple[Section, list[Setting]]]:
        groups = []
        for section in sorted(self.sections.values(), key=lambda s: (s.order, s.label)):
            members = sorted((s for s in self.settings.values() if s.section == section.key),
                             key=lambda s: (s.order, s.key))
            if members:
                groups.append((section, members))
        return groups


registry = Registry()
register = registry.register
section = registry.section
