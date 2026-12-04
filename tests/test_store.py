"""The store (store.py): the one place a project's state is read and written."""

import json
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


def test_a_json_next_to_every_take_and_a_log(project):
    s = project.store
    s.add_takes([('a', 'k', {'engine': 'kokoro', 'seed': 7, 'outline': [0.1, 0.25, 0.0], 'by': 'config'})])
    info = pathlib.Path(project.file('audio', 'a', 'k.json'))
    text = info.read_text()
    assert '"outline": [0.1, 0.25, 0.0]' in text and '"engine": "kokoro"' in text  # readable: one key per line
    assert 'file' not in json.loads(text) and s.take('a', 'k')['file'] == 'audio/a/k.wav'
    s.pick('a', 'k')
    s.pick('a', 'k')  # no change, no event
    s.note('a', 'k', 'warm')
    s.message('you', 'Line a?', line='a')
    s.pick('a', None)
    events = [(e['who'], e['what'], e.get('take')) for e in s.history()]
    assert events == [
        ('config', 'take', 'k'),
        ('you', 'pick', 'k'),
        ('you', 'note', 'k'),
        ('you', 'message', None),
        ('you', 'unpick', None),
    ]
    assert s.history('b') == [] and s.history()[-1]['before'] == 'k'
    with open(project.file('log.jsonl'), 'a') as f:
        f.write('{"cut short')  # a crash mid-line does not spoil the rest
    assert len(s.history()) == 5


def test_rename_moves_the_take_and_its_json(project):
    s = project.store
    os.makedirs(project.file('audio', 'a'))
    open(project.file('audio', 'a', 'k.wav'), 'wb').close()
    s.add_takes([('a', 'k', {'by': 'config'}), ('a', 'k~2', {'by': 'you', 'parent': 'k'})])
    s.rename_take('a', 'k', 'k~3', why='text changed')
    assert sorted(s.takes_of('a')) == ['k~2', 'k~3'] and s.take('a', 'k~3')['was'] == 'k'
    assert s.take('a', 'k~2')['parent'] == 'k~3'
    assert os.path.exists(project.file('audio', 'a', 'k~3.wav')) and not os.path.exists(project.file('audio', 'a', 'k.json'))
    assert s.history()[-1] == {**s.history()[-1], 'what': 'rename', 'take': 'k~3', 'was': 'k', 'why': 'text changed'}


def test_takes_json_from_before_is_split_once(project):
    os.makedirs(project.out)
    old = {'a': {'k': {'file': 'audio/a/k.wav', 'engine': 'kokoro', 'dur': 1.2}}, 'b': {'k~2': {'file': 'x', 'parent': 'k'}}}
    with open(project.file('takes.json'), 'w') as f:
        json.dump(old, f)
    s = project.store
    assert s.take('b', 'k~2')['parent'] == 'k' and s.takes()['a']['k']['dur'] == 1.2
    assert not os.path.exists(project.file('takes.json'))
    assert json.load(open(project.file('.tts-takes', 'old', 'takes.json'))) == old  # kept, not deleted
    assert [e['what'] for e in s.history()] == ['convert'] and s.history()[0]['count'] == 2


def test_messages_live_in_the_log(project):
    os.makedirs(project.out)
    old = [
        {
            'id': 1,
            'from': 'you',
            'text': 'Too fast',
            'line': 'a',
            'variant': 'k',
            'takes': [],
            'answers': [],
            'time': '2026-12-01 10:00:00',
            'done': True,
        },
        {
            'id': 2,
            'from': 'claude',
            'text': 'Try k~2',
            'line': 'a',
            'variant': None,
            'takes': ['k~2'],
            'answers': [1],
            'time': '2026-12-01 10:05:00',
            'done': True,
        },
        {
            'id': 3,
            'from': 'you',
            'text': 'Line b?',
            'line': 'b',
            'variant': None,
            'takes': [],
            'answers': [],
            'time': '2026-12-01 11:00:00',
            'done': False,
        },
    ]
    with open(project.file('messages.json'), 'w') as f:
        json.dump(old, f)
    s = project.store
    msgs = s.messages()
    assert [(m['id'], m['from'], m['done'], m['time']) for m in msgs] == [
        (1, 'you', True, '2026-12-01 10:00:00'),
        (2, 'claude', True, '2026-12-01 10:05:00'),
        (3, 'you', False, '2026-12-01 11:00:00'),
    ]
    assert msgs[1]['takes'] == ['k~2'] and msgs[1]['answers'] == [1]
    assert os.path.exists(project.file('.tts-takes', 'old', 'messages.json'))
    assert s.message('claude', 'Done', line='b', answers={3}) == 4 and s.messages(open_only=True) == []


def test_migrate_command(project, capsys, monkeypatch, tmp_path):
    from tts_takes import cli

    monkeypatch.setenv('TTS_TAKES_HOME', str(tmp_path / 'home'))  # the project list goes there, not into yours

    os.makedirs(project.out)
    with open(project.file('picks.json'), 'w') as f:
        json.dump({'a': 'k'}, f)
    cli.main(['migrate', project.config_path, '--check'])
    assert 'would convert' in capsys.readouterr().out and os.path.exists(project.file('picks.json'))
    cli.main(['migrate', project.config_path])
    assert 'converted' in capsys.readouterr().out and not os.path.exists(project.file('picks.json'))
    cli.main(['migrate', project.config_path])
    assert 'up to date' in capsys.readouterr().out
