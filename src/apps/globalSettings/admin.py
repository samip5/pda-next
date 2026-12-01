from django.contrib import admin

from .models import SettingValue


@admin.register(SettingValue)
class SettingValueAdmin(admin.ModelAdmin):
    list_display = ('key', 'updated_at', 'updated_by')
    search_fields = ('key',)
    readonly_fields = ('updated_at', 'updated_by')
