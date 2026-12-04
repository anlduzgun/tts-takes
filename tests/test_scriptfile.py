"""Editing the script from the page (scriptfile.py), and keeping the takes of a line's old text."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
from tts_takes.generate import keep_outdated  # noqa: E402
from tts_takes.project import Project  # noqa: E402
from tts_takes.scriptfile import change  # noqa: E402

SCRIPT = '# The film\n\nYou step outside.\n[sun] The Sun is warm.    | max 2.8\n\n# part two\nLight takes time.\n'


@pytest.fixture
def project(tmp_path):
    (tmp_path / 'script.txt').write_text(SCRIPT)
    (tmp_path / 'tts-takes.toml').write_text('[[takes]]\nname = "k"\nengine = "kokoro"\n')
    return lambda: Project(str(tmp_path / 'tts-takes.toml'))


def ids(p):
    return [(l['id'], l['text'], l['max']) for l in p().lines]


def test_edit_keeps_everything_else(project):
    change(project(), 'edit', line='sun', text='The  Sun is [[warm]]\non your face.')
    assert ids(project) == [
        ('01', 'You step outside.', None),
        ('sun', 'The Sun is [[warm]] on your face.', 2.8),
        ('03', 'Light takes time.', None),
    ]
    change(project(), 'edit', line='01', text='You walk outside.', max='3')
    text = open(project().script_path).read()
    assert text.startswith('# The film\n\nYou walk outside.    | max 3\n') and '# part two\n' in text
    change(project(), 'edit', line='01', text='You walk outside.', max='')
    assert ids(project)[0] == ('01', 'You walk outside.', None)


def test_add_delete_and_move_keep_ids(project):
    new = change(project(), 'add', after='01', text='The air is cold.')
    assert new == '01-2'
    assert [i for i, _, _ in ids(project)] == ['01', '01-2', 'sun', '03']  # "03" stays 03, not 04
    assert change(project(), 'add', text='The end.') == '04'
    change(project(), 'delete', line='sun')
    assert [i for i, _, _ in ids(project)] == ['01', '01-2', '03', '04']
    change(project(), 'move', line='04', by=-1)
    assert [i for i, _, _ in ids(project)] == ['01', '01-2', '04', '03']
    with pytest.raises(SystemExit, match='already first'):
        change(project(), 'move', line='01', by=-1)
    assert open(project().script_path).read().startswith('# The film\n\n[01] You step outside.\n')


def test_refuses_what_would_change_the_meaning(project):
    for bad, msg in (('', 'empty'), ('# x', 'comment'), ('[x] y', 'named'), ('Hello | max 3', 'max field')):
        with pytest.raises(SystemExit, match=msg):
            change(project(), 'edit', line='01', text=bad)
    with pytest.raises(SystemExit, match='already used'):
        change(project(), 'add', text='x', id='sun')
    with pytest.raises(SystemExit, match='no line'):
        change(project(), 'delete', line='nope')
    assert open(project().script_path).read() == SCRIPT  # nothing was written


def test_edit_script_false(project, tmp_path):
    (tmp_path / 'tts-takes.toml').write_text('edit_script = false\n[[takes]]\nname = "k"\nengine = "kokoro"\n')
    with pytest.raises(SystemExit, match='not edited here'):
        change(project(), 'edit', line='01', text='x')


def test_take_of_the_old_text_is_kept(project):
    p = project()
    s = p.store
    os.makedirs(p.file('audio', 'sun'))
    for name in ('k', 'k~2'):
        open(p.file('audio', 'sun', name + '.wav'), 'wb').close()
    s.add_takes(
        [
            ('sun', 'k', {'file': 'audio/sun/k.wav', 'text': 'The Sun is warm.', 'parent': None}),
            ('sun', 'k~2', {'file': 'audio/sun/k~2.wav', 'text': 'The Sun is hot.', 'parent': 'k'}),
        ]
    )
    s.pick('sun', 'k')
    s.note('sun', 'k', 'the one')
    assert keep_outdated(p, log=lambda m: None) == []  # same text: nothing to keep aside
    change(p, 'edit', line='sun', text='The Sun is warm on your face.')
    p = project()
    assert keep_outdated(p, log=lambda m: None) == [('sun', 'k~3')]
    s = p.store
    assert 'k' not in s.takes_of('sun') and s.take('sun', 'k~3')['was'] == 'k'
    assert s.take('sun', 'k~2')['parent'] == 'k~3'
    assert s.picks() == {'sun': 'k~3'} and s.notes() == {'sun/k~3': 'the one'}
    assert os.path.exists(p.file('audio', 'sun', 'k~3.wav')) and not os.path.exists(p.file('audio', 'sun', 'k.wav'))


def test_indent_of_a_line_without_id_is_kept(tmp_path):
    (tmp_path / 'script.txt').write_text('[a]  One.\n     Two.\n')
    (tmp_path / 'tts-takes.toml').write_text('[[takes]]\nname = "k"\nengine = "kokoro"\n')
    change(Project(str(tmp_path / 'tts-takes.toml')), 'edit', line='02', text='Two, again.')
    assert (tmp_path / 'script.txt').read_text() == '[a]  One.\n     Two, again.\n'


def test_outdated():
    from tts_takes.project import outdated

    line = {'id': 'a', 'text': 'New [[text]].', 'spoken': 'New text.'}
    assert outdated(line, {'line_text': 'Old.', 'source_text': 'New [[text]].', 'parent': 'k'})
    assert not outdated(line, {'line_text': 'New [[text]].', 'source_text': 'Something else.', 'parent': 'k'})
    assert outdated(line, {'source_text': 'Old.'})  # a take of the config made before line_text was recorded
    assert not outdated(line, {'source_text': 'Old.', 'parent': 'k'})  # a variant: its own text, cannot tell
    assert outdated(line, {'text': 'Old.'}) and not outdated(line, {'text': 'New text.'})


def test_script_changes_are_logged(project):
    change(project(), 'edit', line='sun', text='The Sun is hot.')
    change(project(), 'add', after='sun', text='Very hot.')
    change(project(), 'delete', line='sun-2')
    events = [(e['what'], e['op'], e['line'], e.get('text'), e.get('before')) for e in project().store.history()]
    assert events == [
        ('script', 'edit', 'sun', 'The Sun is hot.', 'The Sun is warm.'),
        ('script', 'add', 'sun-2', 'Very hot.', None),
        ('script', 'delete', 'sun-2', None, 'Very hot.'),
    ]
