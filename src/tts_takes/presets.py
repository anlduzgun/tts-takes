"""Global reusable Voice Presets stored under `~/.tts-takes/presets.json`."""

import json
import os
import secrets as pysecrets
import time

from .specs import find, home


def _presets_file():
    return os.path.join(home(), 'presets.json')


def list_presets():
    path = _presets_file()
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write(items):
    path = _presets_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(items, f, indent=2, ensure_ascii=False)
        f.write('\n')
    os.replace(tmp, path)
    return items


def save_preset(name, engine, settings=None, seed=7, description='', tags=None, preset_id=None):
    name = (name or '').strip()
    if not name:
        raise SystemExit('preset name cannot be empty')
    spec = find(engine)
    merged = {**spec.defaults, **(settings or {})}
    items = list_presets()
    now = time.strftime('%Y-%m-%dT%H:%M:%S')
    if preset_id:
        for item in items:
            if item.get('id') == preset_id:
                item.update(
                    {
                        'name': name,
                        'engine': engine,
                        'provider_type': spec.provider_type,
                        'settings': merged,
                        'seed': int(seed) if seed is not None else 7,
                        'description': (description or '').strip(),
                        'tags': [str(t).strip() for t in (tags or []) if str(t).strip()],
                        'updated': now,
                    }
                )
                _write(items)
                return item
    rec = {
        'id': f'pr_{pysecrets.token_hex(4)}',
        'name': name,
        'engine': engine,
        'provider_type': spec.provider_type,
        'settings': merged,
        'seed': int(seed) if seed is not None else 7,
        'description': (description or '').strip(),
        'tags': [str(t).strip() for t in (tags or []) if str(t).strip()],
        'created': now,
        'updated': now,
    }
    items.insert(0, rec)
    _write(items)
    return rec


def delete_preset(preset_id):
    items = list_presets()
    kept = [x for x in items if x.get('id') != preset_id]
    if len(kept) == len(items):
        raise SystemExit(f'preset "{preset_id}" not found')
    _write(kept)
    return True
