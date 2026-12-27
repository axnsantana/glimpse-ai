"""glimpse[mcp] on NiceGUI: serve the MCP endpoint on the app's own server, and pair agents with browsers.

A browser is told apart by NiceGUI's browser id, which needs ui.run(storage_secret=...). Then a pairing
follows the user across reloads and tabs, and the agent works on the tab used most recently. Without a
storage secret each tab pairs on its own.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from nicegui import app, background_tasks
from nicegui.client import Client
from starlette.routing import Route

from ...mcp_server import AgentHub, AgentServer

log = logging.getLogger('glimpse')

STATE_KEY = 'glimpse_agents'


class Agents:
    """The MCP server and its pairings for one NiceGUI app. Kept on app.state, never at module level."""

    def __init__(self, mode: str, path: str, allow_remote: bool) -> None:
        if not path.startswith('/'):
            raise ValueError(f'mcp_path must start with "/", got {path!r}.')
        if mode == 'dev' and allow_remote:
            raise ValueError('mcp="dev" needs no token, so it serves this computer only. '
                             'Use mcp=True with mcp_allow_remote=True.')
        self.mode, self.path, self.allow_remote = mode, path, allow_remote
        self.hub = AgentHub(mode=mode)
        self.server = AgentServer(self.hub, allow_remote=allow_remote)
        self.route = Route(path, endpoint=_Endpoint(self.server))
        self._stop: asyncio.Event | None = None
        self._task: asyncio.Task | None = None

    # The server's life follows the app's.

    def install(self) -> None:
        app.router.routes.insert(0, self.route)
        if app.is_started:
            self.start()
        else:
            app.on_startup(self.start)
        app.on_shutdown(self.stop)

    def start(self) -> None:
        if self._task is not None:
            return
        self._stop = asyncio.Event()
        self._task = background_tasks.create(self._run(self._stop), name='glimpse-mcp')

    async def _run(self, stop: asyncio.Event) -> None:
        # The SDK's session manager runs a task group, which must open and close in the same task.
        async with self.server.lifespan():
            await stop.wait()

    async def stop(self) -> None:
        if self._stop is not None:
            self._stop.set()
        task = self._task
        if task is not None:
            # NiceGUI may have cancelled it already, as it does with background tasks on shutdown.
            await asyncio.wait({task})
            if not task.cancelled() and task.exception() is not None:
                log.error('Glimpse MCP server did not stop cleanly', exc_info=task.exception())
        self._task = self._stop = None
        if self.route in app.router.routes:
            app.router.routes.remove(self.route)
        if getattr(app.state, STATE_KEY, None) is self:
            delattr(app.state, STATE_KEY)

    # Tabs, from the panel.

    def add_tab(self, panel: Any) -> None:
        self.hub.add_tab(browser_id(panel.client), panel)

    def remove_tab(self, panel: Any) -> None:
        self.hub.remove_tab(browser_id(panel.client), panel)

    def touch(self, panel: Any) -> None:
        self.hub.touch(browser_id(panel.client), panel)

    def paired(self, client: Client) -> bool:
        return self.hub.paired(browser_id(client))

    def disconnect(self, panel: Any) -> None:
        self.hub.unpair(browser_id(panel.client))

    def show_connect(self, panel: Any) -> None:
        """Pair this browser, and show how to connect an agent to it."""
        browser = browser_id(panel.client)
        self.touch(panel)
        token = self.hub.pair(browser) if self.mode == 'token' else None
        info = connect_info(endpoint_url(panel.client, self.path), token, per_tab=browser.startswith('client:'))
        say = panel.labels.say
        panel.run_method('showConnect', {**info, 'intro': say(info['intro']), 'notes': [say(note) for note in info['notes']],
                                         'snippets': [[say(name), text] for name, text in info['snippets']]})


class _Endpoint:
    """An ASGI app, so that Starlette passes the raw request through instead of calling it as a view."""

    def __init__(self, server: AgentServer) -> None:
        self.server = server

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        await self.server.asgi(scope, receive, send)


def setup(mode: str, path: str, allow_remote: bool) -> Agents:
    """The app's MCP server, made and mounted by the first attach(mcp=...)."""
    existing: Agents | None = getattr(app.state, STATE_KEY, None)
    if existing is not None:
        if (existing.mode, existing.path, existing.allow_remote) != (mode, path, allow_remote):
            raise ValueError('Every attach() in one app must pass the same mcp=, mcp_path= and mcp_allow_remote=.')
        return existing
    agents = Agents(mode, path, allow_remote)
    agents.install()
    setattr(app.state, STATE_KEY, agents)
    return agents


def browser_id(client: Client) -> str:
    """NiceGUI's id for the browser, or the client's own id when the app has no storage secret."""
    request = getattr(client, 'request', None)
    scope = getattr(request, 'scope', None) or {}
    if 'session' in scope:
        value = scope['session'].get('id')
        if isinstance(value, str) and value:
            return f'browser:{value}'
    return f'client:{client.id}'


def endpoint_url(client: Client, path: str) -> str:
    request = getattr(client, 'request', None)
    base = str(getattr(request, 'base_url', '') or 'http://127.0.0.1:8080/').rstrip('/')
    return base + path


def connect_info(url: str, token: str | None, *, per_tab: bool = False) -> dict[str, Any]:
    """What the Connect dialog shows: commands for common agents, with the token filled in."""
    header = ['--header', f'"Authorization: Bearer {token}"'] if token else []
    claude = ' '.join(['claude mcp add --transport http glimpse', url, *header])
    entry: dict[str, Any] = {'type': 'http', 'url': url}
    if token:
        entry['headers'] = {'Authorization': f'Bearer {token}'}
    notes = [
        'The agent sees this page as you do, and can use the actions this app allows. Changes beyond the view '
        'still ask you here first. What it reads goes to the agent\'s own model provider.',
    ]
    if token:
        notes.append('Keep the token private: it lets an agent on this computer use this browser\'s pages. '
                     'Disconnect ends it.')
        if per_tab:
            notes.append('This pairing is for this tab only, and ends when you reload it.')
    return {
        'intro': 'Paste one of these into your agent. It then works on the tab you used last.',
        'snippets': [['Claude Code', claude],
                     ['Claude Desktop, Cursor and other clients (JSON)', json.dumps({'glimpse': entry}, indent=2)]],
        'notes': notes,
        'paired': True,
        'can_disconnect': token is not None,
    }
