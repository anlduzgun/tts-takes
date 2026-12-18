"""The home page's project list (projects.py) and Studio project navigation."""

import json
import os
import stat
import sys
import webbrowser

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
from tts_takes import cli, projects  # noqa: E402
from tts_takes.api import app as studio  # noqa: E402

CONFIG = '[[takes]]\nname = "k"\nengine = "kokoro"\n'


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('TTS_TAKES_HOME', str(tmp_path / 'home'))
    return tmp_path


def make(folder, title):
    folder.mkdir(parents=True)
    (folder / 'tts-takes.toml').write_text(f'title = "{title}"\n' + CONFIG)
    (folder / 'script.txt').write_text('[a] One.\n[b] Two.\n')
    return str(folder / 'tts-takes.toml')


def test_list_add_remove(home):
    a, b = make(home / 'a', 'A'), make(home / 'b', 'B')
    assert projects.load() == []
    assert projects.add(str(home / 'a')) == a  # a folder or its config
    projects.add(b)
    projects.add(a)
    assert projects.load() == [a, b]
    text = open(projects.list_file()).read()
    assert text.startswith('# Projects shown') and json.dumps(a) in text
    assert projects.find(projects.pid(b)) == b
    projects.remove(projects.pid(a))
    projects.remove(str(home / 'b'))  # by folder
    assert projects.load() == []
    with pytest.raises(SystemExit, match='not on the list'):
        projects.remove(b)
    with pytest.raises(SystemExit, match='no tts-takes project'):
        projects.add(str(home / 'nothing'))
    assert os.path.exists(a) and os.path.exists(b)  # files are never touched


def test_summary(home):
    from tts_takes.project import Project

    c = make(home / 'a', 'Film A')
    p = Project(c)
    p.store.add_takes([('a', 'k', {'file': 'audio/a/k.wav', 'text': 'One.', 'source_text': 'One.', 'line_text': 'One.'})])
    p.store.pick('a', 'k')
    p.store.message('you', 'Line b please', line='b')
    s = projects.summary(c)
    assert (s['title'], s['lines'], s['picked'], s['no_takes'], s['changed'], s['waiting_for_claude']) == (
        'Film A',
        2,
        1,
        1,
        0,
        1,
    )
    assert s['last_message']['text'] == 'Line b please' and s['folder'].endswith('a')
    (home / 'a' / 'script.txt').write_text('[a] One, changed.\n[b] Two.\n')
    assert projects.summary(c)['changed'] == 1
    gone = projects.summary(str(home / 'gone' / 'tts-takes.toml'))
    assert 'not found' in gone['error']


def test_create(home):
    c, _ = projects.create(str(home / 'new'), 'My "video"', log=lambda m: None)
    assert projects.load() == [c]
    assert 'title = "My \\"video\\""' in open(c).read()
    assert os.path.exists(home / 'new' / 'script.txt')


def test_studio_serves_every_project(home):
    a = make(home / 'a', 'A')
    projects.add(a)
    pid = projects.pid(a)
    with TestClient(studio.create_app(watch_external=False)) as client:
        data = client.get('/api/projects').json()
        assert data['tts_takes'] and [p['title'] for p in data['projects']] == ['A']
        address = f'/api/projects/{pid}'
        assert [line['id'] for line in client.get(address).json()['lines']] == ['a', 'b']
        assert client.post(address + '/pick', json={'line': 'a', 'variant': 'k'}).is_success
        assert client.get(address).json()['picks'] == {'a': 'k'}
        assert client.get('/api/projects/0000000000').status_code == 404

        b = make(home / 'b', 'B')
        assert client.post('/api/projects/open', json={'path': str(home / 'b')}).json()['id'] == projects.pid(b)
        assert client.get(f'/api/projects/{projects.pid(b)}').json()['title'] == 'B'
        assert client.delete(address).is_success
        assert projects.load() == [b] and os.path.exists(a)


def test_studio_refuses_other_sites(home):
    pid = projects.pid(projects.add(make(home / 'a', 'A')))
    with TestClient(studio.create_app(watch_external=False)) as client:
        address = f'/api/projects/{pid}'
        payload = {'line': 'a', 'variant': 'k'}
        assert client.post(address + '/pick', json=payload, headers={'Origin': 'https://evil.example'}).status_code == 403
        assert client.post(address + '/pick', content=json.dumps(payload), headers={'Content-Type': 'text/plain'}).is_client_error
        assert client.get(address).json()['picks'] == {}
        assert client.get('/api/projects', headers={'Host': 'evil.example'}).status_code == 403


def test_old_bookmarks_open_the_same_project_in_studio(home):
    pid = projects.pid(projects.add(make(home / 'a', 'A')))
    with TestClient(studio.create_app(watch_external=False)) as client:
        for old_path in (f'/p/{pid}', f'/p/{pid}/'):
            redirect = client.get(old_path, follow_redirects=False)
            assert redirect.status_code == 308 and redirect.headers['location'] == f'/projects/{pid}'
            assert client.get(redirect.headers['location']).is_success
        assert client.get('/p/invalid/').status_code == 404


@pytest.mark.parametrize('flags', [[], ['--legacy']])
def test_listen_starts_only_studio_and_reuses_it(home, monkeypatch, flags):
    from tts_takes.api import access

    monkeypatch.setenv('TTS_TAKES_RUN', str(home / 'run'))
    config = make(home / 'a', 'A')
    starts, opened = [], []

    def serve(path, port):
        starts.append((path, port))
        access.save_token(port, 'the-token')  # as serve_studio does, for the next `listen` to find

    monkeypatch.setattr(studio, 'serve_studio', serve)
    monkeypatch.setattr(webbrowser, 'open', opened.append)
    monkeypatch.setattr(cli, '_studio_running', lambda port: bool(starts))
    args = ['listen', config, '--port', '8943', *flags]
    cli.main([*args, '--no-browser'])
    assert starts == [(config, 8943)] and not opened
    cli.main(args)  # already running: opened again, signed in, on the project
    pid = projects.pid(config)
    assert len(starts) == 1 and opened == [f'http://localhost:8943/api/session?token=the-token&next=%2Fprojects%2F{pid}']
    assert stat.S_IMODE(os.stat(access.token_file(8943)).st_mode) == 0o600
    os.remove(access.token_file(8943))  # a studio this account did not start: no link to open, and no second one
    with pytest.raises(SystemExit, match='not one this account started'):
        cli.main(args)
    assert len(starts) == 1


def test_studio_probe_recognizes_only_studio(monkeypatch):
    import io
    import urllib.request

    def probe(url, timeout):
        assert url == 'http://127.0.0.1:8943/healthz' and timeout > 0
        return io.BytesIO(next(replies))

    replies = iter([b'not JSON', b'[]', b'{"tts_takes":false}', b'{"tts_takes":true}'])
    monkeypatch.setattr(urllib.request, 'urlopen', probe)
    assert [cli._studio_running(8943) for _ in range(4)] == [False, False, False, True]
