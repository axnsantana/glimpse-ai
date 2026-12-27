"""glimpse.ask_button(): a button that asks about one element (#63)."""

from __future__ import annotations

import asyncio

from nicegui import ui
from nicegui.testing import User

import glimpse

from .helpers import RecordingEngine, panel_of


def chart(name: str, values: list[int]) -> ui.echart:
    return ui.echart({'title': {'text': name}, 'xAxis': {'data': ['Jan', 'Feb']}, 'yAxis': {},
                      'series': [{'name': 'Sales', 'type': 'line', 'data': values}]})


async def press(user: User, button: ui.button) -> None:
    with user:
        button._ask()  # What a click runs. The browser test presses it for real.
    panel = panel_of(user)
    await panel.session._task
    await asyncio.sleep(0.01)


async def test_the_question_names_the_element_and_the_user_sees_only_the_question(user: User):
    engine, made = RecordingEngine(), {}

    @ui.page('/')
    def page() -> None:
        for name, values in (('North', [1, 2]), ('South', [2, 1])):
            made[name] = chart(name, values)
            made[f'{name} button'] = glimpse.ask_button(made[name], 'Explain this chart')
        glimpse.attach(engine=engine)

    await user.open('/')
    await press(user, made['South button'])
    page_read = engine.last_page
    south = next(entry for entry in page_read.elements if entry.label == 'South')
    north = next(entry for entry in page_read.elements if entry.label == 'North')
    assert page_read.about == [south.id]
    question = engine.last_messages[-1].content.rsplit('The user asks: ', 1)[-1]
    assert question.startswith('Explain this chart') and south.id in question and north.id not in question
    assert 'South' not in question, 'a label is page text, so it stays inside the fence'
    turn = panel_of(user).session.turns[-1]
    assert turn.view()['question'] == 'Explain this chart'
    assert not [entry for entry in page_read.elements if entry.kind == 'button'], 'the buttons are not page content'


async def test_a_card_means_what_is_inside_it(user: User):
    engine, made = RecordingEngine(), {}

    @ui.page('/')
    def page() -> None:
        chart('Outside', [1, 2])
        with ui.card() as card:
            ui.label('In the card')
            chart('Inside', [3, 4])
        made['button'] = glimpse.ask_button(card)
        glimpse.attach(engine=engine)

    await user.open('/')
    await press(user, made['button'])
    about = [engine.last_page.element(entry_id) for entry_id in engine.last_page.about]
    assert {entry.label or entry.text for entry in about} == {'Inside', 'In the card'}


async def test_a_withheld_element_is_not_swapped_for_another(user: User):
    engine, made = RecordingEngine(), {}

    @ui.page('/')
    def page() -> None:
        chart('Shown', [1, 2])
        made['button'] = glimpse.ask_button(glimpse.exclude(chart('Secret', [3, 4])))
        glimpse.attach(engine=engine)

    await user.open('/')
    await press(user, made['button'])
    assert engine.last_page.about == []
    assert 'cannot read it' in engine.last_messages[-1].content
    assert 'Secret' not in engine.last_messages[-1].content


async def test_the_buttons_wait_while_an_answer_runs(user: User):
    go, made = asyncio.Event(), {}

    async def slow(messages, page):
        await go.wait()
        yield 'Done.'

    @ui.page('/')
    def page() -> None:
        with ui.column() as made['column']:
            made['one'] = glimpse.ask_button(chart('One', [1, 2]))
            made['off'] = glimpse.ask_button(chart('Two', [1, 2]))
            made['off'].disable()

    glimpse.attach(engine=slow)  # Once for the whole app.
    await user.open('/')
    panel = panel_of(user)
    assert made['one'].enabled
    with user:
        made['one']._ask()
        await asyncio.sleep(0.05)
        assert not made['one'].enabled
        with made['column']:
            late = glimpse.ask_button(made['column'])
        assert not late.enabled
        made['one']._ask()
    assert len(panel.session.turns) == 1
    go.set()
    await panel.session._task
    assert made['one'].enabled and late.enabled
    assert not made['off'].enabled, 'the app turned this one off'


async def test_a_page_without_an_assistant_logs_why(user: User, caplog):
    made = {}

    @ui.page('/')
    def page() -> None:
        made['button'] = glimpse.ask_button(chart('One', [1, 2]))

    await user.open('/')
    made['button']._ask()
    assert 'without an assistant' in caplog.text
    caplog.clear()
