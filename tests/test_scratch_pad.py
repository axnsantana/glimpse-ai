"""The scratch pad: charts, tables and text the assistant makes on the page (#62)."""

from __future__ import annotations

import json

import pytest
from nicegui import ElementFilter, ui
from nicegui.testing import User

import glimpse
from glimpse.adapters.nicegui import panel as panel_module
from glimpse.compute import compute, table_of
from glimpse.page import ElementSnapshot, Series, TableData
from glimpse.tools import ToolInputError

from .helpers import ask, panel_of

ROWS = [
    {'day': '2026-01-05', 'region': 'EMEA', 'product': 'A', 'amount': 10.1},
    {'day': '2026-01-20', 'region': 'APAC', 'product': 'B', 'amount': 20.2},
    {'day': '2026-02-01', 'region': 'EMEA', 'product': 'B', 'amount': 30},
    {'day': '2026-04-30', 'region': 'EMEA', 'product': 'A', 'amount': None},
    {'day': '2026-05-01', 'region': None, 'product': 'A', 'amount': 5},
]


def table(rows=ROWS) -> TableData:
    return TableData(columns=['day', 'region', 'product', 'amount'], rows=rows, labels={'amount': 'Amount'}, view_applied=True)


def result(**options):
    done = compute(table(), **{'group_by': [], 'values': [], **options})
    return done.columns, done.rows


@pytest.mark.parametrize('operation, expected', [
    ('sum', 60.3), ('mean', 20.1), ('median', 20.2), ('min', 10.1), ('max', 30), ('count', 3), ('distinct', 3)])
def test_operations_are_exact_and_skip_empty_cells(operation, expected):
    rows = [{**row, 'region': 'x'} for row in ROWS if row['amount'] != 5]
    done = compute(table(rows), group_by=['region'], values=['amount'], operation=operation)
    assert done.rows == [['x', expected]]


def test_groups_keep_the_order_of_the_page_unless_sorted():
    assert result(group_by=['region'], values=['Amount'], operation='sum') == (
        ['region', 'Amount (sum)'], [['EMEA', 40.1], ['APAC', 20.2], [None, 5]])
    assert result(group_by=['region'], operation='count', order='low_to_high', header=lambda c, o: 'Rows') == (
        ['region', 'Rows'], [['APAC', 1], [None, 1], ['EMEA', 3]])
    assert [row[0] for row in result(group_by=['region'], values=['amount'], operation='sum', order='high_to_low', limit=2)[1]] \
        == ['EMEA', 'APAC']


def test_dates_group_by_period_in_time_order():
    assert result(group_by=['day'], values=['amount'], operation='sum', period='month')[1] == [
        ['2026-01', 30.3], ['2026-02', 30], ['2026-04', None], ['2026-05', 5]]
    assert [row[0] for row in result(group_by=['day'], operation='count', period='quarter')[1]] == ['2026-Q1', '2026-Q2']


def test_split_makes_one_column_for_each_value():
    columns, rows = result(group_by=['region'], values=['amount'], operation='sum', split_by='product')
    assert columns == ['region', 'A', 'B']
    assert rows == [['EMEA', 10.1, 30], ['APAC', None, 20.2], [None, 5, None]]


def test_rows_as_they_are_can_be_filtered_and_sorted():
    columns, rows = result(values=['product', 'amount'], filters=[{'column': 'region', 'op': 'equals', 'value': 'emea'}],
                           order='high_to_low')
    assert columns == ['product', 'Amount'] and rows == [['B', 30], ['A', 10.1], ['A', None]], 'no value stays last'
    assert result(values=['day', 'amount'], order='high_to_low', order_by='day')[1][0][0] == '2026-05-01'


@pytest.mark.parametrize('options, message', [
    ({'group_by': ['nope'], 'operation': 'count'}, 'No column named nope'),
    ({'group_by': ['day'], 'values': ['region'], 'operation': 'sum'}, 'not numeric'),
    ({'group_by': ['region'], 'values': ['amount'], 'operation': 'sum', 'period': 'month'}, 'not a date'),
    ({'group_by': ['day'], 'values': ['amount'], 'split_by': 'region'}, 'needs an operation'),
    ({'group_by': ['day'], 'operation': 'sum'}, 'at least one value column'),
    ({'values': ['amount'], 'filters': [{'column': 'amount', 'op': 'gt', 'value': 99}]}, 'No rows are left'),
    ({'values': ['amount'], 'filters': [{'column': 'amount', 'op': '__class__', 'value': 1}]}, 'op, one of'),
    ({'values': ['day'], 'order': 'high_to_low'}, 'no column of numbers'),
])
def test_what_cannot_be_computed_says_why(options, message):
    with pytest.raises(ToolInputError, match=message):
        result(**options)


def test_a_chart_is_a_source_too():
    def rows(*series: Series):
        source = table_of(ElementSnapshot(id='c', kind='chart', series=list(series)))
        return source.columns, source.rows

    assert rows(Series('A', [1, 2], ['Jan', 'Feb']), Series('A', [3, 4], ['Jan', 'Feb']), Series('H', [9, 9], hidden=True)) == (
        ['x', 'A', 'A (2)'], [{'x': 'Jan', 'A': 1, 'A (2)': 3}, {'x': 'Feb', 'A': 2, 'A (2)': 4}])
    assert rows(Series('A', [1], ['Jan']), Series('B', [2], ['Feb']))[1] == [
        {'x': 'Jan', 'A': 1, 'B': None}, {'x': 'Feb', 'A': None, 'B': 2}]


# On a page.


@pytest.fixture(autouse=True)
def no_browser(monkeypatch):
    """The date comes from the browser, and waiting for one that is not there takes a second."""
    async def now(self) -> str:
        return 'today'

    monkeypatch.setattr(panel_module.ScratchPad, 'now', now)


def build(make=None, **options) -> dict:
    """A page with a table and a pad, and an engine that calls the tools put in calls."""
    state: dict = {'calls': [], 'results': []}

    async def engine(messages, page):
        state['page'], state['tools'], state['prompt'] = page, {tool.name: tool for tool in page.tools}, page.to_prompt()
        state['rules'] = glimpse.engines.direct.default_system_prompt(page)
        for name, arguments in state['calls']:
            if name in ('pad_chart', 'pad_table') and 'element_id' not in arguments:
                arguments = {'element_id': next(e.id for e in page.elements if e.label == 'Orders'), **arguments}
            try:
                state['results'].append(await state['tools'][name].run(arguments))
            except ToolInputError as error:
                state['results'].append(f'ERROR {error}')
        yield 'ok'

    @ui.page('/')
    def page():
        ui.table(title='Orders', rows=[dict(row, secret='s3cret') for row in ROWS],
                 columns=[{'name': name, 'label': name.title(), 'field': name} for name in ('day', 'region', 'product', 'amount', 'secret')])
        if make:
            make()
        state['area'] = ui.card()
        glimpse.attach(**{'engine': engine, 'probe': False, 'scratch_pad': state['area'], 'exclude_fields': ['secret'], **options})

    return state


async def call(user: User, state: dict, name: str, **arguments) -> str:
    state['calls'] = [(name, arguments)]
    await ask(panel_of(user), 'Go')
    return state['results'][-1]


BY_REGION = {'chart': 'bar', 'title': 'Sales', 'x': 'Region', 'y': ['Amount'], 'operation': 'sum'}


def shown(user: User, kind) -> list:
    with user:
        return list(ElementFilter(kind=kind))


async def test_a_chart_gets_its_values_from_the_page(user: User):
    state = build()
    await user.open('/')
    pad = panel_of(user).scratch_pad()
    assert pad.items == [] and pad.empty.visible and not pad.head.visible
    told = await call(user, state, 'pad_chart', **BY_REGION)
    [chart] = shown(user, ui.echart)
    assert chart.options['series'][0]['data'] == [40.1, 20.2, 5]
    assert chart.options['xAxis']['data'] == ['EMEA', 'APAC', '(empty)']
    assert '[ref:pad-1]' in told and '["EMEA", 40.1]' in told, 'the model can say what the user sees'
    turn = panel_of(user).session.turns[-1]
    [action] = turn.view()['actions']
    assert action['label'] == 'Add a chart' and action['arguments'] == [['title', 'Sales']] and action['undoable']
    assert not pad.empty.visible and pad.head.visible
    entry = state['page'].element('pad-1')
    assert entry.kind == 'chart' and entry.label == 'Sales' and entry.section.startswith('Scratch pad')
    assert 'from Orders' in entry.description
    assert 'Clear' not in state['prompt'] and 'scratch pad' in state['rules']


async def test_change_undo_remove_and_clear(user: User):
    state = build()
    await user.open('/')
    panel = panel_of(user)
    pad = panel.scratch_pad()
    await call(user, state, 'pad_chart', **BY_REGION)
    await call(user, state, 'pad_text', title='Note', text='Hello')
    await call(user, state, 'pad_chart', **{**BY_REGION, 'chart': 'line', 'replaces': 'pad-1'})
    assert [item.id for item in pad.items] == ['pad-1', 'pad-2']
    [chart] = shown(user, ui.echart)
    assert chart.options['series'][0]['type'] == 'line'
    await panel.session.undo(panel.session.turns[-1].id, 0)
    [chart] = shown(user, ui.echart)
    assert chart.options['series'][0]['type'] == 'bar' and [item.id for item in pad.items] == ['pad-1', 'pad-2']
    assert [card.id for card in pad.body.default_slot.children] == [item.card.id for item in pad.items], 'in the same place'

    await call(user, state, 'pad_remove', item_id='pad-1')
    assert panel.session.turns[-1].view()['actions'][0]['arguments'] == [['item', 'Sales']], 'its title, not its id'
    assert [item.id for item in pad.items] == ['pad-2']
    await panel.session.undo(panel.session.turns[-1].id, 0)
    assert [item.id for item in pad.items] == ['pad-1', 'pad-2']
    pad.remove(pad.items[0])
    await panel.session.undo(panel.session.turns[0].id, 0)  # Nothing left to take away, and no error.
    assert not panel.session.turns[0].notices
    pad.clear()
    assert pad.items == [] and pad.empty.visible and shown(user, ui.echart) == []
    assert 'ERROR' in await call(user, state, 'pad_chart', **{**BY_REGION, 'replaces': 'pad-9'})


async def test_an_item_can_be_the_source_of_the_next(user: User):
    state = build()
    await user.open('/')
    await call(user, state, 'pad_chart', **BY_REGION)
    await call(user, state, 'pad_table', element_id='pad-1', title='Top 1', columns=['x', 'Amount (sum)'], order='high_to_low', limit=1)
    table = shown(user, ui.table)[-1]
    assert table.rows == [{'id': 0, 'c0': 'EMEA', 'c1': 40.1}]
    assert 'Showing 1 of 3.' in panel_of(user).scratch_pad().items[-1].caption


async def test_withheld_data_cannot_be_a_source(user: User):
    state = build(lambda: glimpse.exclude(ui.table(title='Payroll', rows=[{'a': 1}])))
    await user.open('/')
    answer = await call(user, state, 'pad_table', title='x', columns=['secret'])
    assert answer.startswith('ERROR') and 'No column named secret' in answer and 's3cret' not in answer
    enum = state['tools']['pad_table'].parameters['properties']['element_id']['enum']
    assert len(enum) == 1 and 'Payroll' not in state['prompt']


HOSTILE = ':formatter'
ATTACK = ('<img src=x onerror=alert(1)> <script>alert(2)</script> ![x](https://evil.example/p.png) '
          '[click](https://evil.example/?d=1) [js](javascript:alert(3)) **bold** [ok](/orders)\n\n'
          '| a | b |\n|---|---|\n| <b>1</b> | 2 |\n\n```\ncode\n```\n\n- one\n- two\n\n> quote\n\n---\n\n# Title')


async def test_hostile_text_stays_text(user: User):
    """Neither the page nor the model can get script, HTML, images or outside links into the pad."""
    rows = [{HOSTILE: 'alert(1)', 'n': 1}, {HOSTILE: '<img src=x onerror=alert(1)>', 'n': 2}]
    state = build(lambda: ui.table(title=':x', rows=rows, columns=[
        {'name': HOSTILE, 'label': HOSTILE, 'field': HOSTILE}, {'name': 'n', 'label': ':n', 'field': 'n'}]))
    await user.open('/')
    source = {'element_id': None, 'title': '<b>x</b>'}
    await ask(panel_of(user), 'Go')
    source['element_id'] = next(e.id for e in state['page'].elements if e.label == ':x')
    for chart in ('bar', 'line', 'area', 'pie'):
        assert 'ERROR' not in await call(user, state, 'pad_chart', **source, chart=chart, x=HOSTILE, y=['n'])
    assert 'ERROR' not in await call(user, state, 'pad_chart', **source, chart='bar', x='n', operation='count', split_by=HOSTILE)
    assert 'ERROR' not in await call(user, state, 'pad_table', **source, columns=[HOSTILE, 'n'])
    assert 'ERROR' not in await call(user, state, 'pad_text', title=':x', text=ATTACK)

    def keys(value):
        if isinstance(value, dict):
            yield from value
            for item in value.values():
                yield from keys(item)
        elif isinstance(value, list):
            for item in value:
                yield from keys(item)

    pad = panel_of(user).scratch_pad()
    for element in pad.area.descendants():
        assert not any(str(key).startswith(':') for key in keys(dict(element.props))), element
        assert not isinstance(element, (ui.html, ui.markdown, ui.image)) and element.tag not in ('img', 'script', 'iframe')
    links = [element.props['href'] for element in pad.area.descendants() if isinstance(element, ui.link)]
    assert links == ['/orders']
    assert all(chart.options['tooltip']['renderMode'] == 'richText' for chart in shown(user, ui.echart))


@pytest.mark.parametrize('arguments, message', [
    ({'chart': 'pie', 'x': 'Region', 'y': ['Amount', 'Amount'], 'operation': 'none'}, None),
    ({'chart': 'scatter', 'x': 'Region', 'y': ['Amount']}, 'needs numbers in x'),
    ({'chart': 'bar', 'x': 'Region', 'y': ['Product']}, 'holds no numbers'),
    ({'chart': 'bar', 'x': 'Region'}, 'at least one column in y'),
    ({'chart': 'donut', 'x': 'Region', 'y': ['Amount']}, 'must be one of'),
])
async def test_a_chart_that_makes_no_sense_leaves_the_pad_alone(user: User, arguments, message):
    state = build()
    await user.open('/')
    answer = await call(user, state, 'pad_chart', title='x', **arguments)
    pad = panel_of(user).scratch_pad()
    assert (message is None and len(pad.items) == 1) or (message in answer and pad.items == [])


async def test_the_pad_has_a_limit(user: User):
    state = build(max_actions_per_answer=20)
    await user.open('/')
    state['calls'] = [('pad_text', {'title': str(n), 'text': 'x'}) for n in range(13)]
    await ask(panel_of(user), 'Go')
    assert len(panel_of(user).scratch_pad().items) == 12 and 'full' in state['results'][-1]


async def test_without_a_pad_there_are_no_tools(user: User):
    state = build(scratch_pad=None)
    await user.open('/')
    await ask(panel_of(user), 'Go')
    assert not [name for name in state['tools'] if name.startswith('pad_')] and 'scratch pad' not in state['rules']


async def test_a_marked_area_works_with_one_attach_for_the_app_and_its_tab_opens(user: User):
    made = {}

    async def engine(messages, page):
        yield await next(tool for tool in page.tools if tool.name == 'pad_text').run({'title': 'T', 'text': 'x'})

    @ui.page('/')
    def page():
        with ui.tabs() as tabs:
            ui.tab('One')
            ui.tab('Two')
        with ui.tab_panels(tabs, value='One') as made['panels']:
            with ui.tab_panel('One'):
                ui.label('x')
            with ui.tab_panel('Two'):
                glimpse.scratch_pad(ui.card())

    glimpse.attach(engine=engine, probe=False)
    await user.open('/')
    await ask(panel_of(user), 'Go')
    assert made['panels'].value == 'Two' and len(panel_of(user).scratch_pad().items) == 1


def test_an_app_wide_attach_cannot_take_one_element():
    with pytest.raises(TypeError, match=r'glimpse.scratch_pad\(element\)'):
        glimpse.attach(engine='offline', scratch_pad=True)


async def test_long_text_is_not_repeated_in_the_history(user: User):
    state = build()
    await user.open('/')
    await call(user, state, 'pad_text', title='Report', text='word ' * 1000)
    assert max(len(message.content) for message in panel_of(user).session.history) < 1000
    assert json.dumps(panel_of(user).session.saved())
