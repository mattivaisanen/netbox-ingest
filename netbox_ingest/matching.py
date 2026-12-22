"""
Matching API records to NetBox objects.

Both sides produce a key: the record from a JSON path, the object from a
field. The object field is one of the model's own fields, a custom field
(custom_field_data__<name>), or one hop to a linked object's name, slug or
address (site__name, primary_ip4__address). Deeper paths are refused: with
the match counts a dry run shows, they would let a user probe fields of any
related object, password hashes included. An
optional regex on either side narrows the key: its first group, or the whole
match when it has no group. Keys that don't match their regex are left out.
"""
import re
from functools import lru_cache

from django.http import QueryDict

from netbox.registry import registry

from . import jsonpath


class FilterError(ValueError):
    pass


@lru_cache(maxsize=256)
def compile_regex(pattern):
    return re.compile(pattern)


def regex_error(pattern):
    if not pattern:
        return ''
    try:
        compile_regex(pattern)
    except re.error as exc:
        return f'Invalid regular expression: {exc}'
    return ''


def make_key(value, regex='', ignore_case=True):
    """A value as a matching key, or None when it has none."""
    if value is None or value is jsonpath.MISSING or isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    if regex:
        match = compile_regex(regex).search(text)
        if not match:
            return None
        text = match.group(1) if match.re.groups else match.group(0)
        if text is None:
            return None
    if not text:
        return None
    return text.casefold() if ignore_case else text


#: Fields of a linked object an object key may use (one hop only).
RELATED_KEY_FIELDS = ('name', 'slug', 'address')


def _plain_field(model, name):
    """The concrete, non-many-to-many field name of model, or None."""
    from django.core.exceptions import FieldDoesNotExist

    try:
        field = model._meta.get_field(name)
    except FieldDoesNotExist:
        return None
    if not getattr(field, 'concrete', False) or field.many_to_many or name.startswith('_'):
        return None
    return field


def object_key_error(model, path):
    """A message if path is not an allowed object key field on model, else ''."""
    parts = (path or '').split('__')
    if not all(parts):
        return f'Unknown field: "{path}".'
    if parts[0] == 'custom_field_data':
        if len(parts) != 2:
            return 'Field: enter a custom field in the format custom_field_data__<name>.'
        from extras.models import CustomField

        if not any(cf.name == parts[1] for cf in CustomField.objects.get_for_model(model)):
            return f'Field: {model._meta.verbose_name} has no custom field "{parts[1]}".'
        return ''
    field = _plain_field(model, parts[0])
    if field is None:
        return f'Unknown field: {model._meta.verbose_name} has no field "{parts[0]}".'
    if len(parts) == 1:
        return ''
    if len(parts) > 2 or not field.is_relation or parts[1] not in RELATED_KEY_FIELDS \
            or _plain_field(field.related_model, parts[1]) is None:
        return ("Field: use a field of the model, custom_field_data__<name>, or a related object followed by "
                f"{', '.join(RELATED_KEY_FIELDS)} (for example, {parts[0]}__name).")
    return ''


def filtered_queryset(model, params):
    """
    The model's objects narrowed by NetBox filter parameters, the same ones
    its list view and REST API accept (e.g. {"site": "hq", "status": ["active"]}).
    """
    queryset = model.objects.all()
    if not params:
        return queryset
    filterset_class = registry['filtersets'].get(f'{model._meta.app_label}.{model._meta.model_name}')
    if filterset_class is None:
        raise FilterError(f'{model._meta.verbose_name} does not support NetBox filters. Leave the filter blank.')
    data = QueryDict(mutable=True)
    for key, value in params.items():
        for item in value if isinstance(value, list) else [value]:
            data.appendlist(key, str(item))
    filterset = filterset_class(data, queryset=queryset)
    if not filterset.is_valid():
        errors = '; '.join(f'{k}: {" ".join(map(str, v))}' for k, v in filterset.errors.items())
        raise FilterError(f'The filter is not valid: {errors}')
    unknown = set(params) - set(filterset.filters)
    if unknown:
        raise FilterError(f'Unknown filter: {", ".join(sorted(unknown))}')
    return filterset.qs


def filter_error(model, params):
    try:
        filtered_queryset(model, params).values('pk')[:0].count()
    except FilterError as exc:
        return str(exc)
    return ''


def _check_key_path(model, field):
    """Checked on every read too: a mapping may predate the rule."""
    message = object_key_error(model, field)
    if message:
        raise FilterError(f'Object key field "{field}": {message}')


def object_keys(queryset, field, regex='', ignore_case=True):
    """{key: [pk, ...]} for the objects in queryset. Objects without a key are left out."""
    _check_key_path(queryset.model, field)
    keys = {}
    for pk, value in queryset.values_list('pk', field).iterator(chunk_size=2000):
        key = make_key(value, regex, ignore_case)
        if key is not None:
            keys.setdefault(key, []).append(pk)
    return keys


def object_key_by_pk(queryset, field, regex='', ignore_case=True):
    """{pk: key or None} for every object in queryset."""
    _check_key_path(queryset.model, field)
    return {
        pk: make_key(value, regex, ignore_case)
        for pk, value in queryset.values_list('pk', field).iterator(chunk_size=2000)
    }


def record_index(records, path, regex='', ignore_case=True):
    """
    ({key: record}, duplicate keys, records without a key). A key that more
    than one record has is ambiguous and is not matched at all.
    """
    index, duplicates, keyless = {}, set(), []
    for record in records:
        key = make_key(jsonpath.get(record, path), regex, ignore_case)
        if key is None:
            keyless.append(record)
        elif key in index or key in duplicates:
            duplicates.add(key)
            index.pop(key, None)
        else:
            index[key] = record
    return index, duplicates, keyless
