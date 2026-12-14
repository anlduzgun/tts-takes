"""Run with: python -m pytest tests   (or python tests/test_basics.py)"""

import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
from tts_takes.audio import gain_for, loudness, trim  # noqa: E402
from tts_takes.project import parse_script, spoken  # noqa: E402


def test_browser_waits_for_studio_ready(monkeypatch):
    import webbrowser

    from tts_takes import cli, server

    checks = iter([False, False, True])
    opened = []
    monkeypatch.setattr(server, 'running', lambda port: next(checks))
    monkeypatch.setattr(webbrowser, 'open', opened.append)
    monkeypatch.setattr(cli.time, 'sleep', lambda _: None)
    cli._open_when_ready(8765, 'http://localhost:8765/projects/demo')
    assert opened == ['http://localhost:8765/projects/demo']
    assert list(checks) == []
    cli._open_when_ready(8765, 'http://localhost:8765/', timeout=0)
    assert len(opened) == 1


def test_script():
    lines = parse_script('# c\n\n[open]  Hello [[there]].\n  Second line. | max 2.5\n[x] [[Lean]] first.\n')
    assert [l['id'] for l in lines] == ['open', '02', 'x']
    assert lines[1] == {'id': '02', 'text': 'Second line.', 'max': 2.5}
    assert lines[2]['text'] == '[[Lean]] first.'


def test_spoken():
    assert spoken('At [[300,000]] km.', {'300,000': 'three hundred thousand'}) == 'At three hundred thousand km.'


def test_loudness_of_a_sine():
    sr = 48000
    t = np.arange(sr * 3) / sr
    x = (0.5 * np.sin(2 * math.pi * 1000 * t)).astype(np.float32)
    # a full-scale 1 kHz sine reads -3.01 LUFS; at half amplitude, 6.02 dB lower
    assert abs(loudness(x, sr) - (-3.01 - 6.02)) < 0.1


def test_gain_respects_ceiling():
    assert gain_for({'lufs': -30.0, 'peak_db': -3.0}, -18.0) == round(10 ** (2 / 20), 3)


def test_trim():
    sr = 1000
    x = np.concatenate([np.zeros(500), np.ones(200) * 0.5, np.zeros(800)]).astype(np.float32)
    assert 200 < len(trim(x, sr)) < 400


def test_emphasis_span_and_pause():
    from tts_takes_engine.audio import emphasize, find_span, words_from_timings

    ph = 'jʊɹ fˈeɪs.'
    t = [(c, i * 0.1, (i + 1) * 0.1) for i, c in enumerate(ph)]
    words = words_from_timings(t)
    assert [w[0] for w in words] == ['jʊɹ', 'fˈeɪs.']
    gap, a, b = find_span(words, 'fˈeɪs')
    assert (round(gap, 1), round(a, 1), round(b, 1)) == (0.3, 0.4, 0.9)
    sr = 1000
    x = np.full(1000, 0.1, np.float32)
    y = emphasize(x, sr, gap, a, b, gain_db=6, pause_ms=200)
    assert len(y) == 1200 and abs(y[700] / 0.1 - 10 ** (6 / 20)) < 0.01


def test_mcp_handshake():
    import io
    import json

    from tts_takes import mcp

    lines = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}},
        {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
    ]
    stdin, stdout = sys.stdin, sys.stdout
    sys.stdin, sys.stdout = io.StringIO('\n'.join(json.dumps(l) for l in lines) + '\n'), io.StringIO()
    out = sys.stdout
    try:
        mcp.serve('unused.toml')
    finally:
        sys.stdin, sys.stdout = stdin, stdout
    replies = [json.loads(l) for l in out.getvalue().splitlines()]
    assert replies[0]['result']['serverInfo']['name'] == 'tts-takes'
    assert 'make_take' in [t['name'] for t in replies[1]['result']['tools']]


def _project(tmp):
    from tts_takes.project import Project

    (tmp / 'script.txt').write_text('[a] Hello [[there]].\nSecond line.\n')
    (tmp / 'tts-takes.toml').write_text('[[takes]]\nname = "k"\nengine = "kokoro"\nvoice = "am_adam"\n')
    return Project(str(tmp / 'tts-takes.toml'))


def test_notebook_messages(tmp_path):
    from tts_takes import messages

    p = _project(tmp_path)
    assert p.lines[0]['marks'] == ['there']
    q = messages.add(p, 'you', 'Line a sounds rushed', line='a')
    assert [m['id'] for m in messages.open_messages(p)] == [q]
    messages.add(p, 'claude', 'Try k~2', line='a', answers={q}, takes=['k~2'])
    assert messages.open_messages(p) == []
    assert messages.all_messages(p)[1]['takes'] == ['k~2'] and messages.all_messages(p)[1]['answers'] == [q]


def test_doctor_without_config(tmp_path):
    """`tts-takes doctor` where there is no tts-takes.toml must report, not crash (it used to pass None as the
    engine's Python to subprocess). The engines' Python is pinned to this one so the result does not depend on what
    is installed: an engine missing here is reported as a problem."""
    import contextlib
    import io

    from tts_takes.doctor import doctor

    env = {'TTS_TAKES_KOKORO_PYTHON': sys.executable, 'TTS_TAKES_CHATTERBOX_PYTHON': sys.executable}
    saved = {k: os.environ.get(k) for k in [*env, 'TTS_TAKES_CHATTERBOX_DIR']}
    os.environ.update(env)
    os.environ.pop('TTS_TAKES_CHATTERBOX_DIR', None)
    try:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            problems = doctor(str(tmp_path / 'tts-takes.toml'))
    finally:
        for k, v in saved.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    assert isinstance(problems, int)
    assert 'no config at' in out.getvalue() and '\nchatterbox' in out.getvalue()


if __name__ == '__main__':
    import pathlib
    import tempfile

    for k, f in list(globals().items()):
        if k.startswith('test_'):
            f(pathlib.Path(tempfile.mkdtemp())) if f.__code__.co_argcount else f()
            print('ok', k)
