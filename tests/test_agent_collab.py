"""Tests for Phase A Human + Agent Audio Collaboration:
- Global multi-project MCP v2 (list_projects, project resolution, client identity normalization, stdio JSON-RPC)
- Full Audio Notebook MCP tools (list_notebooks, read_notebook, add_notebook_cell, fork_notebook_output, cloud consent)
- Upgraded listening_notes, agent-signed add_region_note with ownership protection, structured add_critique + status API
- Safe audio slicing (slicing.slice_wav + MCP slice_audio)
- External file watcher (watcher.ProjectWatcher, StudioActivity, SSE event emission)
- Agent Connect endpoint (GET /api/agents/config) and optional CLI config for `tts-takes mcp`.
"""

import io
import json
import os
import sys

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

SRC = os.path.join(os.path.dirname(__file__), '..', 'src')
sys.path.insert(0, SRC)
from tts_takes import cli, config_edit, mcp, notebooks, projects, secrets, slicing, specs  # noqa: E402
from tts_takes.api import watcher  # noqa: E402
from tts_takes.api.app import create_app  # noqa: E402
from tts_takes.api.events import EventBus  # noqa: E402
from tts_takes.project import Project  # noqa: E402


def _make_wav(path, dur_s=2.0, sr=24000, freq=220.0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    n = int(round(dur_s * sr))
    t = np.linspace(0.0, dur_s, n, endpoint=False, dtype=np.float32)
    sf.write(path, 0.25 * np.sin(2.0 * np.pi * freq * t), sr, subtype='PCM_16')
    return path


def _fake_synth_factory(dur_s=2.0):
    counter = {'n': 0}

    def fake_synth(project, engine, text, settings=None, seed=None, out_path=None, by='notebook', **kw):
        counter['n'] += 1
        _make_wav(out_path, dur_s=dur_s)
        return {
            'engine': engine,
            'provider_type': specs.find(engine).provider_type,
            'settings': dict(settings or {}),
            'seed': seed if seed is not None else counter['n'],
            'text': text.replace('[[', '').replace(']]', ''),
            'source_text': text,
            'phonemes': kw.get('phonemes'),
            'emphasis': kw.get('emphasis') or {},
            'by': by,
            'created': f'2026-12-13T23:00:{counter["n"]:02d}',
            'dur': dur_s,
            'lufs': -18.0,
            'peak_db': -10.5,
            'pauses': [[0.9, 0.2]],
            'pitch_hz': 145.0,
            'pitch_range_st': 3.5,
            'outline': [0.4] * 40,
        }

    return fake_synth


@pytest.fixture
def collab_env(tmp_path, monkeypatch):
    home = tmp_path / 'home'
    monkeypatch.setenv('TTS_TAKES_HOME', str(home))
    monkeypatch.setenv('TTS_TAKES_SECRET_BACKEND', 'file')
    monkeypatch.delenv('TTS_TAKES_AGENT', raising=False)
    monkeypatch.chdir(tmp_path)
    specs._cache.clear()
    fake = _fake_synth_factory(dur_s=2.0)
    monkeypatch.setattr(notebooks, 'synth_single', fake)

    # Create two projects so multi-project resolution is thoroughly exercised.
    p1_cfg = config_edit.create_project_wizard(
        str(tmp_path / 'alpha'),
        title='Alpha Documentary',
        template='lab',
        takes=[{'name': 'k-adam', 'engine': 'kokoro', 'voice': 'am_adam', 'speed': 1.0}],
        script_text='[01] Light crosses empty space in silence.\n',
    )
    p2_cfg = config_edit.create_project_wizard(
        str(tmp_path / 'beta'),
        title='Beta Podcast',
        template='lab',
        takes=[{'name': 'k-bella', 'engine': 'kokoro', 'voice': 'af_bella', 'speed': 1.0}],
        script_text='[01] Welcome back to the studio.\n',
    )
    p1, p2 = Project(p1_cfg), Project(p2_cfg)

    # Seed one notebook output and one script take in Alpha.
    nb_id = notebooks.list_notebooks(p1)[0]['id']
    cell_id = notebooks.get_notebook(p1, nb_id)['cells'][0]['id']
    notebooks.update_cell(
        p1,
        nb_id,
        cell_id,
        {
            'text': 'Every star you see is a [[sun]].',
            'max': 4.0,
            'targets': [{'id': 't1', 'label': 'Kokoro Adam', 'engine': 'kokoro', 'settings': {'voice': 'am_adam', 'speed': 1.0}}],
        },
    )
    out = notebooks.run_cell(p1, nb_id, cell_id)[0]

    wav_script = p1.file('audio', '01', 'k-adam.wav')
    _make_wav(wav_script, dur_s=2.5)
    p1.store.add_takes(
        [
            (
                '01',
                'k-adam',
                {
                    'take': 'k-adam',
                    'engine': 'kokoro',
                    'provider_type': 'local',
                    'settings': {'voice': 'am_adam', 'speed': 1.0},
                    'seed': 0,
                    'text': 'Light crosses empty space in silence.',
                    'source_text': 'Light crosses empty space in silence.',
                    'line_text': 'Light crosses empty space in silence.',
                    'by': 'config',
                    'created': '2026-12-13T22:50:00',
                    'dur': 2.5,
                    'lufs': -18.2,
                    'peak_db': -9.0,
                    'pauses': [[1.0, 0.25]],
                    'pitch_hz': 130.0,
                    'pitch_range_st': 4.0,
                    'outline': [0.5] * 30,
                },
            )
        ],
        who='config',
    )

    yield {
        'tmp': tmp_path,
        'home': home,
        'p1': p1,
        'p2': p2,
        'p1_id': projects.pid(p1_cfg),
        'p2_id': projects.pid(p2_cfg),
        'nb_id': nb_id,
        'cell_id': cell_id,
        'out_id': out['id'],
    }
    specs._cache.clear()


# --- 1. agent identity & stdio JSON-RPC -------------------------------------------------------------------------------


def test_agent_slug_normalization():
    assert mcp.agent_slug('Claude Code') == 'claude'
    assert mcp.agent_slug('claude-desktop') == 'claude'
    assert mcp.agent_slug('openai-codex-cli') == 'codex'
    assert mcp.agent_slug('codex') == 'codex'
    assert mcp.agent_slug('Antigravity IDE') == 'antigravity'
    assert mcp.agent_slug('gemini-cli') == 'gemini'
    assert mcp.agent_slug('Cursor') == 'cursor'
    assert mcp.agent_slug('') == 'agent'
    assert mcp.agent_slug(None) == 'agent'
    assert mcp.agent_slug('you') == 'agent-you'
    assert mcp.agent_slug('studio') == 'agent-studio'
    assert mcp.agent_slug('My Custom Audio Bot 2026 Extra Long') == 'my-custom-audio-bot-2026'


def _run_stdio(requests, config_path=None):
    stdin = io.StringIO('\n'.join(json.dumps(r) for r in requests) + '\n')
    stdout = io.StringIO()
    old_in, old_out, old_err = sys.stdin, sys.stdout, sys.stderr
    try:
        sys.stdin, sys.stdout, sys.stderr = stdin, stdout, io.StringIO()
        mcp.serve(config_path)
    finally:
        sys.stdin, sys.stdout, sys.stderr = old_in, old_out, old_err
    return [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]


def test_global_mcp_stdio_identity_and_multi_project(collab_env):
    p1_id, p2_id = collab_env['p1_id'], collab_env['p2_id']
    replies = _run_stdio(
        [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'clientInfo': {'name': 'openai-codex'}}},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
            {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'list_projects', 'arguments': {}}},
            # Without `project` when 2 projects exist -> clear error listing both
            {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'list_notebooks', 'arguments': {}}},
            # With `project` by title -> works and signs writes as `codex`
            {
                'jsonrpc': '2.0',
                'id': 5,
                'method': 'tools/call',
                'params': {
                    'name': 'add_region_note',
                    'arguments': {
                        'project': 'Alpha Documentary',
                        'target': {
                            'notebook': collab_env['nb_id'],
                            'cell': collab_env['cell_id'],
                            'output': collab_env['out_id'],
                        },
                        'start_s': 0.5,
                        'end_s': 1.1,
                        'text': 'Slightly rushed on star',
                    },
                },
            },
        ],
        config_path=None,
    )
    assert replies[0]['result']['serverInfo']['name'] == 'tts-takes'
    tool_names = {t['name'] for t in replies[1]['result']['tools']}
    assert {
        'list_projects',
        'list_notebooks',
        'read_notebook',
        'add_notebook_cell',
        'fork_notebook_output',
        'add_region_note',
        'add_critique',
        'slice_audio',
        'listening_notes',
    } <= tool_names

    listed = json.loads(replies[2]['result']['content'][0]['text'])
    ids = {p['id'] for p in listed['projects']}
    assert ids == {p1_id, p2_id}

    assert replies[3]['result']['isError'] is True
    assert p1_id in replies[3]['result']['content'][0]['text']

    assert 'isError' not in replies[4]['result']
    regions = json.loads(replies[4]['result']['content'][0]['text'])['regions']
    assert len(regions) == 1 and regions[0]['by'] == 'codex' and regions[0]['text'] == 'Slightly rushed on star'


def test_project_resolution_variants(collab_env, monkeypatch):
    p1, p2 = collab_env['p1'], collab_env['p2']
    # By id, folder, config, title
    assert mcp._resolve_project(None, collab_env['p1_id']).config_path == p1.config_path
    assert mcp._resolve_project(None, p1.root).config_path == p1.config_path
    assert mcp._resolve_project(None, p1.config_path).config_path == p1.config_path
    assert mcp._resolve_project(None, 'beta podcast').config_path == p2.config_path
    # Default config wins when arg omitted; explicit arg overrides default
    assert mcp._resolve_project(p1.config_path, None).config_path == p1.config_path
    assert mcp._resolve_project(p1.config_path, collab_env['p2_id']).config_path == p2.config_path
    # CWD tts-takes.toml wins when no default_config and no arg
    monkeypatch.chdir(p2.root)
    assert mcp._resolve_project(None, None).config_path == p2.config_path


# --- 2. Audio Notebook MCP tools + cloud consent ----------------------------------------------------------------------


def test_notebook_mcp_read_add_fork_and_consent(collab_env):
    p1 = collab_env['p1']
    nb_id, cell_id, out_id = collab_env['nb_id'], collab_env['cell_id'], collab_env['out_id']

    listed = mcp.call(p1, 'list_notebooks', {}, agent='antigravity')
    assert listed['project']['id'] == collab_env['p1_id']
    assert listed['notebooks'][0]['id'] == nb_id and listed['notebooks'][0]['output_count'] == 1

    nb = mcp.call(p1, 'read_notebook', {'notebook': nb_id}, agent='antigravity')
    assert nb['audio_root'] == p1.out
    o0 = nb['cells'][0]['outputs'][0]
    assert o0['id'] == out_id and os.path.isabs(o0['abs_path']) and os.path.isfile(o0['abs_path'])
    assert 'outline' not in o0  # bulky waveform array omitted for crisp agent context

    # Add markdown + synth cell with run=True
    md = mcp.call(
        p1,
        'add_notebook_cell',
        {'notebook': nb_id, 'kind': 'markdown', 'title': 'Plan', 'markdown': 'Try slower.'},
        agent='antigravity',
    )
    assert md['cell']['kind'] == 'markdown'
    syn = mcp.call(
        p1,
        'add_notebook_cell',
        {
            'notebook': nb_id,
            'kind': 'synth',
            'text': 'Another calm test line.',
            'targets': [{'engine': 'kokoro', 'settings': {'voice': 'am_adam', 'speed': 0.9}}],
            'run': True,
        },
        agent='antigravity',
    )
    assert len(syn['outputs']) == 1 and syn['outputs'][0]['by'] == 'antigravity'

    # Fork existing output: records author + origin rationale + parent
    forked = mcp.call(
        p1,
        'fork_notebook_output',
        {
            'notebook': nb_id,
            'cell': cell_id,
            'output': out_id,
            'settings': {'speed': 0.88},
            'why': 'slower pacing on sun',
        },
        agent='codex',
    )
    assert forked['new']['parent'] == out_id
    assert forked['new']['by'] == 'codex'
    assert forked['new']['origin'] == 'slower pacing on sun'
    assert forked['new']['settings']['speed'] == 0.88
    assert forked['base']['id'] == out_id and 'outline' not in forked['new']

    # Cloud consent enforcement: Gemini TTS is blocked until consented
    with pytest.raises(SystemExit, match='consent'):
        mcp.call(
            p1,
            'fork_notebook_output',
            {'notebook': nb_id, 'cell': cell_id, 'output': out_id, 'engine': 'gemini-tts'},
            agent='codex',
        )
    secrets.save_preferences({'cloud_consent': {'gemini-tts': True}})
    cloud_fork = mcp.call(
        p1,
        'fork_notebook_output',
        {'notebook': nb_id, 'cell': cell_id, 'output': out_id, 'engine': 'gemini-tts', 'why': 'try gemini'},
        agent='codex',
    )
    assert cloud_fork['new']['engine'] == 'gemini-tts' and cloud_fork['new']['by'] == 'codex'


# --- 3. Region notes ownership, critiques + status API, listening_notes -----------------------------------------------


def test_region_note_ownership_and_listening_notes(collab_env):
    p1 = collab_env['p1']
    nb_id, cell_id, out_id = collab_env['nb_id'], collab_env['cell_id'], collab_env['out_id']

    # Human leaves a timed note on the notebook output
    human_out = notebooks.update_output(
        p1, nb_id, cell_id, out_id, region={'start_s': 0.2, 'end_s': 0.8, 'text': 'Too sharp here'}
    )
    human_rid = human_out['regions'][0]['id']

    # Agent CANNOT edit or delete the human's note
    with pytest.raises(SystemExit, match='only your own notes'):
        mcp.call(
            p1,
            'add_region_note',
            {
                'target': {'notebook': nb_id, 'cell': cell_id, 'output': out_id},
                'id': human_rid,
                'start_s': 0.2,
                'end_s': 0.8,
                'text': 'Overwritten',
            },
            agent='claude',
        )

    # Agent CAN add, edit, and delete its own note
    added = mcp.call(
        p1,
        'add_region_note',
        {
            'target': {'notebook': nb_id, 'cell': cell_id, 'output': out_id},
            'start_s': 1.0,
            'end_s': 1.6,
            'text': 'Pause feels natural',
            'kind': 'critique',
        },
        agent='claude',
    )
    agent_note = next(r for r in added['regions'] if r.get('by') == 'claude')
    assert agent_note['kind'] == 'critique' and agent_note.get('created')

    # Another agent cannot touch claude's note
    with pytest.raises(SystemExit, match='only your own notes'):
        mcp.call(
            p1,
            'add_region_note',
            {'target': {'notebook': nb_id, 'cell': cell_id, 'output': out_id}, 'id': agent_note['id'], 'delete': True},
            agent='codex',
        )

    # listening_notes returns enriched fields + filters
    ln = mcp.call(p1, 'listening_notes', {'notebook': nb_id}, agent='codex')
    assert ln['audio_root'] == p1.out and len(ln['takes']) == 1
    entry = ln['takes'][0]
    assert os.path.isabs(entry['abs_path']) and entry['dur'] == 2.0 and entry['lufs'] == -18.0
    assert len(entry['regions']) == 2
    assert mcp.call(p1, 'listening_notes', {'line': '01'}, agent='codex')['takes'] == []

    # Same agent deletes its own note cleanly; human note remains
    after = mcp.call(
        p1,
        'add_region_note',
        {'target': {'notebook': nb_id, 'cell': cell_id, 'output': out_id}, 'id': agent_note['id'], 'delete': True},
        agent='claude',
    )
    assert [r['id'] for r in after['regions']] == [human_rid]


def test_critiques_mcp_api_and_promote(collab_env):
    p1 = collab_env['p1']
    pid, nb_id, cell_id, out_id = collab_env['p1_id'], collab_env['nb_id'], collab_env['cell_id'], collab_env['out_id']

    # Notebook critique via MCP
    nb_res = mcp.call(
        p1,
        'add_critique',
        {
            'target': {'notebook': nb_id, 'cell': cell_id, 'output': out_id},
            'summary': 'Slow down slightly around 1.2s.',
            'start_s': 1.0,
            'end_s': 1.6,
            'suggested_settings': {'speed': 0.92},
        },
        agent='gemini',
    )
    cid = nb_res['critique']['id']
    assert nb_res['critique']['by'] == 'gemini' and nb_res['critique']['status'] == 'open'

    # Script take critique via MCP
    sc_res = mcp.call(
        p1,
        'add_critique',
        {
            'target': {'line': '01', 'take': 'k-adam'},
            'summary': 'Add a brief pause before silence.',
            'suggested_text': 'Light crosses empty space — in silence.',
        },
        agent='claude',
    )
    sc_cid = sc_res['critique']['id']
    assert sc_res['critique']['by'] == 'claude'

    # API status transitions (notebook + script) and error codes
    tc = TestClient(create_app(watch_external=False))
    r1 = tc.post(
        f'/api/projects/{pid}/critiques/status',
        json={'target': {'notebook': nb_id, 'cell': cell_id, 'output': out_id}, 'id': cid, 'status': 'applied'},
    )
    assert r1.status_code == 200 and r1.json()['critiques'][0]['status'] == 'applied'

    r2 = tc.post(
        f'/api/projects/{pid}/critiques/status',
        json={'target': {'line': '01', 'variant': 'k-adam'}, 'id': sc_cid, 'status': 'dismissed'},
    )
    assert r2.status_code == 200 and r2.json()['critiques'][0]['status'] == 'dismissed'

    # Bad status -> 400; missing critique id -> 404
    bad = tc.post(
        f'/api/projects/{pid}/critiques/status',
        json={'target': {'line': '01', 'variant': 'k-adam'}, 'id': sc_cid, 'status': 'bogus'},
    )
    assert bad.status_code == 400
    missing = tc.post(
        f'/api/projects/{pid}/critiques/status',
        json={'target': {'line': '01', 'variant': 'k-adam'}, 'id': 'cr_missing', 'status': 'dismissed'},
    )
    assert missing.status_code == 404

    # Promote preserves critiques on the promoted script take
    promoted = notebooks.promote_to_script(p1, nb_id, cell_id, output_id=out_id)
    p1_reloaded = Project(p1.config_path)
    take = p1_reloaded.store.take(promoted['line'], promoted['take'])
    assert len(take['critiques']) == 1 and take['critiques'][0]['id'] == cid


# --- 4. Audio slicing -------------------------------------------------------------------------------------------------


def test_slice_audio_mcp_and_safety(collab_env, tmp_path):
    p1 = collab_env['p1']
    nb_id, cell_id, out_id = collab_env['nb_id'], collab_env['cell_id'], collab_env['out_id']
    notebooks.update_output(p1, nb_id, cell_id, out_id, region={'start_s': 0.9, 'end_s': 1.3, 'text': 'Check pronunciation'})

    res = mcp.call(
        p1,
        'slice_audio',
        {
            'target': {'notebook': nb_id, 'cell': cell_id, 'output': out_id},
            'start_s': 1.0,
            'end_s': 1.4,
            'pad_s': 0.25,
        },
        agent='codex',
    )
    assert os.path.isfile(res['path']) and res['rel_path'].startswith('.slices/')
    assert res['clip_start_s'] == pytest.approx(0.75, abs=0.01)
    assert res['clip_end_s'] == pytest.approx(1.65, abs=0.01)
    assert res['focus_start_s'] == pytest.approx(0.25, abs=0.01)
    assert res['focus_end_s'] == pytest.approx(0.65, abs=0.01)
    assert res['dur'] == pytest.approx(0.9, abs=0.01)
    assert len(res['regions_in_slice']) == 1
    info = sf.info(res['path'])
    assert info.samplerate == 24000 and info.subtype == 'PCM_16'

    # Edge clamping at 0.0 and dur
    edge = mcp.call(
        p1,
        'slice_audio',
        {'target': {'line': '01', 'take': 'k-adam'}, 'start_s': 0.0, 'end_s': 0.3, 'pad_s': 1.0},
        agent='codex',
    )
    assert edge['clip_start_s'] == 0.0 and edge['focus_start_s'] == 0.0

    # Invalid range and path escape refused
    with pytest.raises(SystemExit, match='start_s < end_s'):
        mcp.call(
            p1,
            'slice_audio',
            {'target': {'line': '01', 'take': 'k-adam'}, 'start_s': 1.5, 'end_s': 1.0},
        )
    slices_dir = p1.file('.slices')
    with pytest.raises(SystemExit, match=r'\.slices'):
        slicing.slice_wav(p1.file('audio', '01', 'k-adam.wav'), str(tmp_path / 'escape.wav'), 0.1, 0.5, slices_dir=slices_dir)


# --- 5. External watcher & SSE live sync ------------------------------------------------------------------------------


def test_external_watcher_detects_agent_changes_and_quiet_window(collab_env):
    p1 = collab_env['p1']
    pid = collab_env['p1_id']
    bus = EventBus()
    pw = watcher.ProjectWatcher()
    now = {'t': 100.0}
    activity = watcher.StudioActivity(quiet_s=3.0, clock=lambda: now['t'])

    # Without subscribers, tick does nothing
    assert watcher.tick(bus, pw, activity) == []

    # Subscribe a dummy queue
    import asyncio

    loop = asyncio.new_event_loop()
    try:
        q = bus.subscribe(loop)
        # First scan establishes baseline -> 0 events
        assert watcher.tick(bus, pw, activity) == []

        # External MCP write to notebook -> external=True, notebooks_changed=True
        mcp.call(
            p1,
            'add_notebook_cell',
            {'notebook': collab_env['nb_id'], 'kind': 'markdown', 'markdown': 'Agent note'},
            agent='claude',
        )
        events = watcher.tick(bus, pw, activity)
        assert len(events) == 1
        assert events[0]['project_id'] == pid
        assert events[0]['source'] == 'watcher'
        assert events[0]['external'] is True
        assert events[0]['notebooks_changed'] is True

        # Studio's own mutation within quiet window -> external=False
        activity.touch(pid)
        mcp.call(
            p1,
            'add_notebook_cell',
            {'notebook': collab_env['nb_id'], 'kind': 'markdown', 'markdown': 'Studio write'},
            agent='claude',
        )
        events2 = watcher.tick(bus, pw, activity)
        assert len(events2) == 1 and events2[0]['external'] is False

        # After quiet window expires -> external=True again
        now['t'] += 5.0
        with open(p1.script_path, 'a', encoding='utf-8') as f:
            f.write('[02] Another line.\n')
        events3 = watcher.tick(bus, pw, activity)
        assert len(events3) == 1 and events3[0]['external'] is True and events3[0]['script_changed'] is True
        bus.unsubscribe(q)
    finally:
        loop.close()


# --- 6. Agent Connect config endpoint & CLI optional config -----------------------------------------------------------


def test_agents_config_endpoint_and_cli_optional_mcp(collab_env, monkeypatch):
    tc = TestClient(create_app(watch_external=False))
    r = tc.get('/api/agents/config')
    assert r.status_code == 200
    data = r.json()
    assert data['server_name'] == 'tts-takes'
    assert data['args'][-1] == 'mcp'
    assert data['projects_count'] == 2
    assert len(data['tools']) >= 8
    snips = data['snippets']
    assert 'claude mcp add --scope user' in snips['claude_code_cli']
    assert 'codex mcp add tts-takes' in snips['codex_cli']
    # Both machine-readable snippets parse cleanly as TOML and JSON
    parsed_toml = tomllib.loads(snips['codex_toml'])
    assert parsed_toml['mcp_servers']['tts-takes']['command'] == data['command']
    parsed_json = json.loads(snips['mcp_json'])
    assert parsed_json['mcpServers']['tts-takes']['args'] == data['args']

    # CLI `tts-takes mcp` accepts no config argument (global mode)
    called = []
    monkeypatch.setattr(mcp, 'serve', lambda cfg=None: called.append(cfg))
    cli.main(['mcp'])
    assert called == [None]
    cli.main(['mcp', collab_env['p1'].config_path])
    assert called == [None, os.path.abspath(collab_env['p1'].config_path)]


def test_mcp_process_and_studio_share_notebook(collab_env):
    """Two real CLI processes share a notebook with a studio writer, even on non-UTF-8 hosts."""
    import subprocess
    from concurrent.futures import ThreadPoolExecutor

    p, nid = collab_env['p1'], collab_env['nb_id']
    before = len(notebooks.get_notebook(p, nid)['cells'])

    def write(agent):
        requests = [
            {'id': 1, 'method': 'initialize', 'params': {'clientInfo': {'name': agent}}},
            {'id': 2, 'method': 'tools/call', 'params': ['bad']},
            {'id': 3, 'method': 'ping'},
        ]
        for i in range(6):
            args = {'notebook': nid, 'kind': 'markdown', 'markdown': f'{agent} • İstanbul 🎧 {i}'}
            requests.append({'id': i + 4, 'method': 'tools/call', 'params': {'name': 'add_notebook_cell', 'arguments': args}})
        payload = ''.join(json.dumps(dict(msg, jsonrpc='2.0'), ensure_ascii=False) + '\n' for msg in requests)
        reply = subprocess.run(
            [sys.executable, '-m', 'tts_takes', 'mcp', p.config_path],
            input=payload,
            encoding='utf-8',
            capture_output=True,
            check=True,
            timeout=45,
            env={**os.environ, 'PYTHONIOENCODING': 'ascii'},
        )
        results = [json.loads(line) for line in reply.stdout.splitlines()]
        assert len(results) == len(requests)
        assert results[1]['error']['code'] == -32602 and results[2]['result'] == {}
        for response in results[3:]:
            assert json.loads(response['result']['content'][0]['text'])['cell']['by'] == agent

    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(write, name) for name in ('codex', 'claude')]
        for i in range(6):
            notebooks.add_cell(p, nid, kind='markdown', data={'markdown': f'you • İstanbul 🎧 {i}'})
        for worker in workers:
            worker.result()
    tc = TestClient(create_app(watch_external=False))
    cells = tc.get(f'/api/projects/{collab_env["p1_id"]}/notebooks/{nid}').json()['notebook']['cells'][before:]
    assert len(cells) == len({cell['id'] for cell in cells}) == 18
    assert {cell['markdown'] for cell in cells} == {
        f'{a} • İstanbul 🎧 {i}' for a in ('you', 'codex', 'claude') for i in range(6)
    }


def test_create_same_title_and_restore_without_overwrite(collab_env):
    from concurrent.futures import ThreadPoolExecutor

    p = collab_env['p1']
    first = notebooks.create_notebook(p, 'New Project')
    notebooks.delete_notebook(p, first['id'])
    with ThreadPoolExecutor(max_workers=6) as pool:
        created = list(pool.map(lambda _: notebooks.create_notebook(p, 'New Project'), range(12)))
    restored = notebooks.restore_notebook(p, first['id'])
    assert restored == first
    assert len({item['id'] for item in [restored, *created]}) == 13
    for item in created:
        assert notebooks.get_notebook(p, item['id']) == item


def test_docker_mcp_snippets_connect_to_running_studio(collab_env, monkeypatch):
    monkeypatch.setenv('TTS_DOCKER_CONTAINER', 'test-studio')
    data = TestClient(create_app(watch_external=False)).get('/api/agents/config').json()
    args = ['exec', '-i', 'test-studio', 'tts-takes', 'mcp']
    assert data['command'] == 'docker' and data['args'] == args
    assert data['env'] == {}
    snippets = data['snippets']
    for key in ('claude_code_cli', 'codex_cli'):
        assert snippets[key].endswith(' -- docker exec -i test-studio tts-takes mcp')
    assert tomllib.loads(snippets['codex_toml'])['mcp_servers']['tts-takes'] == {'command': 'docker', 'args': args}
    assert json.loads(snippets['mcp_json'])['mcpServers']['tts-takes'] == {'command': 'docker', 'args': args}


def test_agent_script_take_roundtrip_and_export(collab_env, monkeypatch, capsys):
    """Exercise generation and the real take store, substituting only the speech model."""
    from tts_takes import generate

    project = collab_env['p1']
    calls = []

    def synth(project, engine, jobs, log):
        calls.append(engine)
        for job in jobs:
            _make_wav(job['out'], freq=320)

    monkeypatch.setattr(generate, 'run_engine', synth)
    base = {'line': '01', 'base': 'k-adam'}
    for options, reason in [
        ({'engine': 'gemini-tts'}, 'consent'),
        ({'settings': {'no_such_option': 1}}, 'no setting'),
        ({'settings': ['bad']}, 'object'),
        ({}, 'same way'),
        ({'base': 'missing'}, 'no take'),
    ]:
        with pytest.raises(SystemExit, match=reason):
            mcp.call(project, 'make_take', {**base, **options}, agent='codex')
    assert not calls

    result = mcp.call(project, 'make_take', {**base, 'settings': {'speed': 0.88}, 'why': 'Slower ending'}, agent='codex')
    variant = result['made']
    assert calls == ['kokoro'] and result['new']['made_from'] == 'k-adam'
    assert result['new']['by'] == 'codex' and result['new']['why'] == 'Slower ending'
    target = {'line': '01', 'take': variant}
    mcp.call(project, 'note', {**target, 'text': 'Keep this pace.'}, agent='codex')
    mcp.call(project, 'pick', target, agent='codex')
    with pytest.raises(SystemExit, match='give .*line'):
        mcp.call(project, 'reply', {'text': 'Oops', 'takes': [variant]})
    with pytest.raises(SystemExit, match='has no take'):
        mcp.call(project, 'reply', {'text': 'Oops', 'line': '01', 'takes': ['missing']})
    reply = mcp.call(project, 'reply', {'text': 'Ready', 'line': '01', 'takes': [variant]}, agent='codex')
    assert reply['ok'] and mcp.call(project, 'get_messages', {'include_done': True})
    (line,) = mcp.call(project, 'overview', {'line': '01'})['lines']
    assert line['pick'] == variant and line['history']
    take = next(t for t in line['takes'] if t['take'] == variant)
    assert take['note'] == 'Keep this pace.' and take['settings']['speed'] == 0.88

    cli.main(['status', project.config_path])
    assert variant in capsys.readouterr().out
    destination = collab_env['tmp'] / 'finished'
    cli.main(['export', project.config_path, '--to', str(destination), '--apply-gain'])
    assert (destination / 'manifest.json').is_file() and len(list(destination.glob('*.wav'))) == 1


def test_generation_preserves_completed_takes_and_old_notes(collab_env, monkeypatch):
    from tts_takes import generate

    project = collab_env['p1']
    before = project.store.take('01', 'k-adam')
    project.store.note('01', 'k-adam', 'Original text')
    project.store.pick('01', 'k-adam')
    assert generate.generate(project) == 0
    assert generate.plan(project, take_names=['unselected']) == ({}, {})
    assert generate.plan(project, line_ids=['unselected']) == ({}, {})
    project.lines[0].update(text='A new line.', spoken='A new line.')
    project.lines.append({**project.lines[0], 'id': '02'})

    def partial(project, engine, jobs, log):
        _make_wav(jobs[0]['out'])
        raise SystemExit('engine stopped')

    monkeypatch.setattr(generate, 'run_engine', partial)
    with pytest.raises(SystemExit, match='engine stopped'):
        generate.generate(project)
    assert not os.path.exists(project.file('.busy.json'))
    saved = project.store.picks()['01']
    assert saved != 'k-adam' and project.store.notes()['01/' + saved] == 'Original text'
    assert project.store.take('01', saved)['text'] == before['text']
    assert project.store.take('01', 'k-adam')['text'] == 'A new line.'
    assert not project.store.take('02', 'k-adam')
    _, todo = generate.plan(project)
    assert [j['meta']['line'] for j in todo['kokoro']] == ['02']


def test_reference_generation_reuses_synthetic_audio(collab_env):
    from tts_takes import generate

    project = collab_env['p1']
    settings = {'ref': 'kokoro:am_adam@0.9'}
    resolved, job = generate.resolve_ref(project, settings)
    assert resolved['ref'] == job['out'] and job['settings']['speed'] == 0.9
    _make_wav(job['out'])
    assert generate.resolve_ref(project, settings) == (resolved, None)
    assert generate.resolve_ref(project, resolved) == (resolved, None)
    with pytest.raises(SystemExit, match='reference clip not found'):
        generate.resolve_ref(project, {'ref': 'missing.wav'})
    with pytest.raises(SystemExit, match='write kokoro'):
        generate.resolve_ref(project, {'ref': 'kokoro:bad'})


def test_mcp_setup_only_saves_connection_settings(collab_env, monkeypatch):
    from pathlib import Path

    from tts_takes import doctor

    project = collab_env['p1']
    path = Path(project.root) / '.mcp.json'
    existing = {'mcpServers': {'other': {'command': 'existing'}}}
    path.write_text(json.dumps(existing), encoding='utf8')
    monkeypatch.setenv('TTS_TAKES_YES', '1')
    monkeypatch.setenv('TTS_TAKES_API_KEY', 'fake-key')
    monkeypatch.setenv('HF_TOKEN', 'fake-hf')
    monkeypatch.setenv('HF_HOME', str(collab_env['tmp'] / 'şarkı'))
    monkeypatch.setenv('TTS_TAKES_KOKORO_DIR', str(collab_env['tmp'] / 'voices'))
    monkeypatch.delenv('TTS_DOCKER_CONTAINER', raising=False)
    doctor.connect_claude(project.config_path)
    servers = json.loads(path.read_text(encoding='utf8'))['mcpServers']
    assert servers['other'] == existing['mcpServers']['other']
    env = servers['tts-takes']['env']
    assert env == TestClient(create_app()).get('/api/agents/config').json()['env']
    assert env['HF_HOME'].endswith('şarkı') and env['TTS_TAKES_KOKORO_DIR'].endswith('voices')
    assert not {'TTS_TAKES_YES', 'TTS_TAKES_API_KEY', 'HF_TOKEN'}.intersection(env)
    if os.name != 'nt':
        assert path.stat().st_mode & 0o077 == 0
    for invalid in ('[', '[]', '{"mcpServers":false}'):
        path.write_text(invalid, encoding='utf8')
        with pytest.raises(SystemExit, match='unchanged'):
            doctor.connect_claude(project.config_path)
        assert path.read_text(encoding='utf8') == invalid


@pytest.mark.skipif(os.name == 'nt', reason='Creating symlinks requires privileges on Windows')
def test_mcp_setup_refuses_linked_config(collab_env):
    from pathlib import Path

    from tts_takes import doctor

    project = collab_env['p1']
    other = collab_env['tmp'] / 'shared.json'
    other.write_text('{}')
    (Path(project.root) / '.mcp.json').symlink_to(other)
    with pytest.raises(SystemExit, match='symbolic link'):
        doctor.connect_claude(project.config_path)
    assert other.read_text() == '{}'
