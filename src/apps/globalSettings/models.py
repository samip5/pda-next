from django.conf import settings
from django.db import models


class SettingValue(models.Model):
    """A runtime setting changed from its declared default; restoring the default deletes the row."""

    key = models.CharField(max_length=255, unique=True)
    value = models.JSONField()
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='+')

    class Meta:
        db_table = 'pda_settings'
        ordering = ['key']

    def __str__(self):
        return self.key
