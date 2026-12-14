"""How to connect an agent (Claude Code, Codex CLI, Gemini CLI, Antigravity, any MCP client) to the global tts-takes
MCP server: the command, ready-to-paste snippets per client, and what the agent can do there."""

import json
import os
import shlex

from fastapi import APIRouter

from .. import doctor, mcp, projects

router = APIRouter()

SERVER_NAME = 'tts-takes'


def _cli(command, args):
    return ' '.join(shlex.quote(x) for x in [command, *args])


def _env_flags(env):
    return ''.join(f' --env {shlex.quote(f"{k}={v}")}' for k, v in env.items())


def _codex_toml(command, args, env):
    cmd_json = json.dumps(command, ensure_ascii=False)
    args_json = json.dumps(args, ensure_ascii=False)
    text = f'[mcp_servers.{SERVER_NAME}]\ncommand = {cmd_json}\nargs = {args_json}'
    if env:
        lines = (f'{k} = {json.dumps(v, ensure_ascii=False)}' for k, v in env.items())
        text += f'\n\n[mcp_servers.{SERVER_NAME}.env]\n' + '\n'.join(lines)
    return text


def _mcp_json(command, args, env):
    """The `mcpServers` JSON most clients read, with the args kept on one line as the clients' own docs show them."""
    marker = '\x00args\x00'
    entry = {'command': command, 'args': marker}
    if env:
        entry['env'] = env
    text = json.dumps({'mcpServers': {SERVER_NAME: entry}}, indent=2, ensure_ascii=False)
    return text.replace(json.dumps(marker), json.dumps(args, ensure_ascii=False), 1)


def agents_config():
    container = os.environ.get('TTS_DOCKER_CONTAINER')
    if container:
        # The MCP client runs on the host. Use stdin without a TTY and inherit the studio's environment.
        command, args, env = 'docker', ['exec', '-i', container, 'tts-takes', 'mcp'], {}
    else:
        command, prefix = doctor.mcp_command()
        args = [*prefix, 'mcp']
        env = doctor.mcp_env()
    cli = _cli(command, args)
    try:
        count = len(projects.load())
    except SystemExit:
        count = 0
    return {
        'server_name': SERVER_NAME,
        'command': command,
        'args': args,
        'env': env,
        'snippets': {
            'claude_code_cli': f'claude mcp add --scope user{_env_flags(env)} {SERVER_NAME} -- {cli}',
            'codex_cli': f'codex mcp add {SERVER_NAME}{_env_flags(env)} -- {cli}',
            'codex_toml': _codex_toml(command, args, env),
            'mcp_json': _mcp_json(command, args, env),
        },
        'tools': [{'name': n, 'summary': s} for n, s in mcp.TOOL_SUMMARIES],
        'projects_count': count,
    }


@router.get('/api/agents/config')
def get_agents_config():
    return agents_config()
