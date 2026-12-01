from apps.rbac.registry import ScopeType, register, register_scope

from .models import ZoneTemplate

SCOPES = ('template',)


def _template(scope_id):
    return ZoneTemplate.objects.filter(pk=scope_id).first() if str(scope_id).isdigit() else None


register_scope(ScopeType(
    key='template',
    label='Template',
    model=ZoneTemplate,
    resolve=_template,
    choices=lambda: [(str(t.pk), t.name) for t in ZoneTemplate.objects.order_by('name')],
    describe=lambda scope_id: getattr(_template(scope_id), 'name', scope_id),
))

register('template.view', 'View zone templates', scopes=SCOPES)
register('template.create', 'Create zone templates')
register('template.edit', 'Edit zone templates and their records', scopes=SCOPES)
register('template.delete', 'Delete zone templates', scopes=SCOPES)
