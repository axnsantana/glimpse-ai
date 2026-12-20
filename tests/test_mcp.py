"""glimpse[mcp]: outside agents use one paired tab through MCP, with the panel's tools and approval cards."""

from __future__ import annotations

import asyncio
import contextlib
import sys
from typing import Literal

import pytest
from nicegui import core, ui
from nicegui.testing import User

import glimpse
from glimpse.adapters.nicegui.mcp import browser_id, connect_info
from glimpse.mcp_server import INSTALL_MESSAGE, NO_TAB, AgentHub, bearer_token, is_loopback
from glimpse.tools import ToolInputError

from .helpers import panel_of

pytest.importorskip('mcp')
import httpx2 as http  # The MCP client needs httpx2, whatever NiceGUI uses.
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

BASE = 'http://127.0.0.1'


@contextlib.asynccontextmanager
async def agent(token: str | None, *, client_host: str = '127.0.0.1'):
    """An MCP client, as Claude Code would connect, talking to the app in this process."""
    headers = {'Authorization': f'Bearer {token}'} if token else {}
    transport = http.ASGITransport(core.app, client=(client_host, 5000))
    async with http.AsyncClient(transport=transport, base_url=BASE, headers=headers, timeout=30) as raw, \
            Client(streamable_http_client(BASE + '/_glimpse/mcp', http_client=raw)) as client:
        yield client


async def post(token: str | None = None, *, client_host: str = '127.0.0.1', extra: dict | None = None):
    """A bare request, to check what is refused before MCP starts."""
    headers = {'Authorization': f'Bearer {token}'} if token else {}
    headers.update(extra or {})
    transport = http.ASGITransport(core.app, client=(client_host, 5000))
    async with http.AsyncClient(transport=transport, base_url=BASE) as raw:
        return await raw.post('/_glimpse/mcp', json={}, headers={**headers, 'accept': 'application/json'})


def connect(user: User) -> str:
    """Press Connect an agent, and return the token the dialog shows."""
    panel = panel_of(user)
    panel.agents.show_connect(panel)
    return panel.agents.hub.pair(browser_id(panel.client))


def text_of(result) -> str:
    return '\n'.join(part.text for part in result.content if part.type == 'text')


async def until(condition) -> None:
    async def poll() -> None:
        while not condition():  # noqa: ASYNC110
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), 5)


@glimpse.action
def approve(order: Literal['A-1', 'A-2']) -> str:
    """Approve one order."""
    APPROVED.append(order)
    return f'Approved {order}'


APPROVED: list[str] = []


def dashboard(**options) -> None:
    @ui.page('/')
    def page():
        ui.label('Revenue is 42')
        glimpse.attach(**{'engine': 'offline', 'mcp': True, **options})


@pytest.fixture(autouse=True)
def clear_approved():
    APPROVED.clear()


# Pairing.


async def test_an_agent_reads_the_paired_tab_and_the_panel_shows_it(user: User):
    dashboard()
    await user.open('/')
    token = connect(user)
    async with agent(token) as client:
        result = await client.call_tool('get_page', {})
    assert not result.is_error
    assert 'Revenue is 42' in text_of(result) and '<page_state>' in text_of(result)
    turn = panel_of(user).session.turns[-1]
    assert turn.agent and turn.view()['agent'] is True
    assert 'Read the page' in turn.text
    assert panel_of(user).session.history == []  # The panel's own conversation is untouched.


async def test_no_token_or_a_wrong_one_is_refused(user: User):
    dashboard()
    await user.open('/')
    connect(user)
    assert (await post()).status_code == 401
    assert (await post('glimpse_wrong')).status_code == 401
    assert (await post(None)).headers['www-authenticate'] == 'Bearer'


async def test_other_computers_are_refused_by_default(user: User):
    dashboard()
    await user.open('/')
    token = connect(user)
    response = await post(token, client_host='192.168.1.20')
    assert response.status_code == 403
    assert 'mcp_allow_remote' in response.json()['error']


@pytest.mark.parametrize('header', ['X-Forwarded-For', 'X-Real-IP', 'Forwarded', 'Via', 'X-Forwarded-Host'])
async def test_requests_through_a_reverse_proxy_are_refused_by_default(user: User, header):
    """#14: a proxy on this computer connects from loopback, so its headers give it away."""
    dashboard(mcp='dev')
    await user.open('/')
    response = await post(client_host='127.0.0.1', extra={header: '203.0.113.9'})
    assert response.status_code == 403 and 'proxy' in response.json()['error']


async def test_disconnect_ends_the_pairing(user: User):
    dashboard()
    await user.open('/')
    token = connect(user)
    panel = panel_of(user)
    panel.agents.disconnect(panel)
    assert (await post(token)).status_code == 401
    assert connect(user) != token  # Connecting again makes a new token.


async def test_dev_mode_needs_no_token_and_serves_the_latest_tab(user: User):
    dashboard(mcp='dev')
    await user.open('/')
    async with agent(None) as client:
        result = await client.call_tool('get_page', {})
    assert 'Revenue is 42' in text_of(result)


async def test_dev_mode_never_serves_other_computers():
    with pytest.raises(ValueError, match='this computer only'):
        from glimpse.adapters.nicegui.mcp import Agents

        Agents('dev', '/_glimpse/mcp', allow_remote=True)


async def test_every_attach_must_agree_on_the_server(user: User):
    @ui.page('/')
    def page():
        glimpse.attach(engine='offline', mcp=True)

    @ui.page('/other')
    def other():
        try:
            glimpse.attach(engine='offline', mcp=True, mcp_path='/elsewhere')
        except ValueError as error:
            ui.label(str(error))

    await user.open('/')
    await user.open('/other')
    await user.should_see('same mcp=')


# Tools.


async def test_tools_carry_hints_from_their_level(user: User):
    dashboard(actions=[approve])
    await user.open('/')
    async with agent(connect(user)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert {'get_page', 'get_rows', 'get_element', 'approve', 'undo_last_action'} <= set(tools)
    assert tools['get_rows'].annotations.read_only_hint is True
    assert tools['approve'].annotations.read_only_hint is False
    assert tools['approve'].annotations.destructive_hint is False
    assert tools['approve'].input_schema['properties']['order']['enum'] == ['A-1', 'A-2']


async def test_read_tools_work_on_the_latest_snapshot(user: User):
    dashboard()
    await user.open('/')
    async with agent(connect(user)) as client:
        page = text_of(await client.call_tool('get_page', {}))
        element_id = page.split('[')[1].split(']')[0]
        result = await client.call_tool('get_element', {'element_id': element_id})
        missing = await client.call_tool('get_element', {'element_id': 'nothing-1'})
    assert 'Revenue is 42' in text_of(result)
    assert missing.is_error and 'not on this page' in text_of(missing)


async def test_an_action_waits_for_the_user_in_the_browser(user: User):
    dashboard(actions=[approve])
    await user.open('/')
    session = panel_of(user).session
    async with agent(connect(user)) as client:
        call = asyncio.create_task(client.call_tool('approve', {'order': 'A-2'}))
        await until(lambda: session.turns and session.turns[-1].approval is not None)
        assert APPROVED == []
        card = session.turns[-1].approval
        assert card['arguments'] == [['order', 'A-2']]
        assert session.resolve_approval(card['id'], True)
        result = await call
    assert APPROVED == ['A-2']
    assert text_of(result).startswith('Approved A-2')
    assert [(record.name, record.status, record.confirmed) for record in session.turns[-1].actions] == \
        [('approve', 'done', True)]


async def test_a_declined_action_does_not_run(user: User):
    dashboard(actions=[approve])
    await user.open('/')
    session = panel_of(user).session
    async with agent(connect(user)) as client:
        call = asyncio.create_task(client.call_tool('approve', {'order': 'A-1'}))
        await until(lambda: session.turns and session.turns[-1].approval is not None)
        session.resolve_approval(session.turns[-1].approval['id'], False)
        result = await call
    assert APPROVED == []
    assert 'declined' in text_of(result)


async def test_bad_arguments_never_reach_the_action(user: User):
    dashboard(actions=[approve])
    await user.open('/')
    async with agent(connect(user)) as client:
        result = await client.call_tool('approve', {'order': 'Z-9'})
        unknown = await client.call_tool('delete_everything', {})
    assert result.is_error and APPROVED == []
    assert unknown.is_error and 'not available' in text_of(unknown)


async def test_the_agent_can_undo_its_own_view_action(user: User):
    shown = []

    @glimpse.action(level='view')
    def highlight(region: Literal['EMEA', 'APAC']) -> glimpse.Undoable:
        """Highlight one region."""
        shown.append(region)
        return glimpse.Undoable(f'Highlighted {region}', lambda: shown.remove(region))

    dashboard(actions=[highlight])
    await user.open('/')
    session = panel_of(user).session
    async with agent(connect(user)) as client:
        await client.call_tool('highlight', {'region': 'EMEA'})
        assert shown == ['EMEA']
        result = await client.call_tool('undo_last_action', {})
        again = await client.call_tool('undo_last_action', {})
    assert shown == [] and text_of(result) == 'Undone: Highlight.'
    assert again.is_error and 'no action of yours' in text_of(again)
    assert session.turns[-1].actions[0].status == 'undone'
    assert session.history == []  # An agent's undo is not the user's.


async def test_a_new_question_starts_a_new_agent_turn(user: User):
    dashboard()
    await user.open('/')
    session = panel_of(user).session
    async with agent(connect(user)) as client:
        await client.call_tool('get_page', {})
        await session.ask('What is the revenue?')
        await client.call_tool('get_page', {})
    assert [turn.agent for turn in session.turns] == [True, False, True]


async def test_each_agent_call_is_traced_without_content(user: User):
    from .test_telemetry import Traces

    traces = Traces()
    dashboard(telemetry=traces.settings())
    await user.open('/')
    async with agent(connect(user)) as client:
        await client.call_tool('get_page', {})
    (span,) = traces.named('execute_tool get_page')
    assert span.attributes['glimpse.mcp'] is True
    assert 'Revenue' not in str(dict(span.attributes))


async def test_action_names_must_not_clash_with_agent_tools():
    @glimpse.action
    def get_page() -> str:
        """Clashes."""

    with pytest.raises(ValueError, match='get_page'):
        glimpse.GlimpseConfig(actions=(get_page,), mcp='token')
    glimpse.GlimpseConfig(actions=(get_page,))


# Agent-only panels and setup errors.


async def test_engine_none_gives_a_panel_for_agents_only(user: User):
    @ui.page('/')
    def page():
        ui.label('Revenue is 42')
        glimpse.attach(engine=None, mcp=True)

    await user.open('/')
    panel = panel_of(user)
    assert panel.props['config']['chat'] is False and panel.props['config']['banner'] == ''
    assert panel.ask('Hello') is None
    async with agent(connect(user)) as client:
        assert 'Revenue is 42' in text_of(await client.call_tool('get_page', {}))


def test_engine_none_needs_mcp():
    with pytest.raises(ValueError, match='mcp=True'):
        glimpse.attach(engine=None)


def test_bad_mcp_values_are_refused():
    with pytest.raises(ValueError, match='mcp must be'):
        glimpse.attach(mcp='yes')


def test_a_missing_extra_says_how_to_install_it(monkeypatch: pytest.MonkeyPatch):
    from glimpse.mcp_server import AgentServer

    monkeypatch.setitem(sys.modules, 'mcp.server.lowlevel', None)
    with pytest.raises(ImportError, match=r'glimpse-ai\[mcp\]') as error:
        AgentServer(AgentHub())
    assert str(error.value) == INSTALL_MESSAGE


# The hub, on its own.


class Tab:
    def __init__(self) -> None:
        self.session = object()
        self.statuses: list[bool] = []

    def agent_status(self, connected: bool) -> None:
        self.statuses.append(connected)


def test_a_token_reaches_only_its_own_browser():
    hub = AgentHub()
    mine, theirs = Tab(), Tab()
    hub.add_tab('browser:a', mine)
    hub.add_tab('browser:b', theirs)
    token = hub.pair('browser:a')
    assert token.startswith('glimpse_') and len(token) > 40
    assert hub.tab_for(token) is mine
    assert mine.statuses == [True] and theirs.statuses == []
    assert not hub.authorized('glimpse_guess') and not hub.authorized(None)
    with pytest.raises(ToolInputError):
        hub.tab_for('glimpse_guess')


def test_the_agent_follows_the_tab_used_last():
    hub = AgentHub()
    first, second = Tab(), Tab()
    hub.add_tab('browser:a', first)
    hub.add_tab('browser:a', second)
    token = hub.pair('browser:a')
    assert hub.tab_for(token) is second
    hub.touch('browser:a', first)
    assert hub.tab_for(token) is first


def test_the_pairing_ends_with_the_last_tab():
    hub = AgentHub()
    tab = Tab()
    hub.add_tab('browser:a', tab)
    token = hub.pair('browser:a')
    hub.remove_tab('browser:a', tab)
    assert not hub.authorized(token)


def test_a_paired_browser_with_no_tab_open_says_what_to_do():
    hub = AgentHub(mode='dev')
    with pytest.raises(ToolInputError) as error:
        hub.tab_for(None)
    assert str(error.value) == NO_TAB


def test_calls_are_limited_per_minute():
    hub = AgentHub(max_calls_per_minute=2)
    hub.add_tab('browser:a', Tab())
    token = hub.pair('browser:a')
    hub.count_call(token)
    hub.count_call(token)
    with pytest.raises(ToolInputError, match='Too many calls'):
        hub.count_call(token)


def test_bearer_tokens_and_loopback_hosts():
    assert bearer_token({'authorization': 'Bearer abc'}) == 'abc'
    assert bearer_token({'authorization': 'bearer  abc '}) == 'abc'
    assert bearer_token({'authorization': 'Basic abc'}) is None
    assert bearer_token({}) is None
    assert is_loopback('127.0.0.1') and is_loopback('::1') and is_loopback('localhost')
    assert not is_loopback('192.168.1.20') and not is_loopback(None) and not is_loopback('example.com')


def test_the_connect_dialog_fills_in_the_token():
    info = connect_info('http://127.0.0.1:8080/_glimpse/mcp', 'glimpse_t0k3n')
    claude = dict(info['snippets'])['Claude Code']
    assert claude == ('claude mcp add --transport http glimpse http://127.0.0.1:8080/_glimpse/mcp '
                      '--header "Authorization: Bearer glimpse_t0k3n"')
    assert 'glimpse_t0k3n' in info['snippets'][1][1]
    assert any('model provider' in note for note in info['notes'])
    assert connect_info('http://127.0.0.1:8080/_glimpse/mcp', None)['can_disconnect'] is False
