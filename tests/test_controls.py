"""set_control: the assistant changes a control as the user would, and asks first unless the developer said it need not."""

from __future__ import annotations

import asyncio

import pytest
from nicegui import ui
from nicegui.testing import User

import glimpse
from glimpse.tools import ToolInputError

from .helpers import ask, panel_of


async def _until(condition) -> None:
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110
            await asyncio.sleep(0.01)


def build(make, **options):
    """A page with one or more controls, and an engine that calls the tool and arguments put in calls."""
    state = {'calls': [], 'tools': {}, 'results': []}

    async def engine(messages, page):
        state['page'] = page
        state['tools'] = {tool.name: tool for tool in page.tools}
        state['prompt'] = page.to_prompt()
        for name, label, arguments in state['calls']:
            element = next(element for element in page.elements if element.label == label)
            try:
                state['results'].append(await state['tools'][name].run({'element_id': element.id, **arguments}))
            except ToolInputError as error:
                state['results'].append(f'ERROR {error}')
        yield 'ok'

    @ui.page('/')
    def page():
        state['made'] = make()
        glimpse.attach(engine=engine, probe=False, **{'view_actions': True, **options})

    return state


def view(element):
    return glimpse.describe(element, control='allow')


async def change(user: User, state: dict, label: str, **arguments) -> str:
    state['calls'] = [('set_control', label, arguments)]
    await ask(panel_of(user), 'Go')
    return state['results'][-1].split('\n\n')[0]


async def test_a_control_marked_view_changes_at_once_runs_the_apps_code_and_can_be_undone(user: User):
    seen = []
    state = build(lambda: view(ui.select(['All', 'EMEA'], value='All', label='Region',
                                         on_change=lambda event: seen.append(event.value))))
    await user.open('/')
    assert await change(user, state, 'Region', value='emea') == 'Set Region to EMEA.'
    assert state['made'].value == 'EMEA' and seen == ['EMEA']
    panel = panel_of(user)
    record = panel.session.turns[-1].actions[0]
    assert (record.label, record.level, record.confirmed, record.undoable) == ('Set Region', 'view', False, True)
    assert state['tools']['set_control'].level == 'view'

    await panel.session.undo(panel.session.turns[-1].id, 0)
    assert state['made'].value == 'All' and seen == ['EMEA', 'All']


async def test_the_user_sees_names_and_never_element_ids(user: User):
    def make():
        view(ui.select(['All', 'EMEA'], value='All', label='Region'))
        view(ui.switch(value=False))
        table = ui.table(rows=[{'city': 'Bonn'}, {'city': 'Rome'}], columns=[{'name': 'city', 'label': 'City', 'field': 'city'}])
        glimpse.describe(table, label='Cities')

    state = build(make)
    await user.open('/')
    state['calls'] = [('set_control', 'Region', {'value': 'EMEA'}), ('set_control', '', {'value': True}),
                      ('search_table', 'Cities', {'text': 'Rome'})]
    await ask(panel_of(user), 'Go')
    turn = panel_of(user).session.turns[-1]
    assert [(action['label'], action['arguments']) for action in turn.view()['actions']] == [
        ('Set Region', [['value', 'EMEA']]),
        ('Set input', [['value', 'yes']]),
        ('Search a table', [['element', 'Cities'], ['text', 'Rome']]),
    ]
    # Your audit log and the inspector still have the id.
    assert turn.actions[2].arguments['element_id'].startswith('table-') and turn.actions[2].target == 'Cities'


@pytest.mark.parametrize('approved', [True, False])
async def test_an_unmarked_control_waits_for_the_user(user: User, approved: bool):
    state = build(lambda: ui.switch('Auto-ship', value=False))
    await user.open('/')
    state['calls'] = [('set_control', 'Auto-ship', {'value': True})]
    panel = panel_of(user)
    task = panel.ask('Turn on auto-ship')
    await _until(lambda: panel.session.turns[-1].approval)
    card = panel.session.turns[-1].approval
    assert card['label'] == 'Set Auto-ship' and card['level'] == 'change' and card['arguments'] == [['value', 'yes']]
    assert state['made'].value is False, 'nothing changes while the card is open'
    panel.session.resolve_approval(card['id'], approved)
    await task
    assert state['made'].value is approved
    assert state['tools']['set_control'].level == 'change'


async def test_each_kind_of_control_takes_its_own_kind_of_value(user: User):
    def make():
        return {
            'Status': view(ui.select({1: 'Open', 2: 'Closed'}, value=1, label='Status')),
            'Teams': view(ui.select(['A', 'B', 'C'], value=['A'], multiple=True, label='Teams')),
            'Size': glimpse.describe(ui.radio(['S', 'M'], value='S'), label='Size', control='allow'),
            'Unit': glimpse.describe(ui.toggle({'eur': 'Euro', 'usd': 'Dollar'}, value='eur'), label='Unit', control='allow'),
            'Paid': view(ui.checkbox('Paid')),
            'Limit': glimpse.describe(ui.slider(min=0, max=10, value=1), label='Limit', control='allow'),
            'Price': glimpse.describe(ui.range(min=0, max=100), label='Price', control='allow'),
            'Count': view(ui.number('Count', value=1, min=1, max=5)),
            'Day': glimpse.describe(ui.date('2026-12-01'), label='Day', control='allow'),
            'Period': glimpse.describe(ui.date({'from': '01/12/2026', 'to': '02/12/2026'}, mask='DD/MM/YYYY').props('range'),
                                       label='Period', control='allow'),
            'Due': view(ui.date_input('Due', value='2026-12-01')),
            'Stay': view(ui.date_input('Stay', range_input=True)),
        }

    state = build(make)
    await user.open('/')
    cases = [
        ('Status', {'value': 'Closed'}, 2),
        ('Teams', {'values': ['B', 'C']}, ['B', 'C']),
        ('Teams', {'values': []}, []),
        ('Size', {'value': 'M'}, 'M'),
        ('Unit', {'value': 'Dollar'}, 'usd'),
        ('Paid', {'value': True}, True),
        ('Limit', {'value': 7}, 7),
        ('Price', {'values': ['20', '50']}, {'min': 20, 'max': 50}),
        ('Count', {'value': '3'}, 3),
        ('Day', {'value': '2026-12-24'}, '2026-12-24'),
        ('Period', {'values': ['2026-12-24', '2026-12-27']}, {'from': '24/12/2026', 'to': '27/12/2026'}),
        ('Due', {'value': '2026-12-24'}, '2026-12-24'),
        ('Stay', {'values': ['2026-12-24', '2026-12-27']}, '2026-12-24 - 2026-12-27'),
    ]
    for label, arguments, expected in cases:
        result = await change(user, state, label, **arguments)
        assert result.startswith(f'Set {label} to '), result
        assert state['made'][label].value == expected, label

    refused = [
        ('Status', {'value': 'Lost'}, 'There is no option "Lost". Options: Open, Closed.'),
        ('Status', {}, 'takes one value'),
        ('Limit', {'value': 11}, 'at least 0 and at most 10'),
        ('Count', {'value': 'many'}, 'not a number'),
        ('Count', {'value': 'nan'}, 'must be'),
        ('Paid', {'value': 'maybe'}, 'true or false'),
        ('Price', {'value': 3}, 'takes a range'),
        ('Day', {'value': 'tomorrow'}, 'YYYY-MM-DD'),
    ]
    for label, arguments, message in refused:
        before = state['made'][label].value
        result = await change(user, state, label, **arguments)
        assert result.startswith('ERROR') and message in result, result
        assert state['made'][label].value == before
    assert (await change(user, state, 'Paid', value=True)) == 'Paid is already set to on.'


async def test_controls_the_assistant_must_not_touch_are_not_offered(user: User):
    def make():
        ui.input('Name')
        ui.textarea('Notes')
        ui.select(['a', 'b'], value='a', label='api_key')
        glimpse.describe(ui.switch('Allow emails'), control=False)
        glimpse.exclude(ui.switch('Hidden from it'))
        ui.switch('Disabled').disable()
        ui.number('Fixed', value=1).props('readonly')
        ui.date(mask='D MMM YYYY')
        return ui.checkbox('Fine')

    state = build(make)
    await user.open('/')
    await ask(panel_of(user), 'Go')
    offered = state['tools']['set_control'].parameters['properties']['element_id']['enum']
    assert [state['page'].element(element_id).label for element_id in offered] == ['Fine']


async def test_no_control_no_tool_and_a_list_of_names_can_leave_it_out(user: User):
    state = build(lambda: ui.switch('On'), view_actions=['search_table'])
    await user.open('/')
    await ask(panel_of(user), 'Go')
    assert 'set_control' not in state['tools']


async def test_redacted_options_are_matched_and_listed_as_the_model_saw_them(user: User):
    state = build(lambda: view(ui.select(['ana@example.com', 'All'], value='All', label='Owner')),
                  redact=lambda text: text.replace('ana@example.com', 'PERSON-1'))
    await user.open('/')
    assert await change(user, state, 'Owner', value='PERSON-1') == 'Set Owner to PERSON-1.'
    assert state['made'].value == 'ana@example.com'
    assert 'ana@' not in await change(user, state, 'Owner', value='Bob')
    assert 'ana@' not in state['prompt']


async def test_a_control_that_depends_on_another_can_be_set_in_the_same_answer(user: User):
    cities = {'Spain': ['Madrid', 'Zaragoza'], 'France': ['Paris', 'Lyon']}

    def make():
        city = view(ui.select(cities['Spain'], value='Madrid', label='City'))
        view(ui.select(list(cities), value='Spain', label='Country',
                       on_change=lambda event: city.set_options(cities[event.value], value=cities[event.value][0])))
        return city

    state = build(make)
    await user.open('/')
    state['calls'] = [('set_control', 'Country', {'value': 'France'}), ('set_control', 'City', {'value': 'Lyon'})]
    await ask(panel_of(user), 'Go')
    assert state['made'].value == 'Lyon'


async def test_a_control_on_another_tab_is_shown_when_it_changes(user: User):
    def make():
        with ui.tabs() as tabs:
            first, second = ui.tab('One'), ui.tab('Two')
        with ui.tab_panels(tabs, value=first):
            with ui.tab_panel(first):
                ui.label('Hello')
            with ui.tab_panel(second):
                return tabs, view(ui.switch('Totals'))

    state = build(make)
    await user.open('/')
    tabs, switch = state['made'] if state['made'] else (None, None)
    await change(user, state, 'Totals', value=True)
    assert switch.value is True and tabs.value == 'Two'
    panel = panel_of(user)
    await panel.session.undo(1, 0)
    assert switch.value is False and tabs.value != 'Two'


async def test_a_plain_table_can_be_searched_sorted_and_cleared(user: User):
    def make():
        return ui.table(title='Orders', columns=[{'name': 'r', 'label': 'Region', 'field': 'region'},
                                                 {'name': 'a', 'label': 'Amount', 'field': 'amount'}],
                        rows=[{'region': 'EMEA', 'amount': 5}, {'region': 'APAC', 'amount': 9}, {'region': 'EMEA', 'amount': 7}])

    state = build(make)
    await user.open('/')
    table = state['made']
    before = dict(table.pagination), table.props.get('hide-pagination')
    state['calls'] = [('search_table', 'Orders', {'text': 'emea'}),
                      ('sort_table', 'Orders', {'column': 'Amount', 'descending': True}), ('get_rows', 'Orders', {})]
    await ask(panel_of(user), 'Go')
    assert '"emea" in any column' in state['results'][0]
    assert state['results'][1].startswith('Sorted Orders by Amount, high to low.')
    assert '"matching_rows": 2' in state['results'][2]
    assert state['results'][2].index('7') < state['results'][2].index('5'), 'sorted, as the user sees it'
    assert table.filter == 'emea' and table.pagination['sortBy'] == 'a'
    assert table.props.get('hide-pagination') == before[1], 'sorting adds no page controls'
    assert 'filter_table' not in state['tools'], 'one text for the whole table is not a column filter'

    state['calls'] = [('clear_table_filters', 'Orders', {})]
    await ask(panel_of(user), 'Go')
    assert not table.filter
    panel = panel_of(user)
    await panel.session.undo(2, 0)
    assert table.filter == 'emea'
    await panel.session.undo(1, 1)
    assert not table.pagination.get('sortBy')
    await panel.session.undo(1, 0)
    assert not table.filter


async def test_a_table_that_loads_its_rows_from_the_server_is_left_alone(user: User):
    state = build(lambda: ui.table(columns=[{'name': 'a', 'label': 'A', 'field': 'a'}], rows=[{'a': 1}],
                                   pagination={'rowsPerPage': 1, 'rowsNumber': 100}))
    await user.open('/')
    await ask(panel_of(user), 'Go')
    assert not {'search_table', 'sort_table', 'clear_table_filters'} & set(state['tools'])


def test_control_is_checked():
    with pytest.raises(ValueError, match='control must be'):
        glimpse.describe(object(), control='always')
