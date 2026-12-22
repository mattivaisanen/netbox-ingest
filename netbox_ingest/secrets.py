"""
Source secrets (passwords, tokens, API keys, client secrets).

Stored encrypted with Fernet (AES-128-CBC + HMAC-SHA256, from the
"cryptography" package NetBox already installs). The key is derived from
NetBox's SECRET_KEY, so a database dump alone does not reveal secrets. If
SECRET_KEY changes, stored secrets can no longer be read and must be entered
again; runs say so. A secret can instead come from an environment variable
of the NetBox worker, and then nothing is stored at all. Only variables
starting with the secret_env_prefix setting can be used, so a source cannot
read the worker's own secrets (database password, SECRET_KEY, ...).
"""
import base64
import hashlib
import os

from django.conf import settings


class SecretError(Exception):
    pass


def _fernet():
    from cryptography.fernet import Fernet

    digest = hashlib.sha256(b'netbox-ingest:' + settings.SECRET_KEY.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt(plaintext):
    if not plaintext:
        return ''
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt(ciphertext):
    from cryptography.fernet import InvalidToken

    if not ciphertext:
        return ''
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise SecretError(
            'The stored secret cannot be read. The SECRET_KEY of NetBox may have changed. Enter the secret '
            'again in the source.'
        ) from exc


def env_name_error(name):
    """A message if name is not an environment variable sources may read, else ''."""
    from .settings import get_setting

    prefix = get_setting('secret_env_prefix') or ''
    if name and not name.startswith(prefix):
        return f'The name of the environment variable must start with {prefix} (secret_env_prefix).'
    return ''


def get_secret(source):
    """The source's secret in plain text, '' if it has none."""
    if source.secret_env:
        # Checked again here: the name may have been saved before the
        # prefix existed or changed.
        message = env_name_error(source.secret_env)
        if message:
            raise SecretError(message)
        value = os.environ.get(source.secret_env)
        if value is None:
            raise SecretError(f'The environment variable {source.secret_env} is not set for the NetBox worker.')
        return value
    return decrypt(source.secret_ciphertext)
