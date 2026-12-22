from rest_framework import serializers

from core.models import ObjectType
from netbox.api.fields import ChoiceField, ContentTypeField
from netbox.api.serializers import ValidatedModelSerializer

from ..choices import ItemStatusChoices, RunStatusChoices, TriggerChoices
from ..models import Mapping, MappingField, Run, RunItem, Source
from ..secrets import encrypt
from ..targets import BLOCKED_APPS


class SourceSerializer(ValidatedModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name='plugins-api:netbox_ingest-api:source-detail')
    #: Write only: the secret is never returned.
    secret = serializers.CharField(write_only=True, required=False, allow_blank=True, trim_whitespace=False)
    has_secret = serializers.BooleanField(read_only=True)
    #: Whose permissions scheduled runs write with; set by saving.
    owner = serializers.StringRelatedField(read_only=True)
    # The model's "url" (the API it calls) is "endpoint" here, since "url"
    # is NetBox's link to this object.
    endpoint = serializers.CharField(source='url', max_length=2000)

    class Meta:
        model = Source
        fields = (
            'id', 'url', 'display', 'name', 'description', 'enabled', 'fetch_mode', 'endpoint', 'method', 'body',
            'headers', 'format', 'records_path', 'verify_tls', 'timeout', 'auth_type', 'auth_username',
            'auth_name', 'token_url', 'oauth_scope', 'secret', 'secret_env', 'has_secret', 'pagination',
            'page_size', 'next_path', 'page_param', 'size_param', 'lookup_url', 'lookup_records_path',
            'lookup_key_path', 'lookup_value_path', 'requests_per_second', 'concurrency', 'interval', 'owner',
            'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'name', 'description')

    def validate(self, data):
        secret = data.pop('secret', None)
        # Set before Source.clean(), which checks that a new host gets a new secret.
        if secret:
            data['secret_ciphertext'] = encrypt(secret)
        elif secret == '':
            data['secret_ciphertext'] = ''
        return super().validate(data)


class MappingSerializer(ValidatedModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name='plugins-api:netbox_ingest-api:mapping-detail')
    source = serializers.PrimaryKeyRelatedField(queryset=Source.objects.all())
    # The same choice as the form: public NetBox and plugin models only.
    object_type = ContentTypeField(queryset=ObjectType.objects.public().exclude(app_label__in=BLOCKED_APPS))

    class Meta:
        model = Mapping
        fields = (
            'id', 'url', 'display', 'source', 'name', 'description', 'enabled', 'weight', 'object_type',
            'object_filter', 'record_key_path', 'record_key_regex', 'object_key_field', 'object_key_regex',
            'ignore_case', 'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'name', 'description')


class MappingFieldSerializer(ValidatedModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name='plugins-api:netbox_ingest-api:mappingfield-detail')
    mapping = serializers.PrimaryKeyRelatedField(queryset=Mapping.objects.all())

    class Meta:
        model = MappingField
        fields = (
            'id', 'url', 'display', 'mapping', 'target', 'value_path', 'transform', 'expression', 'replacement',
            'table', 'overwrite_foreign', 'enabled', 'created', 'last_updated',
        )
        brief_fields = ('id', 'url', 'display', 'target')


class RunSerializer(ValidatedModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name='plugins-api:netbox_ingest-api:run-detail')
    source = serializers.PrimaryKeyRelatedField(read_only=True)
    status = ChoiceField(choices=RunStatusChoices, read_only=True)
    trigger = ChoiceField(choices=TriggerChoices, read_only=True)
    user = serializers.StringRelatedField(read_only=True)
    applied_by = serializers.StringRelatedField(read_only=True)

    class Meta:
        model = Run
        fields = (
            'id', 'url', 'display', 'source', 'dry_run', 'trigger', 'status', 'user', 'created', 'started',
            'finished', 'applied', 'applied_by', 'counts', 'stats', 'log', 'error', 'job_id',
        )
        read_only_fields = fields
        brief_fields = ('id', 'url', 'display', 'status')


class RunItemSerializer(serializers.ModelSerializer):
    status = ChoiceField(choices=ItemStatusChoices, read_only=True)
    object_type = ContentTypeField(read_only=True)
    mapping = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = RunItem
        fields = ('id', 'mapping', 'object_type', 'object_id', 'object_repr', 'key', 'target', 'old', 'new',
                  'status', 'message')
        read_only_fields = fields
