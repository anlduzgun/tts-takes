"""A note per line (linenotes.py, store.py): picks, notes and hidden takes live in lines/<id>.md, which people edit too."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
from tts_takes.linenotes import LineNote  # noqa: E402
from tts_takes.project import Project  # noqa: E402


@pytest.fixture
def project(tmp_path):
    (tmp_path / 'script.txt').write_text('[a] The Sun is warm on your [[face]].   | max 2.8\n[b] Two.\n')
    (tmp_path / 'tts-takes.toml').write_text('[[takes]]\nname = "k"\nengine = "kokoro"\n')
    return lambda: Project(str(tmp_path / 'tts-takes.toml'))


def read(p, line):
    return open(os.path.join(p.lines_dir, line + '.md'), encoding='utf-8').read()


def write(p, line, text):
    with open(os.path.join(p.lines_dir, line + '.md'), 'w', encoding='utf-8') as f:
        f.write(text)


def test_a_note_for_every_line(project):
    p = project()
    p.store.add_takes([('a', 'k', {'engine': 'kokoro', 'dur': 1.5, 'lufs': -20.1, 'by': 'config', 'source_text': 'x'})])
    text = read(p, 'a')
    assert text.startswith('---\nline: a\nstatus: draft\npick:\nmax: 2.8\ntags: [tts-takes]\n---\n')
    assert '> The Sun is warm on your **face**.' in text  # [[face]] would be a link in Obsidian
    assert '|  | k | kokoro | 1.50 s | -20.1 | config | old text | ![[../takes/audio/a/k.wav]] |' in text
    assert '- ' in text.split('## History')[1] and 'config made k' in text
    assert os.path.exists(os.path.join(p.lines_dir, 'b.md'))


def test_picks_notes_hidden_round_trip(project):
    s = project().store
    s.pick('a', 'k')
    s.note('a', 'k', 'warm,\n  slow')
    s.hide('a', 'k~2')
    assert s.picks() == {'a': 'k'} and s.notes() == {'a/k': 'warm, slow'} and s.hidden() == {'a': ['k~2']}
    n = LineNote(read(project(), 'a'))
    assert (n.get('status'), n.get('pick'), n.get('hidden')) == ('picked', 'k', ['k~2'])
    assert '## Notes\n- k: warm, slow\n' in read(project(), 'a')
    assert 'you picked k (before: none)' in read(project(), 'a')
    s.pick('a', None)
    s.hide('a', 'k~2', hidden=False)
    s.note('a', 'k', '')
    assert (s.picks(), s.notes(), s.hidden()) == ({}, {}, {})
    assert LineNote(read(project(), 'a')).get('status') == 'draft'


def test_what_you_write_is_kept(project):
    p = project()
    p.store.pick('a', 'k')
    text = read(p, 'a')
    text = text.replace('tags: [tts-takes]', 'tags: [tts-takes, film]\nmood: calm')
    text = text.replace('## Notes\n', '## Notes\nA free sentence about the line.\n- k: my own note\n')
    text += '\n## My section\nKeep this.\n'
    write(p, 'a', text)
    s = project().store
    assert s.notes() == {'a/k': 'my own note'}
    s.note('a', 'k~2', 'another')
    s.pick('a', 'k~2')
    s.refresh()
    out = read(p, 'a')
    for kept in (
        'tags: [tts-takes, film]',
        'mood: calm',
        'A free sentence about the line.',
        '- k: my own note',
        '## My section\nKeep this.',
    ):
        assert kept in out
    assert out.count('<!-- tts-takes:takes') == 1 and 'pick: k~2' in out


def test_a_pick_made_in_obsidian_is_seen(project):
    p = project()
    p.store.pick('a', 'k')
    v = p.store.version()
    # Obsidian's properties panel writes plain values and lists of "- item" lines
    write(p, 'a', read(p, 'a').replace('pick: k', 'pick: k~2').replace('status: picked', 'status: locked\nhidden:\n  - k~3'))
    s = project().store
    assert s.picks() == {'a': 'k~2'} and s.hidden() == {'a': ['k~3']}
    pick, hide = s.history()[-2:]
    assert (pick['who'], pick['what'], pick['take'], pick['before'], pick['how']) == ('you', 'pick', 'k~2', 'k', 'in the note')
    assert (hide['what'], hide['take'], hide['how']) == ('hide', 'k~3', 'in the note')
    assert '| ✓ | **k~2** |' not in read(p, 'a') and 'you picked k~2 (before: k, in the note)' in read(p, 'a')
    s.picks()
    assert len(s.history()) == 3  # noticed once
    assert s.version() != v
    s.pick('a', 'k')
    assert LineNote(read(p, 'a')).get('status') == 'locked'  # a status you set is kept


def test_old_state_files_become_notes(project, tmp_path):
    p = project()
    os.makedirs(p.out)
    for name, data in (
        ('picks.json', {'a': 'k'}),
        ('notes.json', {'a/k': 'warm', 'gone/k': 'x'}),
        ('hidden.json', {'b': ['k~2']}),
    ):
        with open(p.file(name), 'w') as f:
            json.dump(data, f)
    s = project().store
    assert s.picks() == {'a': 'k'} and s.notes() == {'a/k': 'warm', 'gone/k': 'x'} and s.hidden() == {'b': ['k~2']}
    assert sorted(os.listdir(p.file('.tts-takes', 'old'))) == ['hidden.json', 'notes.json', 'picks.json']
    assert 'not in the script any more' in read(p, 'gone')
    events = [(e['what'], e.get('line'), e.get('how')) for e in s.history()]
    assert events == [
        ('pick', 'a', 'from picks.json'),
        ('note', 'a', 'from notes.json'),
        ('hide', 'b', 'from hidden.json'),
        ('note', 'gone', 'from notes.json'),
        ('convert', None, None),
    ]
    assert s.picks() == {'a': 'k'} and len(project().store.history()) == 5  # converted values are not hand edits


def test_script_edit_updates_the_note(project):
    from tts_takes.scriptfile import change

    project().store.refresh()
    change(project(), 'edit', line='b', text='Two, changed.')
    assert '> Two, changed.' in read(project(), 'b')
    assert 'you changed the text: "Two." → "Two, changed."' in read(project(), 'b')


def test_notes_and_hidden_edited_by_hand_are_logged(project):
    p = project()
    p.store.note('a', 'k', 'warm')
    write(p, 'a', read(p, 'a').replace('- k: warm', '- k: warmer\n- k~2: new one').replace('pick:', 'pick:\nhidden: [k~3]'))
    s = project().store
    assert s.notes() == {'a/k': 'warmer', 'a/k~2': 'new one'}
    got = [(e['what'], e.get('take'), e.get('text'), e.get('how')) for e in s.history()[1:]]
    assert got == [
        ('note', 'k', 'warmer', 'in the note'),
        ('note', 'k~2', 'new one', 'in the note'),
        ('hide', 'k~3', None, 'in the note'),
    ]
    assert 'you hid k~3 (in the note)' in read(p, 'a')


def test_audio_links_are_relative_to_the_note(tmp_path):
    """Obsidian resolves `../` links from the note's folder, so the audio plays whichever folder is the vault, and also
    when the takes live outside the project (science-film: out = "../audio/vo-takes")."""
    root = tmp_path / 'film' / 'narration'
    root.mkdir(parents=True)
    (root / 'script.txt').write_text('[a] One.\n')
    (root / 'tts-takes.toml').write_text('out = "../audio/vo-takes"\n[[takes]]\nname = "k"\nengine = "kokoro"\n')
    p = Project(str(root / 'tts-takes.toml'))
    p.store.add_takes([('a', 'k', {'engine': 'kokoro', 'source_text': 'One.', 'line_text': 'One.'})])
    assert '![[../../audio/vo-takes/audio/a/k.wav]]' in read(p, 'a')
    assert p.store.refresh() == []  # nothing to change, nothing written
