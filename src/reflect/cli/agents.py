"""Explicit local enrollment, review and troubleshooting."""
import asyncio
import os
import shutil
import sys
import tomllib
from pathlib import Path

import click

from reflect.background_agents import AGENTS
from reflect.cli.backend import request
from reflect.cli.common import echo_json
from reflect.cli.history import scope_options, send


@click.group()
def agents():
    """Manage opt-in background agents for an exact History workspace."""


@agents.command()
@scope_options
def status(db_path, workspace):
    """Show current decisions and reported use by agent."""
    echo_json(send(db_path, workspace, 'agents/status'))


@agents.command()
@scope_options
def recent(db_path, workspace):
    """Inspect the latest 20 review tasks and their evidence gaps."""
    echo_json(send(db_path, workspace, 'agents/recent'))


@agents.command()
@scope_options
@click.option('--enable/--disable', required=True, default=None)
@click.argument('name', type=click.Choice(tuple(AGENTS)))
def configure(db_path, workspace, enable, name):
    echo_json(request(db_path, 'POST', '/api/history/agents/configure', history_only=True,
                      params={'enabled': enable}, body={'workspace': str(workspace.resolve()), 'name': name}))


@agents.command()
@scope_options
@click.argument('session_id')
@click.option('--revision', required=True)
@click.option('--ordinal', type=int, required=True)
@click.option('--name', default='review', type=click.Choice(tuple(AGENTS)))
@click.option('--target', required=True)
@click.option('--days', default=30)
@click.option('--summary', prompt='Reviewed summary', required=True)
def review(db_path, workspace, **fields):
    """Approve one decision for group/repository, replacing its previous decision."""
    echo_json(send(db_path, workspace, 'agents/review', method='POST', **fields))


@agents.command()
@scope_options
@click.argument('session_id')
def session(db_path, workspace, session_id):
    """Inspect one published session by its canonical ID."""
    echo_json(send(db_path, workspace, 'agents/session', session_id=session_id))


def client_commands(workspace):
    """Check command resolution without running commands from user or project files."""
    from reflect.agent_capabilities import mcp_agent_capabilities
    from reflect.mcp_clients import get_mcp_client_configurator
    from reflect.utils import _json_loads

    paths = {'cursor_project': workspace / '.cursor/mcp.json'}
    for agent in mcp_agent_capabilities():
        if agent.agent_hooks:
            paths[agent.key] = get_mcp_client_configurator(agent.mcp.agent_name).config_path(agent.home())
    result = {}
    for key, path in paths.items():
        try:
            raw = path.read_text()
            config = tomllib.loads(raw).get('mcp_servers', {}) if path.suffix == '.toml' else _json_loads(raw).get('mcpServers', {})
            command = config.get('reflect', {}).get('command')
            if not command:
                result[key] = 'not configured'
            elif Path(command).name != 'reflect-mcp':
                result[key] = 'custom command, untested'
            else:
                result[key] = 'resolved' if shutil.which(command) else 'executable missing'
        except FileNotFoundError:
            result[key] = 'not configured'
        except (ValueError, OSError, AttributeError, TypeError):
            result[key] = 'unreadable configuration'
    return result


async def probe(db_path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=['-P', '-m', 'reflect.mcp'],
        env={'REFLECT_HOME': str(Path(os.environ.get('REFLECT_HOME', '~/.reflect')).expanduser()),
             'PYTHONPATH': str(Path(__file__).resolve().parents[2]), 'REFLECT_DB_PATH': str(db_path.resolve())})
    with open(os.devnull, 'w') as logs:
        async with stdio_client(params, errlog=logs) as (rx, tx), ClientSession(rx, tx) as client:
            await client.initialize()
            names = {tool.name for tool in (await client.list_tools()).tools}
            result = await client.call_tool('reflect_health', {})
            if result.isError:
                raise RuntimeError('MCP health call failed')
            return {**result.structuredContent, 'tools': sorted(names), 'scope': 'fresh stdio process'}


@click.command('mcp')
@scope_options
def doctor_mcp(db_path, workspace):
    """Probe the current installation without starting the report server."""
    async def run():
        return await asyncio.wait_for(probe(db_path), timeout=10)

    try:
        result = asyncio.run(run())
    except Exception as exc:
        raise click.ClickException(f'Fresh MCP probe failed ({type(exc).__name__}). Check the installation and backend.') from exc
    result['client_commands'] = client_commands(workspace)
    echo_json(result)
    if result['backend'] != 'ready':
        raise click.ClickException('Check reflect server status and restart the matching backend.')
    if not result['background_agents']:
        raise click.ClickException('This backend predates the Review Agent. Restart it from the updated installation.')
