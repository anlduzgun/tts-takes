"""Exercise a disposable Compose stack twice, before and after recreating the container."""

import argparse
import json
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path


def check(port, container, projects, verify, audio):
    info = json.loads(subprocess.check_output(['docker', 'inspect', container]))[0]
    host = info['HostConfig']
    assert not host['Privileged'] and 'ALL' in host['CapDrop']
    assert 'no-new-privileges:true' in host['SecurityOpt']
    assert info['NetworkSettings']['Ports']['8765/tcp'] == [{'HostIp': '127.0.0.1', 'HostPort': str(port)}]
    status = subprocess.check_output(['docker', 'exec', container, 'cat', '/proc/1/status'], text=True)
    fields = dict(line.split(':', 1) for line in status.splitlines() if ':' in line)
    assert int(fields['Uid'].split()[1]) != 0 and int(fields['CapEff'], 16) == 0 and int(fields['NoNewPrivs']) == 1
    base = f'http://127.0.0.1:{port}'
    title = 'Studio QA [01]'
    note = 'İstanbul · 音声 🎧'
    try:  # without the link the studio answers nothing but its health check
        urllib.request.urlopen(base + '/api/projects', timeout=10)
        raise AssertionError('the studio answered without its link')
    except urllib.error.HTTPError as e:
        assert e.code == 401
    logs = subprocess.run(['docker', 'logs', container], capture_output=True, text=True, check=True)
    token = re.findall(r'token=([A-Za-z0-9_-]{40,})', logs.stdout + logs.stderr)[-1]  # this start's link
    cookie = {'Cookie': f'tts_takes_{port}={token}'}

    def api(path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(base + '/api/' + path, data, {'Content-Type': 'application/json', **cookie})
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.load(response)

    with urllib.request.urlopen(urllib.request.Request(base, headers=cookie), timeout=10) as response:
        assert b'/assets/' in response.read()
    cmd = ['docker', 'exec', '-i', container, 'tts-takes', 'mcp']
    config = api('agents/config')
    assert [config['command'], *config['args']] == cmd
    if not verify:
        assert not api('projects')['projects'], 'Use a fresh test volume'
        assert not (projects / title).exists()
        api('projects/create', {'title': title, 'folder': '~/Documents/' + title, 'template': 'lab'})
    (project,) = api('projects')['projects']
    assert project['title'] == title and (projects / title / 'tts-takes.toml').is_file()
    pid = project['id']
    url = 'projects/' + pid
    nid = api(url)['notebooks'][0]['id']
    nb = url + '/notebooks/' + nid
    requests = [
        {'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18', 'clientInfo': {'name': 'codex'}}},
        {'method': 'notifications/initialized'},
    ]

    def call(tool, **kwargs):
        params = {'name': tool, 'arguments': {'project': pid, 'notebook': nid, **kwargs}}
        requests.append({'id': len(requests), 'method': 'tools/call', 'params': params})

    if not verify:
        call('add_notebook_cell', kind='markdown', markdown=note)
        if audio:
            call('add_notebook_cell', text='The notebook is ready.', targets=[{'engine': 'kokoro'}], run=True)
    call('read_notebook')
    stdin = ''.join(json.dumps(dict(item, jsonrpc='2.0'), ensure_ascii=False) + '\n' for item in requests)
    result = subprocess.run(cmd, input=stdin, encoding='utf-8', capture_output=True, timeout=120, check=True)
    replies = [json.loads(line)['result'] for line in result.stdout.splitlines()]
    assert len(replies) == len(requests) - 1
    assert not any(reply.get('isError') for reply in replies), replies
    cells = json.loads(replies[-1]['content'][0]['text'])['cells']
    assert cells[1]['markdown'] == note and cells[1]['by'] == 'codex'
    saved = api(nb)['notebook']['cells']
    assert saved[1]['markdown'] == note
    if audio:
        output = saved[2]['outputs'][0]
        assert output['dur'] > 0 and output['by'] == 'codex'
        wav = projects / title / 'takes' / output['file']
        assert wav.read_bytes()[:4] == b'RIFF'
        if not verify:
            api(nb + '/cells/' + saved[2]['id'] + '/promote', {'output_id': output['id']})
            assert api(url + '/export', {'apply_gain': True})['count'] == 1
        export = projects / title / 'takes' / 'export'
        assert (export / 'manifest.json').is_file() and any(export.glob('*.wav'))
        print('Kokoro and export OK', output['dur'])
    print('Studio, bind mount and MCP OK', 'after recreation' if verify else 'on first launch')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--container', required=True)
    parser.add_argument('--projects', required=True, type=Path)
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--audio', action='store_true', help='Requires an installed Kokoro engine and cached weights')
    check(**vars(parser.parse_args()))
