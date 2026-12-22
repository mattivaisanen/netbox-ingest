from django import forms
from django.contrib.contenttypes.models import ContentType
from django.utils.translation import gettext_lazy as _

from utilities.forms import FilterForm
from utilities.forms.fields import DynamicModelChoiceField, JSONField
from utilities.forms.rendering import FieldSet

from . import parsers
from .choices import (
    AuthTypeChoices,
    FetchModeChoices,
    HttpMethodChoices,
    PaginationChoices,
    RunStatusChoices,
    TransformChoices,
    TriggerChoices,
)
from .form_sections import FoldedFieldSet, FoldedFormMixin
from .models import Mapping, MappingField, Source
from .secrets import encrypt


class SourceForm(FoldedFormMixin, forms.ModelForm):
    secret = forms.CharField(
        label=_('Secret'), required=False, strip=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}, render_value=False),
        help_text=_('A password, token, API key or client secret. It is stored encrypted and is never shown '
                    'again.'),
    )
    clear_secret = forms.BooleanField(label=_('Delete the stored secret'), required=False)
    format = forms.ChoiceField(label=_('Format'), choices=parsers.choices, initial='json')
    headers = JSONField(label=_('Headers'), required=False)

    fieldsets = (
        FieldSet('name', 'url', 'fetch_mode', 'records_path', name=_('Source')),
        FieldSet('auth_type', 'auth_username', 'auth_name', 'secret', 'secret_env', 'clear_secret', 'token_url',
                 'oauth_scope', name=_('Authentication')),
        FieldSet('pagination', 'page_size', 'next_path', 'page_param', 'size_param', name=_('Pagination')),
        FieldSet('lookup_url', 'lookup_records_path', 'lookup_key_path', 'lookup_value_path',
                 name=_('Lookup (optional)')),
        FieldSet('interval', name=_('Schedule')),
        FoldedFieldSet('method', 'body', 'headers', 'format', 'verify_tls', 'timeout', 'requests_per_second',
                       'concurrency', name=_('Request Options and Limits')),
        FoldedFieldSet('description', 'enabled', name=_('Additional Information')),
    )

    class Meta:
        model = Source
        fields = (
            'name', 'description', 'enabled', 'fetch_mode', 'method', 'url', 'body', 'headers', 'format',
            'records_path', 'verify_tls', 'timeout', 'auth_type', 'auth_username', 'auth_name', 'secret_env',
            'token_url', 'oauth_scope', 'pagination', 'page_size', 'next_path', 'page_param', 'size_param',
            'lookup_url', 'lookup_records_path', 'lookup_key_path', 'lookup_value_path', 'interval',
            'requests_per_second', 'concurrency',
        )
        widgets = {
            'body': forms.Textarea(attrs={'rows': 4, 'class': 'font-monospace'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.secret_ciphertext:
            self.fields['secret'].help_text = _(
                'A secret is stored. Leave blank to keep it. If you change a URL to another host, you must '
                'enter the secret again.')
        else:
            del self.fields['clear_secret']
        # Show what applies when a limit is left empty.
        from .settings import get_setting

        self.fields['requests_per_second'].help_text = _('Leave blank to use {n}, the limit set by the '
                                                         'administrator.').format(
            n=get_setting('max_requests_per_second'))
        self.fields['concurrency'].help_text = _('Used only when the fetch mode is "Per object". Leave blank '
                                                 'to use {n}, the limit set by the administrator.').format(
            n=get_setting('max_concurrency'))

    def dependent_fields(self):
        auth, paging = AuthTypeChoices, PaginationChoices
        return (
            ('method', (HttpMethodChoices.POST,), ('body',)),
            ('auth_type', (auth.BASIC, auth.OAUTH2), ('auth_username',)),
            ('auth_type', (auth.HEADER, auth.QUERY), ('auth_name',)),
            ('auth_type', (auth.BASIC, auth.BEARER, auth.HEADER, auth.QUERY, auth.OAUTH2), ('secret', 'secret_env')),
            ('auth_type', (auth.OAUTH2,), ('token_url', 'oauth_scope')),
            ('pagination', (paging.PAGE, paging.OFFSET), ('page_size', 'page_param', 'size_param')),
            ('pagination', (paging.NEXT_URL,), ('next_path',)),
            ('fetch_mode', (FetchModeChoices.PER_OBJECT,),
             ('lookup_url', 'lookup_records_path', 'lookup_key_path', 'lookup_value_path')),
        )

    def clean_headers(self):
        return self.cleaned_data.get('headers') or {}

    def clean(self):
        super().clean()
        # Set before Source.clean(), which checks that a new host gets a new secret.
        if self.cleaned_data.get('secret'):
            self.instance.secret_ciphertext = encrypt(self.cleaned_data['secret'])
        elif self.cleaned_data.get('clear_secret'):
            self.instance.secret_ciphertext = ''
        return self.cleaned_data


def _object_type_queryset():
    """Models users can map to: NetBox's and plugins' models with a list view."""
    from core.models import ObjectType

    from .targets import BLOCKED_APPS

    return ObjectType.objects.public().exclude(app_label__in=BLOCKED_APPS).order_by('app_label', 'model')


class MappingForm(FoldedFormMixin, forms.ModelForm):
    source = DynamicModelChoiceField(label=_('Source'), queryset=Source.objects.all())
    object_type = forms.ModelChoiceField(
        label=_('Object type'), queryset=ContentType.objects.none(),
        help_text=_('This mapping writes values to objects of this type.'),
    )
    object_filter = JSONField(label=_('Object filter'), required=False)

    fieldsets = (
        FieldSet('source', 'name', name=_('Mapping')),
        FieldSet('object_type', 'object_filter', name=_('Objects')),
        FieldSet('object_key_field', 'record_key_path', name=_('Matching')),
        FoldedFieldSet('object_key_regex', 'record_key_regex', 'ignore_case', name=_('Matching Options')),
        FoldedFieldSet('description', 'enabled', 'weight', name=_('More About the Mapping')),
    )

    class Meta:
        model = Mapping
        fields = (
            'source', 'name', 'description', 'enabled', 'weight', 'object_type', 'object_filter',
            'object_key_field', 'object_key_regex', 'record_key_path', 'record_key_regex', 'ignore_case',
        )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields['object_type'].queryset = _object_type_queryset()
        self.fields['object_type'].label_from_instance = \
            lambda ot: f'{ot.app_label} | {ot.model_class()._meta.verbose_name if ot.model_class() else ot.model}'

    def clean_object_filter(self):
        return self.cleaned_data.get('object_filter') or {}


class MappingFieldForm(FoldedFormMixin, forms.ModelForm):
    mapping = DynamicModelChoiceField(label=_('Mapping'), queryset=Mapping.objects.all())
    table = JSONField(label=_('Lookup table'), required=False)

    fieldsets = (
        FieldSet('mapping', 'target', 'value_path', name=_('Field')),
        FieldSet('transform', 'expression', 'replacement', 'table', name=_('Transform')),
        FieldSet('overwrite_foreign', name=_('Ownership')),
        FoldedFieldSet('enabled', name=_('More About the Field')),
    )

    class Meta:
        model = MappingField
        fields = ('mapping', 'target', 'value_path', 'enabled', 'transform', 'expression', 'replacement', 'table',
                  'overwrite_foreign')
        widgets = {
            'expression': forms.Textarea(attrs={'rows': 3, 'class': 'font-monospace'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._set_target_choices(self._chosen_mapping())
        # The list of NetBox fields follows the mapping, so redraw the form when it changes.
        self.fields['mapping'].widget.attrs.update({
            'hx-get': '.', 'hx-include': '#form_fields', 'hx-target': '#form_fields',
        })

    def dependent_fields(self):
        return (
            ('transform', (TransformChoices.REGEX, TransformChoices.JINJA), ('expression',)),
            ('transform', (TransformChoices.REGEX,), ('replacement',)),
            ('transform', (TransformChoices.LOOKUP,), ('table',)),
        )

    def _chosen_mapping(self):
        """The mapping picked in the form, or the saved one."""
        value = str(self.data.get('mapping') or self.initial.get('mapping') or '')
        return Mapping.objects.filter(pk=value).first() if value.isdecimal() else None

    def _set_target_choices(self, mapping):
        """Offer the fields the plugin can write on the mapping's model. Without a mapping it stays a text field."""
        if mapping is None or mapping.model is None:
            return
        from . import targets

        choices = [(name, f'{label} ({name})') for name, label, _kind in targets.available(mapping.model)]
        # A value that is not in the list is kept: MappingField.clean() says what is wrong with it.
        current = str(self.data.get('target') or self.initial.get('target') or '')
        if current and current not in dict(choices):
            choices.append((current, current))
        field = self.fields['target']
        self.fields['target'] = forms.ChoiceField(
            label=field.label, choices=[('', '---------'), *choices],
            help_text=_('A field of the {model}, or one of its custom fields (cf_...).').format(
                model=mapping.model._meta.verbose_name),
        )

    def clean_table(self):
        return self.cleaned_data.get('table') or {}


class SourceFilterForm(FilterForm):
    enabled = forms.NullBooleanField(required=False, label=_('Enabled'), widget=forms.Select(
        choices=((None, '---------'), (True, _('Yes')), (False, _('No')))))
    fieldsets = (FieldSet('q', 'enabled'),)


class MappingFilterForm(FilterForm):
    source_id = DynamicModelChoiceField(queryset=Source.objects.all(), required=False, label=_('Source'))
    fieldsets = (FieldSet('q', 'source_id'),)


class RunFilterForm(FilterForm):
    source_id = DynamicModelChoiceField(queryset=Source.objects.all(), required=False, label=_('Source'))
    status = forms.MultipleChoiceField(choices=RunStatusChoices, required=False, label=_('Status'))
    trigger = forms.MultipleChoiceField(choices=TriggerChoices, required=False, label=_('Trigger'))
    dry_run = forms.NullBooleanField(required=False, label=_('Dry run'), widget=forms.Select(
        choices=((None, '---------'), (True, _('Yes')), (False, _('No')))))
    fieldsets = (FieldSet('q', 'source_id', 'status', 'trigger', 'dry_run'),)
