"""
Serializers for PowerDNS API
"""
from rest_framework import serializers
from .models.record import Record
from .models.zone import Zone


class RecordSerializer(serializers.ModelSerializer):
    """Serializer for DNS Record model"""
    
    zone_name = serializers.CharField(source='zone.name', read_only=True)
    fqdn = serializers.SerializerMethodField()
    
    class Meta:
        model = Record
        fields = [
            'zone',
            'zone_name',
            'name',
            'fqdn',
            'record_type',
            'content',
            'ttl',
            'disabled',
        ]
    
    def get_fqdn(self, obj) -> str:
        """Get fully qualified domain name"""
        return obj.get_fqdn()


class ZoneSerializer(serializers.ModelSerializer):
    """Serializer for DNS Zone model"""
    
    class Meta:
        model = Zone
        fields = [
            'id',
            'name',
            'account',
            'dnssec',
            'nameservers',
            'server_id',
            'powerdns_id',
            'created_at',
        ]
        read_only_fields = ['id', 'created_at', 'powerdns_id']



class ZoneCreateSerializer(serializers.Serializer):
    """Input for creating a zone; ``type`` is the PowerDNS zone kind."""

    name = serializers.CharField(max_length=255, validators=Zone._meta.get_field('name').validators)
    type = serializers.ChoiceField(choices=Zone.ZONE_KIND_CHOICES, default=Zone.ZONE_KIND_NATIVE)
    account = serializers.UUIDField(required=False, allow_null=True)
    nameservers = serializers.ListField(child=serializers.CharField(max_length=255), required=False, default=list)


class ZoneUpdateSerializer(serializers.Serializer):
    account = serializers.UUIDField(required=False, allow_null=True)
    nameservers = serializers.ListField(child=serializers.CharField(max_length=255), required=False)
    dnssec = serializers.BooleanField(required=False)


class RecordInputSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    record_type = serializers.ChoiceField(choices=Record.RECORD_TYPE_CHOICES)
    content = serializers.CharField()
    ttl = serializers.IntegerField(min_value=0, default=3600)
    disabled = serializers.BooleanField(default=False)


class RecordUpdateSerializer(serializers.Serializer):
    """Changes to one record; ``old_record_type`` and ``old_content`` pick it when the name is ambiguous."""

    name = serializers.CharField(max_length=255, required=False)
    record_type = serializers.ChoiceField(choices=Record.RECORD_TYPE_CHOICES, required=False)
    content = serializers.CharField(required=False)
    ttl = serializers.IntegerField(min_value=0, required=False)
    disabled = serializers.BooleanField(required=False)
    old_record_type = serializers.ChoiceField(choices=Record.RECORD_TYPE_CHOICES, required=False)
    old_content = serializers.CharField(required=False)


class RecordDeleteSerializer(serializers.Serializer):
    record_type = serializers.ChoiceField(choices=Record.RECORD_TYPE_CHOICES)
    content = serializers.CharField(required=False)
