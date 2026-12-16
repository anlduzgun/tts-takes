"""Secure local storage for cloud provider API keys and global studio preferences.

API keys are NEVER written into project folders or `tts-takes.toml`. Lookup order:
1. Environment variables named by the provider (e.g. GEMINI_API_KEY, GOOGLE_API_KEY).
2. macOS Keychain (`security` CLI under service `tts-takes.<provider>`), unless `TTS_TAKES_SECRET_BACKEND=file`.
3. Restricted local file `~/.tts-takes/secrets.json` (mode 0600). A failed Keychain update never writes to this file.
"""

import json
import os
import re
import subprocess
import sys
import tempfile

from .specs import home

KEYCHAIN_ACCOUNT = 'api_key'


def _secrets_file():
    return os.path.join(home(), 'secrets.json')


def _prefs_file():
    return os.path.join(home(), 'preferences.json')


def _use_keychain():
    backend = (os.environ.get('TTS_TAKES_SECRET_BACKEND') or '').strip().lower()
    if backend == 'file':
        return False
    return sys.platform == 'darwin' and os.path.exists('/usr/bin/security')


def _keychain_service(provider):
    return f'tts-takes.{provider}'


def _keychain_get(provider):
    try:
        r = subprocess.run(
            ['/usr/bin/security', 'find-generic-password', '-s', _keychain_service(provider), '-a', KEYCHAIN_ACCOUNT, '-w'],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return None


#: what may stand on the line `security -i` reads, which has no quoting to rely on (API keys and provider names do)
_PLAIN = re.compile(r'[A-Za-z0-9._~+/=-]+')


def _keychain_set(provider, value):
    """Store the key in the Keychain. It goes to `security` on its standard input (`security -i`), never as an
    argument: every user of this Mac can read a running program's arguments in the process list."""
    service = _keychain_service(provider)
    if not (_PLAIN.fullmatch(value) and _PLAIN.fullmatch(service)):
        return False
    try:
        subprocess.run(
            ['/usr/bin/security', '-i'],
            input=f'add-generic-password -U -s {service} -a {KEYCHAIN_ACCOUNT} -w {value}\n',
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return _keychain_get(provider) == value  # `security -i` exits with 0 even when the command in it failed


def _keychain_delete(provider):
    try:
        subprocess.run(
            ['/usr/bin/security', 'delete-generic-password', '-s', _keychain_service(provider), '-a', KEYCHAIN_ACCOUNT],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _file_read():
    path = _secrets_file()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _file_write(data):
    path = _secrets_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # Create a fresh owner-only file before writing any key material.
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.secrets-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write('\n')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def mask(value):
    """Mask a secret for UI display without revealing the key."""
    if not value:
        return None
    s = str(value).strip()
    if len(s) <= 8:
        return '•' * len(s)
    return f'{s[:4]}••••••{s[-4:]}'


def get_secret(provider, env_vars=()):
    """Return (secret_value, source) where source is 'env', 'keychain', 'file', or None."""
    for var in env_vars:
        val = (os.environ.get(var) or '').strip()
        if val:
            return val, f'env:{var}'
    if _use_keychain():
        val = _keychain_get(provider)
        if val:
            return val, 'keychain'
    val = (_file_read().get(provider) or '').strip()
    if val:
        return val, 'file'
    return None, None


def set_secret(provider, value, env_vars=()):
    """Persist an API key securely in Keychain (macOS) or 0600 local secrets file. Returns the storage backend used."""
    value = (value or '').strip()
    if not value:
        raise SystemExit('API key cannot be empty')
    for var in env_vars:
        if os.environ.get(var, '').strip():
            raise SystemExit(f'Update or unset {var} and restart Studio before saving a key here.')
    if _use_keychain():
        if not _keychain_set(provider, value):
            raise SystemExit('Could not verify the Keychain update. Check the key and Keychain access, then try again.')
        # Remove any stale file fallback entry so Keychain is the single stored source.
        data = _file_read()
        if provider in data:
            data.pop(provider, None)
            _file_write(data)
        return 'keychain'
    data = _file_read()
    data[provider] = value
    _file_write(data)
    return 'file'


def delete_secret(provider):
    """Remove stored API key from both Keychain and local fallback file (env vars are untouched)."""
    if _use_keychain():
        _keychain_delete(provider)
    data = _file_read()
    if provider in data:
        data.pop(provider, None)
        _file_write(data)


def provider_status(provider, env_vars=()):
    val, source = get_secret(provider, env_vars)
    return {
        'provider': provider,
        'configured': bool(val),
        'source': source,
        'preferred_storage': 'keychain' if _use_keychain() else 'file',
        'masked': mask(val),
        'env_vars': list(env_vars),
        'consent': bool(load_preferences().get('cloud_consent', {}).get(provider)),
    }


def load_preferences():
    path = _prefs_file()
    defaults = {
        'theme': 'dark',
        'target_lufs': -18.0,
        'cloud_consent': {},
        'default_project_root': os.path.expanduser('~/Documents'),
    }
    if not os.path.exists(path):
        return defaults
    try:
        with open(path, encoding='utf-8') as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            merged = {**defaults, **raw}
            merged['cloud_consent'] = dict(defaults['cloud_consent']) | dict(raw.get('cloud_consent') or {})
            return merged
    except (OSError, ValueError):
        pass
    return defaults


def save_preferences(updates):
    prefs = load_preferences()
    for k, v in (updates or {}).items():
        if k == 'cloud_consent' and isinstance(v, dict):
            prefs['cloud_consent'] = {**prefs.get('cloud_consent', {}), **v}
        else:
            prefs[k] = v
    path = _prefs_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(prefs, f, indent=2, ensure_ascii=False)
        f.write('\n')
    os.replace(tmp, path)
    return prefs


def missing_cloud_consent(engine_names, project=None):
    """Why an engine of `engine_names` may not run yet: the first one that sends text to a cloud API without the
    person's consent (given in Model Hub), as the message to show; None when all may run. The studio and the MCP
    server ask the same question, so an agent can never synthesize with a cloud engine the person has not allowed."""
    from .specs import find

    consented = load_preferences().get('cloud_consent') or {}
    for eng in engine_names:
        s = find(eng, project=project)
        if s.provider_type == 'cloud' and not consented.get(eng):
            return f'{s.title} sends text to a cloud API. Confirm cloud consent in Model Hub first.'
    return None
