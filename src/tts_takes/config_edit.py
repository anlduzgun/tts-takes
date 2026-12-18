"""Zero-TOML project configuration management: cleanly read/write `tts-takes.toml` from the Studio UI.

Produces human-readable, deterministic TOML while preserving all project settings (title, script, out, export_dir,
vault_note, target_lufs, edit_script, pronounce, engine options, and [[takes]] voice cast profiles).
API keys are NEVER written here.
"""

import json
import os
import re

from . import notebooks, projects, vaultnote
from .project import Project
from .specs import find

NAME_RE = re.compile(r'^[A-Za-z0-9_.-]+$')


def _toml_val(v):
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return '[' + ', '.join(_toml_val(x) for x in v) + ']'
    return json.dumps(str(v), ensure_ascii=False)


def _toml_key(k):
    if re.fullmatch(r'[A-Za-z0-9_-]+', k):
        return k
    return json.dumps(k, ensure_ascii=False)


def render_toml(cfg):
    """Serialize a tts-takes config dict into clean, hand-editable TOML."""
    lines = ['# tts-takes project. Managed by Audio Lab Studio (also safe to edit by hand).']
    top_order = ['title', 'script', 'out', 'lines', 'notebooks', 'export_dir', 'vault_note', 'target_lufs', 'edit_script']
    written = set()
    for k in top_order:
        if k in cfg and cfg[k] not in (None, ''):
            lines.append(f'{k} = {_toml_val(cfg[k])}')
            written.add(k)
    for k, v in cfg.items():
        if k in written or k in ('pronounce', 'engines', 'takes') or v in (None, ''):
            continue
        if not isinstance(v, (dict, list)):
            lines.append(f'{_toml_key(k)} = {_toml_val(v)}')

    pronounce = cfg.get('pronounce') or {}
    if pronounce:
        lines.append('')
        lines.append('[pronounce]')
        for k, v in pronounce.items():
            lines.append(f'{_toml_key(str(k))} = {_toml_val(str(v))}')

    engines = cfg.get('engines') or {}
    for eng_name, opts in engines.items():
        clean = {k: v for k, v in (opts or {}).items() if v not in (None, '') and k != 'api_key'}
        if clean:
            lines.append('')
            lines.append(f'[engines.{_toml_key(eng_name)}]')
            for k, v in clean.items():
                lines.append(f'{_toml_key(k)} = {_toml_val(v)}')

    for t in cfg.get('takes') or []:
        lines.append('')
        lines.append('[[takes]]')
        first = ['name', 'engine']
        for k in first:
            if k in t and t[k] not in (None, ''):
                lines.append(f'{k} = {_toml_val(t[k])}')
        for k, v in t.items():
            if k in first or v in (None, '') or k == 'emphasis':
                continue
            lines.append(f'{_toml_key(k)} = {_toml_val(v)}')
        emph = t.get('emphasis') or {}
        if emph:
            lines.append('emphasis = { ' + ', '.join(f'{_toml_key(k)} = {_toml_val(v)}' for k, v in emph.items()) + ' }')

    return '\n'.join(lines) + '\n'


def _write_cfg(config_path, cfg):
    os.makedirs(os.path.dirname(config_path), exist_ok=True)
    tmp = config_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(render_toml(cfg))
    os.replace(tmp, config_path)


def _validate_take_entry(entry, project=None):
    name = (entry.get('name') or '').strip()
    eng = (entry.get('engine') or '').strip()
    if not name or not NAME_RE.fullmatch(name):
        raise SystemExit(f'cast name "{name}": use letters, digits, - _ . only')
    if not eng:
        raise SystemExit('every voice cast entry needs an engine')
    spec = find(eng, project=project)
    clean = {'name': name, 'engine': eng}
    settings = entry.get('settings') if isinstance(entry.get('settings'), dict) else {}
    for k, v in {**{k: v for k, v in entry.items() if k in spec.defaults}, **settings}.items():
        if k not in spec.defaults:
            raise SystemExit(f'{eng} has no setting "{k}"')
        if v not in (None, ''):
            clean[k] = v
    if entry.get('seeds'):
        clean['seeds'] = [int(s) for s in entry['seeds']]
    elif entry.get('seed') is not None and not spec.deterministic:
        clean['seed'] = int(entry['seed'])
    if entry.get('note'):
        clean['note'] = str(entry['note']).strip()
    if entry.get('emphasis'):
        clean['emphasis'] = dict(entry['emphasis'])
    return clean


def update_project_settings(project, patch):
    """Update top-level project settings in tts-takes.toml without losing [[takes]] or [pronounce]."""
    with project.locked():
        cfg = dict(project.cfg)
        for k in ('title', 'export_dir', 'vault_note'):
            if k in patch:
                val = vaultnote.check(patch[k]) if k == 'vault_note' else (patch[k] or '').strip()
                if val:
                    cfg[k] = val
                else:
                    cfg.pop(k, None)
        if 'target_lufs' in patch and patch['target_lufs'] is not None:
            cfg['target_lufs'] = float(patch['target_lufs'])
        if 'edit_script' in patch and patch['edit_script'] is not None:
            cfg['edit_script'] = bool(patch['edit_script'])
        if 'pronounce' in patch and isinstance(patch['pronounce'], dict):
            cfg['pronounce'] = {str(k).strip(): str(v).strip() for k, v in patch['pronounce'].items() if str(k).strip()}
        _write_cfg(project.config_path, cfg)
    project.store.log('you', 'config_update', keys=sorted(patch.keys()))
    return Project(project.config_path)


def upsert_cast_profile(project, entry, old_name=None):
    """Add or update a [[takes]] Voice Cast profile in tts-takes.toml."""
    clean = _validate_take_entry(entry, project)
    with project.locked():
        cfg = dict(project.cfg)
        takes = list(cfg.get('takes') or [])
        target_name = old_name or clean['name']
        replaced = False
        for i, t in enumerate(takes):
            if t.get('name') == target_name:
                takes[i] = clean
                replaced = True
                break
        if not replaced:
            if any(t.get('name') == clean['name'] for t in takes):
                raise SystemExit(f'voice cast "{clean["name"]}" already exists')
            takes.append(clean)
        cfg['takes'] = takes
        _write_cfg(project.config_path, cfg)
    project.store.log('you', 'cast_upsert', name=clean['name'], engine=clean['engine'])
    return Project(project.config_path)


def delete_cast_profile(project, name):
    with project.locked():
        cfg = dict(project.cfg)
        takes = [t for t in (cfg.get('takes') or []) if t.get('name') != name]
        if len(takes) == len(cfg.get('takes') or []):
            raise SystemExit(f'voice cast "{name}" not found')
        cfg['takes'] = takes
        _write_cfg(project.config_path, cfg)
    project.store.log('you', 'cast_delete', name=name)
    return Project(project.config_path)


def create_project_wizard(
    folder,
    title,
    template='lab',
    takes=None,
    script_text=None,
    export_dir=None,
    vault_note=None,
    target_lufs=-18.0,
):
    """Create a complete Audio Lab project from the UI wizard (zero manual TOML)."""
    vault_note = vaultnote.check(vault_note)
    folder = os.path.abspath(os.path.expanduser((folder or '').strip()))
    if not folder:
        raise SystemExit('choose a folder for the new project')
    title = (title or '').strip() or os.path.basename(folder) or 'Audio Lab Project'
    os.makedirs(folder, exist_ok=True)
    os.makedirs(os.path.join(folder, 'refs'), exist_ok=True)

    config_path = os.path.join(folder, 'tts-takes.toml')
    if os.path.exists(config_path):
        projects.remember(config_path)
        return config_path

    clean_takes = [_validate_take_entry(t) for t in (takes or [])]
    cfg = {
        'title': title,
        'script': 'script.txt',
        'out': 'takes',
        'notebooks': 'notebooks',
        'target_lufs': float(target_lufs),
        'takes': clean_takes,
    }
    if export_dir and export_dir.strip():
        cfg['export_dir'] = export_dir.strip()
    if vault_note and vault_note.strip():
        cfg['vault_note'] = vault_note.strip()
    _write_cfg(config_path, cfg)

    script_path = os.path.join(folder, 'script.txt')
    if not os.path.exists(script_path):
        if script_text is not None and script_text.strip():
            body = script_text.strip() + '\n'
        elif template == 'script':
            body = (
                '# Narration script — one line per cue. Use [[word]] for emphasis and | max 4.5 for duration limits.\n'
                '[01] Look up on a clear night.\n'
                '[02] Every star you see is a [[sun]]. | max 3.5\n'
            )
        else:
            body = '# Narration script — promote cells from your Audio Notebook or add lines here.\n'
        with open(script_path, 'w', encoding='utf-8') as f:
            f.write(body)

    projects.remember(config_path)
    p = Project(config_path)
    if template in ('lab', 'script'):
        notebooks.create_notebook(p, title='Voice Exploration')
    return config_path
