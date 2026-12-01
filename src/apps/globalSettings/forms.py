"""Settings page forms, generated from the registry: one form per section."""
from __future__ import annotations

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.rbac import engine

from .registry import Setting
from .utils import SettingLocked, describe_change, get_state, set_setting


def field_name(setting: Setting) -> str:
    return setting.key.replace('.', '__')


def _field_for(setting: Setting) -> forms.Field:
    common = {'label': setting.label, 'help_text': setting.help, 'required': False}
    if setting.widget == 'checkbox':
        return forms.BooleanField(**common)
    if setting.widget == 'textarea':
        return forms.CharField(widget=forms.Textarea(attrs={'rows': 3}), **common)
    if setting.widget == 'password':
        common['help_text'] = ' '.join(filter(None, [setting.help, str(_('Leave empty to keep the current value.'))]))
        return forms.CharField(widget=forms.PasswordInput(render_value=False), **common)
    if setting.widget == 'select':
        return forms.ChoiceField(choices=setting.choices, **common)
    if setting.widget == 'flags':
        return forms.MultipleChoiceField(choices=setting.choices, widget=forms.CheckboxSelectMultiple, **common)
    if setting.widget == 'number':
        return forms.IntegerField(**common)
    return forms.CharField(**common)


class SettingsSectionForm(forms.Form):
    """Fields a user may not change, or that the environment pins, are shown disabled."""

    def __init__(self, section, settings: list[Setting], user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.section = section
        self.user = user
        self.states = {}
        for setting in settings:
            state = get_state(setting.key)
            name = field_name(setting)
            field = _field_for(setting)
            field.disabled = state.read_only or not engine.has_perm(user, setting.capability)
            if setting.widget == 'flags':
                field.initial = [k for k, enabled in state.value.items() if enabled]
            elif not setting.secret:
                field.initial = state.value
            field.setting = setting
            field.state = state
            self.fields[name] = field
            self.states[name] = state
            if setting.secret and not field.disabled:
                self.fields[f'{name}__clear'] = forms.BooleanField(
                    label=_('Clear the stored value'), required=False)

    @property
    def editable(self) -> bool:
        return any(not f.disabled for f in self.fields.values() if hasattr(f, 'setting'))

    def bound_settings(self):
        """``(bound field, state, clear field or None)`` for the template."""
        for name, state in self.states.items():
            clear = self[f'{name}__clear'] if f'{name}__clear' in self.fields else None
            yield self[name], state, clear

    def _new_value(self, name, setting):
        value = self.cleaned_data.get(name)
        if setting.widget == 'flags':
            selected = set(value or [])
            return {choice: choice in selected for choice, _label in setting.choices}
        if setting.widget == 'checkbox':
            return bool(value)
        return '' if value is None else value

    def save(self) -> list[str]:
        """Store what changed; returns activity log lines (secrets masked)."""
        changes = []
        for name, state in self.states.items():
            field = self.fields[name]
            if field.disabled:
                continue
            setting = state.setting
            if setting.secret:
                if self.cleaned_data.get(f'{name}__clear'):
                    value = ''
                elif self.cleaned_data.get(name):
                    value = self.cleaned_data[name]
                else:
                    continue
            else:
                value = self._new_value(name, setting)
            try:
                if setting.validate(value) == state.value and not setting.secret:
                    continue
                set_setting(setting.key, value, self.user)
            except SettingLocked:
                continue
            except Exception as exc:
                self.add_error(name, str(exc))
                continue
            changes.append(describe_change(state, setting.validate(value)))
        return changes
