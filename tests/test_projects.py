"""The home page's project list (projects.py) and the studio serving every project (server.py)."""

import json
import os
import sys
import threading
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))
from tts_takes import projects  # noqa: E402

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


@pytest.fixture
def studio(home):
    from http.server import ThreadingHTTPServer

    from tts_takes.server import App, handler

    a = make(home / 'a', 'A')
    projects.add(a)
    srv = ThreadingHTTPServer(('127.0.0.1', 0), handler(App()))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{srv.server_address[1]}', a
    srv.shutdown()


def get(url, **headers):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers)) as r:
        return r.status, r.read()


def post(url, body, ctype='application/json'):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={'Content-Type': ctype}, method='POST')
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_studio_serves_every_project(studio, home):
    base, a = studio
    status, body = get(base + '/api/projects')
    data = json.loads(body)
    assert data['tts_takes'] and [p['title'] for p in data['projects']] == ['A']
    pid = projects.pid(a)
    assert b'<title>tts-takes</title>' in get(f'{base}/p/{pid}/')[1]
    state = json.loads(get(f'{base}/p/{pid}/api/state')[1])
    assert [l['id'] for l in state['lines']] == ['a', 'b']
    assert post(f'{base}/p/{pid}/api/pick', {'line': 'a', 'variant': 'k'})[0] == 200
    with pytest.raises(urllib.error.HTTPError):
        get(f'{base}/p/0000000000/api/state')
    b = make(home / 'b', 'B')
    assert post(base + '/api/projects/add', {'path': str(home / 'b')})[0] == 200
    assert json.loads(get(f'{base}/p/{projects.pid(b)}/api/state')[1])['title'] == 'B'
    assert post(base + '/api/projects/remove', {'id': pid})[0] == 200
    assert projects.load() == [b]


def test_studio_refuses_other_sites(studio):
    base, a = studio
    pid = projects.pid(a)
    status, body = post(f'{base}/p/{pid}/api/pick', {'line': 'a', 'variant': 'k'}, ctype='text/plain')
    assert status == 403  # a form on another site can send text/plain without asking first
    with pytest.raises(urllib.error.HTTPError) as e:
        get(base + '/api/projects', Host='evil.example')  # another name pointing at this computer
    assert e.value.code == 403
