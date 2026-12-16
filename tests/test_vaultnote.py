"""The project's note in your notes vault (vaultnote.py): where the files are, what is picked, kept up to date."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
from tts_takes.project import Project  # noqa: E402


@pytest.fixture
def project(tmp_path):
    root = tmp_path / 'film' / 'narration'
    root.mkdir(parents=True)
    (root / 'script.txt').write_text('[a] The Sun is warm on your [[face]].\n[b] Two | three.\n')
    (root / 'tts-takes.toml').write_text(
        'title = "Starlight"\nout = "../audio/vo-takes"\nvault_note = "../../vault/Starlight/Voice-over.md"\n'
        '[[takes]]\nname = "k"\nengine = "kokoro"\n'
    )
    note = tmp_path / 'vault' / 'Starlight' / 'Voice-over.md'
    return (lambda: Project(str(root / 'tts-takes.toml'))), note


def test_kept_up_to_date(project):
    make, note = project
    p = make()
    assert not note.exists()  # nothing happened yet
    p.store.add_takes([('a', 'k', {'engine': 'kokoro', 'source_text': 'x', 'line_text': 'The Sun is warm on your [[face]].'})])
    text = note.read_text()
    assert text.startswith('---\ncreated: ') and '\ntags: [tts-takes]\npicked: "0/2"\ntts-takes: ' in text
    assert '# Starlight' in text and '/film/audio/vo-takes` |' in text
    assert '| b | Two \\| three. | no takes yet |  |  |' in text
    p.store.pick('a', 'k')
    p.store.note('a', 'k', 'warm')
    text = note.read_text()
    assert 'picked: "1/2"' in text
    assert '| a | The Sun is warm on your **face**. | k | `audio/a/k.wav` | k: warm |' in text
    assert '## Recent changes\n- ' in text and 'a · you noted on k: "warm"' in text
    assert '.wav]]' not in text  # paths only: no audio goes into the vault


def test_your_writing_is_kept(project):
    make, note = project
    p = make()
    p.store.pick('a', 'k')
    text = note.read_text().replace('status: active', 'status: done\nproject: Starlight film') + '\n## Mine\nKeep this.\n'
    note.write_text(text)
    p.store.message('you', 'Line b please', line='b')
    out = note.read_text()
    assert 'status: done' in out and 'project: Starlight film' in out and '## Mine\nKeep this.' in out
    assert '## Waiting for Claude' in out and 'Line b please (line b)' in out
    assert out.count('<!-- tts-takes:summary') == 1


def test_without_vault_note_nothing_is_written(tmp_path):
    (tmp_path / 'script.txt').write_text('[a] One.\n')
    (tmp_path / 'tts-takes.toml').write_text('[[takes]]\nname = "k"\nengine = "kokoro"\n')
    p = Project(str(tmp_path / 'tts-takes.toml'))
    p.store.pick('a', 'k')
    assert p.write_vault_note() is None


def test_a_vault_that_cannot_be_written_does_not_stop_a_change(project, capsys):
    make, note = project
    note.parent.parent.mkdir(parents=True)
    note.parent.write_text('a file where the folder should be')
    p = make()
    p.store.pick('a', 'k')
    assert p.store.picks() == {'a': 'k'}
    assert 'could not write the vault note' in capsys.readouterr().err


def test_only_a_markdown_file_is_a_vault_note(tmp_path, capsys):
    from tts_takes import config_edit, vaultnote

    rc = tmp_path / 'zshrc'
    rc.write_text('export PATH=/usr/bin\n')
    (tmp_path / 'script.txt').write_text('[a] One.\n')
    (tmp_path / 'tts-takes.toml').write_text(f'vault_note = "{rc}"\n[[takes]]\nname = "k"\nengine = "kokoro"\n')
    p = Project(str(tmp_path / 'tts-takes.toml'))
    p.store.pick('a', 'k')  # a config edited by hand: the change goes through, that file is left alone
    assert p.store.picks() == {'a': 'k'}
    assert rc.read_text() == 'export PATH=/usr/bin\n'
    assert 'not a Markdown file' in capsys.readouterr().err

    # the studio and the API cannot name one either
    with pytest.raises(SystemExit, match='Markdown'):
        config_edit.update_project_settings(p, {'vault_note': str(rc)})
    with pytest.raises(SystemExit, match='Markdown'):
        config_edit.create_project_wizard(str(tmp_path / 'new'), 'New', vault_note='~/.ssh/authorized_keys')
    assert vaultnote.check(' ~/Notes/Voice-over.MD ') == '~/Notes/Voice-over.MD' and vaultnote.check('') == ''
