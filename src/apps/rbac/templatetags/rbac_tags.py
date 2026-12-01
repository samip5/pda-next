from django import template

from apps.rbac import engine

register = template.Library()


@register.simple_tag(takes_context=True)
def has_perm(context, key, obj=None):
    """``{% has_perm "record.edit" zone as can_edit %}``"""
    request = context.get('request')
    user = getattr(request, 'user', None) or context.get('user')
    return engine.has_perm(user, key, obj, getattr(request, 'rbac_api_key', None))
