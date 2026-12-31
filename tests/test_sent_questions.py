"""A question typed in the panel is answered, or stays with the user (#70). The browser's side is in tests/e2e."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from nicegui import ui
from nicegui.testing import User

import glimpse
from glimpse import ChatSession, GlimpseConfig, PageContext

from .helpers import RecordingEngine, panel_of


@pytest.fixture
def received(monkeypatch) -> list:
    """What the server tells the browser about the questions it sent."""
    calls: list = []
    real = glimpse.adapters.nicegui.GlimpsePanel.run_method

    def run_method(self, name, *arguments, **options):
        if name == 'received':
            calls.append(arguments)
        return real(self, name, *arguments, **options)

    monkeypatch.setattr(glimpse.adapters.nicegui.GlimpsePanel, 'run_method', run_method)
    return calls


def send(panel, text: str, question_id: str) -> None:
    listener = next(item for item in panel._event_listeners.values() if item.type == 'glimpse_send')
    listener.handler(SimpleNamespace(args={'text': text, 'id': question_id}))


async def test_the_browser_hears_whether_its_question_was_taken(user: User, received):
    release = asyncio.Event()

    async def waits(messages, page):
        yield 'Hello'
        await release.wait()

    @ui.page('/')
    def page():
        glimpse.attach(engine=waits, probe=False)

    await user.open('/')
    panel = panel_of(user)
    send(panel, 'One', 'a')
    send(panel, 'Two', 'b')
    assert received == [('a', True), ('b', False)]
    release.set()
    await panel.session._task
    send(panel, 'Two', 'b')  # Refused before, so it is asked now.
    await panel.session._task
    assert received[-1] == ('b', True)
    assert [turn.question for turn in panel.session.turns] == ['One', 'Two']


async def test_a_question_that_arrives_twice_is_asked_once(user: User, received):
    @ui.page('/')
    def page():
        glimpse.attach(engine=RecordingEngine('Hello'), probe=False)

    await user.open('/')
    panel = panel_of(user)
    send(panel, 'One', 'a')
    await panel.session._task
    send(panel, 'One', 'a')
    assert received == [('a', True), ('a', True)]
    assert len(panel.session.turns) == 1


@pytest.mark.parametrize('leave', [ChatSession.reset, lambda session: session.open(None, '')])
async def test_a_question_in_a_new_conversation_does_not_wait_for_the_old_engine_to_close(leave):
    closing, closed = asyncio.Event(), asyncio.Event()

    async def engine(messages, page):
        try:
            yield 'Answer'
            if len(shown) == 1:
                await asyncio.sleep(60)
        finally:
            if len(shown) == 1:
                closing.set()
                await closed.wait()

    shown: set[str] = set()
    session = ChatSession(glimpse.engine.as_engine(engine), GlimpseConfig(), _empty_page,
                          lambda turn: shown.add(turn.question))
    old = session.ask('Old')
    while not session.turns[0].text:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    leave(session)
    await closing.wait()
    new = session.ask('New')
    assert new is not None, 'The question was dropped'
    await asyncio.wait_for(new, 5)
    assert not old.done()
    closed.set()
    await asyncio.wait({old})
    assert [(turn.question, turn.status) for turn in session.turns] == [('New', 'done')]
    assert [message.content for message in session.history] == ['New', 'Answer']


async def test_an_approval_card_open_at_new_chat_does_not_bring_the_old_question_back():
    @glimpse.action(confirm=True)
    def flag() -> None:
        """Flag it."""

    async def engine(messages, page):
        await next(tool for tool in page.tools if tool.name == 'flag').run({})
        yield 'Done'

    shown: list[str] = []
    session = ChatSession(glimpse.engine.as_engine(engine), GlimpseConfig(actions=(flag,)), _empty_page,
                          lambda turn: shown.append(turn.question))
    task = session.ask('Old')
    while session._approval is None:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    session.reset()
    shown.clear()
    await asyncio.wait({task})
    assert shown == []


async def _empty_page() -> PageContext:
    return PageContext(title='T')
