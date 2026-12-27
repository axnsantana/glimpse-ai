"""on_feedback: thumbs under an answer, passed to the developer's function."""

from __future__ import annotations

import pytest
from nicegui import ui
from nicegui.testing import User

import glimpse

from .helpers import RecordingEngine, ask, panel_of


def sales_page(**options) -> None:
    @ui.page('/')
    def page():
        ui.label('Revenue: 1,200')
        glimpse.attach(engine=RecordingEngine('It is **1,200**.'), probe=False, **options)


async def test_a_rating_and_then_a_comment_reach_the_app_with_one_id(user: User):
    got = []
    sales_page(on_feedback=got.append, redact=lambda text: text.replace('Ana', 'X'))
    await user.open('/')
    session = panel_of(user).session
    turn = await ask(panel_of(user), 'What did Ana sell?')
    assert turn.view()['rateable'] and turn.view()['feedback'] == {'rating': '', 'comment': '', 'failed': False}

    assert await session.rate(turn.id, 'down')
    assert await session.rate(turn.id, 'down', '  Ana sold more ')
    assert got[0] == glimpse.Feedback(id=got[0].id, rating='down', question='What did X sell?', answer='It is **1,200**.',
                                      path='/')
    assert got[1].comment == 'X sold more' and got[1].id == got[0].id
    assert turn.view()['feedback']['rating'] == 'down'

    other = await ask(panel_of(user), 'Another?')
    await session.rate(other.id, 'up')
    assert got[2].id != got[0].id


async def test_an_async_function_works(user: User):
    got = []

    async def save(feedback):
        got.append(feedback)

    sales_page(on_feedback=save)
    await user.open('/')
    turn = await ask(panel_of(user), 'Q')
    assert await panel_of(user).session.rate(turn.id, 'up') and got


@pytest.mark.allow_error_logs
async def test_a_failing_function_is_reported_and_the_rating_is_not_kept():
    def fail(feedback):
        raise RuntimeError('database is down')

    async def capture():
        return glimpse.PageContext(title='T')

    session = glimpse.ChatSession(RecordingEngine(), glimpse.GlimpseConfig(on_feedback=fail), capture, lambda turn: None)
    await session.ask('Q')
    turn = session.turns[-1]
    assert not await session.rate(turn.id, 'up')
    assert turn.view()['feedback'] == {'rating': '', 'comment': '', 'failed': True}


async def test_the_browser_can_only_send_a_known_rating_for_a_finished_answer(user: User):
    got = []
    sales_page(on_feedback=got.append)
    await user.open('/')
    session = panel_of(user).session
    turn = await ask(panel_of(user), 'Q')
    for arguments in [(99, 'up'), (turn.id, 'great'), (turn.id, None), (turn.id, 'up', {'a': 1})]:
        assert not await session.rate(*arguments)
    turn.status = 'streaming'
    assert not await session.rate(turn.id, 'up')
    turn.status = 'done'
    await session.rate(turn.id, 'up', 'x' * 5000)
    assert len(got) == 1 and len(got[0].comment) == 2000


async def test_without_on_feedback_there_are_no_thumbs(user: User):
    sales_page()
    await user.open('/')
    turn = await ask(panel_of(user), 'Q')
    assert panel_of(user).props['config']['feedback'] is False
    assert not await panel_of(user).session.rate(turn.id, 'up')
