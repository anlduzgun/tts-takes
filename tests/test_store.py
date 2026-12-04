"""The store (store.py): the one place a project's state is read and written."""

import os
import pathlib
import re
import sys

import pytest

SRC = os.path.join(os.path.dirname(__file__), '..', 'src')
sys.path.insert(0, SRC)
from tts_takes.project import Project  # noqa: E402


@pytest.fixture
def project(tmp_path):
    (tmp_path / 'script.txt').write_text('[a] One.\n[b] Two.\n')
    (tmp_path / 'tts-takes.toml').write_text('[[takes]]\nname = "k"\nengine = "kokoro"\n')
    return Project(str(tmp_path / 'tts-takes.toml'))


def test_takes_picks_and_notes(project):
    s = project.store
    v0 = s.version()
    s.add_takes([('a', 'k', {'file': 'audio/a/k.wav', 'dur': 1.0, 'by': 'config'}), ('a', 'k~2', {'file': 'x', 'by': 'claude'})])
    assert sorted(s.takes_of('a')) == ['k', 'k~2'] and s.take('a', 'k~2')['by'] == 'claude'
    assert s.take('b', 'k') is None
    s.add_measurements({('a', 'k'): {'lufs': -20.0}, ('a', 'gone'): {'lufs': 0}})
    assert s.take('a', 'k')['lufs'] == -20.0 and 'gone' not in s.takes_of('a')
    s.pick('a', 'k~2')
    assert s.picks() == {'a': 'k~2'}
    s.pick('a', None)
    assert s.picks() == {}
    s.note('a', 'k', '  too fast  ')
    assert s.notes() == {'a/k': 'too fast'}
    s.note('a', 'k', '')
    assert s.notes() == {}
    assert s.version() != v0


def test_hidden(project):
    s = project.store
    s.pick('a', 'k')
    with pytest.raises(SystemExit, match='picked'):
        s.hide('a', 'k')
    s.hide('a', 'k~2')
    s.hide('a', 'k~3')
    assert s.hidden() == {'a': ['k~2', 'k~3']}
    s.hide('a', 'k~2', hidden=False)
    s.hide('a', 'k~3', hidden=False)
    assert s.hidden() == {}


def test_messages(project):
    s = project.store
    with pytest.raises(SystemExit, match='empty'):
        s.message('you', '  ')
    q = s.message('you', 'Line a sounds rushed', line='a')
    assert [m['id'] for m in s.messages(open_only=True)] == [q]
    r = s.message('claude', 'Try k~2', line='a', answers={q}, takes=['k~2'])
    assert s.messages(open_only=True) == [] and r == q + 1
    s.set_done([q], done=False)
    assert [m['id'] for m in s.messages(open_only=True)] == [q]


def test_nothing_else_touches_the_state_files():
    """Only store.py names the state files, so the storage can change in one place (design 2)."""
    names = re.compile(r"""['"](takes|picks|notes|hidden|messages)\.json['"]""")
    pkg = pathlib.Path(SRC) / 'tts_takes'
    offenders = [p.name for p in pkg.rglob('*.py') if p.name != 'store.py' and names.search(p.read_text(encoding='utf-8'))]
    assert offenders == []
