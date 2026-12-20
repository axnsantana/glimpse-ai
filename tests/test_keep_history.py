"""#15: keep_history= keeps the conversation across a reload of the same browser tab."""

from __future__ import annotations

import asyncio

import pytest
from nicegui import ui
from nicegui.testing import User

import glimpse
from glimpse.adapters.nicegui import panel as panel_module

from .conftest import second_user
from .helpers import RecordingEngine, ask, panel_of


async def restored(user: User) -> glimpse.adapters.nicegui.panel.GlimpsePanel:
    """The panel after the page opened, once it had a moment to take back its conversation."""
    panel = panel_of(user)
    for _ in range(50):
        if panel._tab is not None:
            break
        await asyncio.sleep(0.01)
    return panel


def sales_page(engine, **options) -> None:
    @ui.page('/')
    def page():
        ui.label('Revenue: 1,200')
        glimpse.attach(engine=engine, probe=False, keep_history=True, **options)


async def test_a_reload_shows_the_conversation_and_sends_its_history(user: User):
    engine = RecordingEngine('It is 1,200.')
    sales_page(engine)
    await user.open('/')
    await ask(await restored(user), 'What is the revenue?')

    await user.open('/')
    panel = await restored(user)
    turns = panel.session.turns
    assert [turn.question for turn in turns] == ['What is the revenue?']
    assert turns[0].restored and turns[0].view()['restored']
    assert turns[0].view()['tokens'] is None, 'no inspector for a page that is gone'

    await ask(panel, 'And in euros?')
    assert [message.content for message in engine.last_messages] == ['What is the revenue?', 'It is 1,200.',
                                                                     'And in euros?']
    assert [turn.id for turn in panel.session.turns] == [1, 2]


async def test_without_keep_history_a_reload_starts_over(user: User):
    engine = RecordingEngine()

    @ui.page('/')
    def page():
        ui.label('Hello')
        glimpse.attach(engine=engine, probe=False)

    await user.open('/')
    await ask(panel_of(user), 'Q')
    await user.open('/')
    await asyncio.sleep(0.05)
    assert panel_of(user).session.turns == []


async def test_clear_forgets_the_kept_conversation(user: User):
    sales_page(RecordingEngine())
    await user.open('/')
    panel = await restored(user)
    await ask(panel, 'Q')
    panel._clear()
    await user.open('/')
    assert (await restored(user)).session.turns == []


async def test_another_tab_does_not_get_the_conversation(user: User):
    """SEC-1: tab storage belongs to one browser tab."""
    sales_page(RecordingEngine())
    await user.open('/')
    await ask(await restored(user), 'Private question')
    other = second_user()
    await other.open('/')
    assert (await restored(other)).session.turns == []


async def test_each_page_keeps_its_own_conversation(user: User):
    engine = RecordingEngine()
    glimpse.attach(engine=engine, probe=False, keep_history=True)

    @ui.page('/a')
    def page_a():
        ui.label('A')

    @ui.page('/b')
    def page_b():
        ui.label('B')

    await user.open('/a')
    await ask(await restored(user), 'About A')
    await user.open('/b')
    assert (await restored(user)).session.turns == []
    await user.open('/a')
    assert [turn.question for turn in (await restored(user)).session.turns] == ['About A']


async def test_only_the_last_questions_are_kept(user: User):
    engine = RecordingEngine('A')

    @ui.page('/')
    def page():
        ui.label('x')
        glimpse.attach(engine=engine, probe=False, keep_history=2)

    await user.open('/')
    panel = await restored(user)
    for question in ('one', 'two', 'three'):
        await ask(panel, question)
    await user.open('/')
    panel = await restored(user)
    assert [turn.question for turn in panel.session.turns] == ['two', 'three']
    await ask(panel, 'four')
    assert [m.content for m in engine.last_messages] == ['two', 'A', 'three', 'A', 'four']
    assert panel.session.turns[-1].id == 4


async def test_session_limits_survive_a_reload(user: User):
    """A reload must not be a way around max_session_tokens."""
    sales_page(RecordingEngine('A long enough answer'), max_session_tokens=1)
    await user.open('/')
    await ask(await restored(user), 'Q')
    await user.open('/')
    panel = await restored(user)
    turn = panel.session.turns[0]
    assert panel.session.total_tokens > 0
    panel.ask('Again')
    assert panel.session.turns[-1].status == 'error' and 'usage limit' in panel.session.turns[-1].error
    assert turn.restored


async def test_sources_are_named_but_do_not_open_after_a_reload(user: User):
    async def cite_the_label(messages, page):
        yield f'See [ref:{page.elements[0].id}].'

    sales_page(cite_the_label)
    await user.open('/')
    first = await restored(user)
    turn = await ask(first, 'Q')
    assert turn.sources(), 'the answer cites the label'
    await user.open('/')
    view = (await restored(user)).session.turns[0].view()
    assert view['sources'] and view['sources'][0]['reveal'] is False and view['sources'][0]['dom'] == ''


def test_tab_storage_in_redis_is_refused(monkeypatch):
    from nicegui.storage import Storage

    monkeypatch.setattr(Storage, 'redis_url', 'redis://localhost:6379')
    assert panel_module._compat.tab_storage(object()) is None


async def test_redis_tab_storage_is_never_used(user: User, monkeypatch, caplog):
    monkeypatch.setattr(panel_module._compat, 'tab_storage', lambda element: None)
    sales_page(RecordingEngine())
    await user.open('/')
    panel = panel_of(user)
    await asyncio.sleep(0.05)
    assert panel._tab is None
    assert 'keep_history is ignored' in caplog.text


def test_restore_skips_anything_malformed():
    from glimpse import ChatSession, GlimpseConfig

    session = ChatSession(RecordingEngine(), GlimpseConfig(), capture=None, on_turn=lambda turn: None)
    assert session.restore({'version': 99, 'turns': [{'id': 1}]}) == []
    turns = session.restore({'version': 1, 'turns': [{'id': 1}, 'x'], 'history': [['system', 'x'], ['user', 'q']],
                             'total_tokens': 'many'})
    assert turns == [] and [m.role for m in session.history] == ['user']


def test_keep_history_must_be_a_flag_or_a_count():
    with pytest.raises(ValueError, match='keep_history'):
        glimpse.attach(engine='offline', keep_history=-1)
