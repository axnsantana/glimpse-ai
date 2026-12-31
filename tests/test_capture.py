"""What capture reads from each kind of element, with no annotations."""

from __future__ import annotations

import datetime as dt

import plotly.graph_objects as go
import pytest
from nicegui import ElementFilter, ui
from nicegui.testing import User

import glimpse

from .helpers import RecordingEngine, ask, element_by_label, panel_of


async def capture(user: User, path: str = '/', **_) -> glimpse.PageContext:
    await user.open(path)
    panel = panel_of(user)
    return (await ask(panel, 'What is on this page?')).page


def attach(**options) -> RecordingEngine:
    engine = RecordingEngine()
    glimpse.attach(engine=engine, probe=False, **options)
    return engine


async def test_inputs_report_their_current_values(user: User):
    @ui.page('/')
    def page():
        ui.input('Name', value='Ada')
        ui.number('Limit', value=7)
        ui.textarea('Notes', value='Line')
        ui.select({'a': 'Alpha', 'b': 'Beta'}, value='b', label='Mode')
        ui.select(['x', 'y'], value=['x', 'y'], multiple=True, label='Many')
        ui.radio(['r1', 'r2'], value='r2')
        ui.toggle({1: 'One', 2: 'Two'}, value=2)
        ui.checkbox('Agree', value=True)
        ui.switch('Live', value=False)
        ui.label('Threshold')
        ui.slider(min=0, max=10, value=4)
        ui.date(value='2026-01-02')
        attach()

    page_context = await capture(user)
    values = {e.label: e.value for e in page_context.elements if e.has_value}
    assert values['Name'] == 'Ada'
    assert values['Limit'] == 7
    assert values['Notes'] == 'Line'
    assert values['Mode'] == 'Beta', 'the label the user sees, not the internal key'
    assert values['Many'] == ['x', 'y']
    assert values['Agree'] is True
    assert values['Live'] is False
    assert values['Threshold'] == 4, 'an unlabelled slider takes the text right before it'
    unlabelled = [e.value for e in page_context.elements if e.has_value and not e.label]
    assert 'r2' in unlabelled
    assert 'Two' in unlabelled, 'the label the user sees, not the internal key'
    assert element_by_label(page_context, 'Mode').options == ['Alpha', 'Beta']


TEXT_INPUTS = {'input': ui.input, 'textarea': ui.textarea, 'date_input': ui.date_input, 'time_input': ui.time_input,
               'color_input': ui.color_input}


async def test_a_cleared_text_input_reads_as_empty_on_every_nicegui_version(user: User):
    """NiceGUI 3.19 clears text inputs to None and NiceGUI 4 to ''. The assistant sees '' on both."""
    @ui.page('/')
    def page():
        for name, make in TEXT_INPUTS.items():
            make(f'Cleared {name}', value='x').value = None
        ui.number('Cleared number', value=1).value = None
        attach()

    page_context = await capture(user)
    values = {e.label: e.value for e in page_context.elements if e.has_value}
    for name in TEXT_INPUTS:
        assert values[f'Cleared {name}'] == '', name
    assert values['Cleared number'] is None, 'ui.number keeps None for empty on both versions'


async def test_text_markdown_and_html_are_read_as_visible_text(user: User):
    @ui.page('/')
    def page():
        ui.label('Plain label')
        ui.markdown('**Bold** words <!-- hidden comment instruction -->')
        ui.html('<div><b>Shown</b><span hidden>secret attr</span>'
                '<span style="display: none">secret style</span>'
                '<span style="opacity:0">secret opacity</span>'
                '<span style="font-size: 0px">secret size</span>'
                '<span class="hidden">secret class</span></div>', sanitize=False)
        ui.code('x = 1', language='python')
        ui.mermaid('graph TD; A-->B')
        attach()

    rendered = (await capture(user)).rendered
    assert 'Plain label' in rendered and 'Bold' in rendered and 'Shown' in rendered
    assert 'x = 1' in rendered and 'A-->B' in rendered
    assert 'secret' not in rendered
    assert 'hidden comment' not in rendered


def test_html_scripts_and_styles_are_not_text():
    from glimpse.adapters.nicegui.extractors import visible_text_of_html

    text = visible_text_of_html('<style>x{}</style><script>bad()</script><p>Good<br>line</p><img src=x>'
                                '<div hidden><p>nested <b>secret</b></p></div>After')
    assert text == 'Goodline After' or text == 'Good line After'
    assert 'bad' not in text and 'secret' not in text


async def test_elements_the_user_cannot_see_are_not_read(user: User):
    @ui.page('/')
    def page():
        ui.label('Seen')
        ui.label('Not visible').set_visibility(False)
        with ui.column().classes('hidden'):
            ui.label('Hidden by class')
        with ui.column().style('display: none'):
            ui.label('Hidden by style')
        with ui.column().classes('sr-only'):
            ui.label('Screen reader only')
        with ui.column() as outer:
            ui.label('Hidden through parent')
        outer.set_visibility(False)
        with ui.dialog():
            ui.label('In a closed dialog')
        with ui.button('Menu'):
            with ui.menu():
                ui.menu_item('In a closed menu')
        with ui.label('Hover me'):
            ui.tooltip('Tooltip text')
        attach()

    rendered = (await capture(user)).rendered
    assert 'Seen' in rendered and 'Hover me' in rendered
    for absent in ('Not visible', 'Hidden by class', 'Hidden by style', 'Screen reader only', 'Hidden through parent',
                   'closed dialog', 'closed menu', 'Tooltip text'):
        assert absent not in rendered, absent


async def test_open_dialog_is_read(user: User):
    @ui.page('/')
    def page():
        dialog = ui.dialog()
        with dialog:
            ui.label('Dialog body')
        dialog.open()
        attach()

    page_context = await capture(user)
    assert 'Dialog body' in page_context.rendered
    assert element_for_text(page_context, 'Dialog body').section == 'Dialog'


def element_for_text(page: glimpse.PageContext, text: str):
    return next(element for element in page.elements if element.text == text)


def tabbed_page() -> None:
    with ui.tabs() as tabs:
        one = ui.tab('One')
        ui.tab('Two')
    with ui.tab_panels(tabs, value=one):
        with ui.tab_panel('One'):
            ui.label('First tab body')
        with ui.tab_panel('Two'):
            ui.label('Second tab body')
            ui.table(columns=[{'name': 'a', 'label': 'A', 'field': 'a'}], rows=[{'a': 'cell'}])
    with ui.expansion('More', value=False):
        ui.label('Collapsed body')
    with ui.expansion('Open part', value=True):
        ui.label('Expanded body')


async def test_visibility_policy_visible_is_the_default(user: User):
    @ui.page('/')
    def page():
        tabbed_page()
        attach()

    page_context = await capture(user)
    rendered = page_context.rendered
    assert 'First tab body' in rendered and 'Expanded body' in rendered
    assert element_for_text(page_context, 'Expanded body').hidden_reason == ''


async def test_inactive_tabs_are_read_by_default_and_marked_as_not_on_screen(user: User):
    @ui.page('/')
    def page():
        tabbed_page()
        attach()

    page_context = await capture(user)
    rendered = page_context.rendered
    assert 'Second tab body' in rendered and 'cell' in rendered
    second = element_for_text(page_context, 'Second tab body')
    assert second.hidden_reason == 'inactive tab' and second.section == 'Tab: Two'
    assert element_for_text(page_context, 'First tab body').hidden_reason == ''
    assert '(not visible: inactive tab)' in rendered
    assert 'Entries marked "not visible" are on this page but not on screen now' in rendered


async def test_collapsed_expansions_and_carousel_slides_are_read_by_default_too(user: User):
    @ui.page('/')
    def page():
        tabbed_page()
        with ui.carousel():
            with ui.carousel_slide('A'):
                ui.label('Slide A body')
            with ui.carousel_slide('B'):
                ui.label('Slide B body')
        attach()

    page_context = await capture(user)
    collapsed = element_for_text(page_context, 'Collapsed body')
    assert collapsed.hidden_reason == 'collapsed' and collapsed.section == 'Expansion: More'
    slide = element_for_text(page_context, 'Slide B body')
    assert slide.hidden_reason == 'inactive slide' and slide.section == 'Slide: B'
    assert element_for_text(page_context, 'Slide A body').hidden_reason == ''


async def test_read_inactive_sections_false_sends_only_a_summary_of_each(user: User):
    @ui.page('/')
    def page():
        tabbed_page()
        attach(read_inactive_sections=False)

    page_context = await capture(user)
    rendered = page_context.rendered
    assert 'Second tab body' not in rendered and 'cell' not in rendered and 'Collapsed body' not in rendered
    stub = element_by_label(page_context, 'Tab: Two')
    assert stub.hidden_reason == 'inactive tab' and 'Contains 1 table' in stub.description
    assert element_by_label(page_context, 'Expansion: More').hidden_reason == 'collapsed'


async def test_steps_stay_summaries_and_sections_nest_inside_a_read_tab(user: User):
    @ui.page('/')
    def page():
        with ui.tabs() as tabs:
            one = ui.tab('One')
            ui.tab('Two')
        with ui.tab_panels(tabs, value=one):
            with ui.tab_panel('One'):
                ui.label('Active body')
            with ui.tab_panel('Two'):
                ui.label('Other tab body')
                with ui.expansion('Details', value=False):
                    ui.label('Collapsed inside a tab')
        with ui.stepper():
            with ui.step('First'):
                ui.label('Step one body')
            with ui.step('Second'):
                ui.label('Step two body')
        with ui.carousel():
            with ui.carousel_slide('A'):
                ui.label('Slide A body')
            with ui.carousel_slide('B'):
                ui.label('Slide B body')
        attach()

    page_context = await capture(user)
    rendered = page_context.rendered
    assert 'Other tab body' in rendered and 'Step one body' in rendered and 'Slide B body' in rendered
    assert 'Step two body' not in rendered, 'a later step is often a stage the user has not reached'
    assert element_by_label(page_context, 'Step: Second').hidden_reason == 'inactive step'
    nested = element_for_text(page_context, 'Collapsed inside a tab')
    assert nested.hidden_reason == 'collapsed', 'the innermost reason is kept'
    assert nested.section == 'Tab: Two > Expansion: Details'


async def test_a_source_on_another_tab_slide_or_section_opens_it_when_clicked(user: User):
    async def cite(messages, page):
        cited = [next(e for e in page.elements if e.text == text) for text in ('Nested body', 'First tab body')]
        cited += [next(e for e in page.elements if e.text == text) for text in ('Collapsed body', 'Slide B body')]
        yield ' '.join(f'[ref:{element.id}]' for element in cited)

    @ui.page('/')
    def page():
        with ui.tabs() as tabs:
            one = ui.tab('One')
            ui.tab('Two')
        with ui.tab_panels(tabs, value=one):
            with ui.tab_panel('One'):
                ui.label('First tab body')
            with ui.tab_panel('Two'):
                with ui.tabs() as inner_tabs:
                    inner = ui.tab('Inner one')
                    ui.tab('Inner two')
                with ui.tab_panels(inner_tabs, value=inner):
                    with ui.tab_panel('Inner one'):
                        ui.label('Inner body')
                    with ui.tab_panel('Inner two'):
                        ui.label('Nested body')
        with ui.expansion('More', value=False):
            ui.label('Collapsed body')
        with ui.carousel():
            with ui.carousel_slide('A'):
                ui.label('Slide A body')
            with ui.carousel_slide('B'):
                ui.label('Slide B body')
        glimpse.attach(engine=cite, probe=False)

    await user.open('/')
    panel = panel_of(user)
    turn = await ask(panel, 'Where is it?')
    nested, first, more, slide = turn.view()['sources']
    assert nested['reveal'] and more['reveal'] and slide['reveal']
    assert not first['reveal'], 'it is on screen already'
    assert element_for_text(turn.page, 'Nested body').section == 'Tab: Two > Tab: Inner two'

    panel.reveal(turn.id, nested['id'])
    with user:
        outer_tabs, inner_tabs = list(ElementFilter(kind=ui.tabs))
        outer_panels, inner_panels = list(ElementFilter(kind=ui.tab_panels))
        expansion = next(iter(ElementFilter(kind=ui.expansion)))
        carousel = next(iter(ElementFilter(kind=ui.carousel)))
    assert outer_tabs.value == outer_panels.value == 'Two', 'the outer tab opens first'
    assert inner_tabs.value == inner_panels.value == 'Inner two'
    panel.reveal(turn.id, more['id'])
    assert expansion.value is True
    panel.reveal(turn.id, slide['id'])
    assert carousel.value == 'B'
    panel.reveal(turn.id, 'not-an-element')
    panel.reveal(12345, nested['id'])


async def test_visibility_policy_reachable_reads_more_and_marks_it(user: User):
    @ui.page('/')
    def page():
        tabbed_page()
        attach(visibility='reachable')

    page_context = await capture(user)
    rendered = page_context.rendered
    assert 'Second tab body' in rendered and 'cell' in rendered and 'Collapsed body' in rendered
    assert element_for_text(page_context, 'Second tab body').hidden_reason == 'inactive tab'
    assert element_for_text(page_context, 'First tab body').hidden_reason == ''
    assert 'Entries marked "not visible"' in rendered


def test_invalid_settings_fail_at_attach():
    with pytest.raises(ValueError, match='visibility'):
        glimpse.GlimpseConfig(visibility='everything')
    with pytest.raises(ValueError, match='budget'):
        glimpse.GlimpseConfig(budget=10)


async def test_table_reports_filter_sort_selection_and_hidden_columns(user: User):
    @ui.page('/')
    def page():
        table = ui.table(
            title='People',
            columns=[{'name': 'name', 'label': 'Name', 'field': 'name', 'sortable': True},
                     {'name': 'age', 'label': 'Age', 'field': 'age', 'sortable': True},
                     {'name': 'city', 'label': 'City', 'field': 'city'}],
            rows=[{'name': 'Ana', 'age': 30, 'city': 'Porto', 'internal': 'x1'},
                  {'name': 'Ben', 'age': 25, 'city': 'Lyon', 'internal': 'x2'},
                  {'name': 'Abe', 'age': 41, 'city': 'Porto', 'internal': 'x3'}],
            row_key='name', selection='single', pagination={'rowsPerPage': 2, 'sortBy': 'age', 'descending': True},
        )
        table.filter = 'porto'
        table.selected = [table.rows[0]]
        attach()

    page_context = await capture(user)
    table = element_by_label(page_context, 'People')
    assert [row['name'] for row in table.table.rows] == ['Abe', 'Ana'], 'filtered and sorted as on screen'
    assert table.table.source_rows == 3
    assert table.state['filter'] == 'porto'
    assert table.state['sorted_by'] == 'Age descending'
    assert table.state['selected'] == ['Ana']
    assert table.state['rows_per_page'] == 2
    assert all('internal' not in row for row in table.table.rows), 'keys not on screen never reach an engine'
    assert 'x1' not in page_context.rendered


async def test_aggrid_columns_nested_fields_and_groups(user: User):
    @ui.page('/')
    def page():
        ui.aggrid({
            'columnDefs': [
                {'field': 'name', 'headerName': 'Name'},
                {'headerName': 'Contact', 'children': [{'field': 'info.email', 'headerName': 'Email'}]},
                {'field': 'hiddenone', 'hide': True},
                {'headerName': 'Computed', 'valueGetter': 'data.a + 1'},
            ],
            'rowData': [{'name': 'Ana', 'info': {'email': 'a@x.io'}, 'hiddenone': 'nope'}],
        })
        attach()

    page_context = await capture(user)
    table = next(element for element in page_context.elements if element.table)
    assert table.table.columns == ['name', 'info.email']
    assert table.table.rows == [{'name': 'Ana', 'info.email': 'a@x.io'}]
    assert table.state['computed_columns_not_readable'] == ['Computed']
    assert 'nope' not in page_context.rendered


async def test_aggrid_from_pandas(user: User):
    import pandas as pd

    @ui.page('/')
    def page():
        ui.aggrid.from_pandas(pd.DataFrame({'city': ['Porto'], 'population': [230000]}))
        attach()

    table = next(element for element in (await capture(user)).elements if element.table)
    assert table.table.rows == [{'city': 'Porto', 'population': 230000}]


@pytest.mark.parametrize('data, expected_x, expected_y', [
    ([1, 2, 3], ['a', 'b', 'c'], [1, 2, 3]),
    ([{'value': 1}, {'value': 2}, {'value': 3}], ['a', 'b', 'c'], [1, 2, 3]),
    ([['a', 5], ['b', 6]], ['a', 'b'], [5, 6]),
])
async def test_echart_data_forms(user: User, data, expected_x, expected_y):
    @ui.page('/')
    def page():
        ui.echart({'xAxis': {'type': 'category', 'data': ['a', 'b', 'c']}, 'yAxis': {},
                   'series': [{'type': 'line', 'name': 'S', 'data': data}]})
        attach()

    chart = next(element for element in (await capture(user)).elements if element.kind == 'chart')
    assert chart.series[0].x == expected_x
    assert chart.series[0].y == expected_y


async def test_echart_pie_dataset_horizontal_and_preset_legend(user: User):
    @ui.page('/')
    def page():
        ui.echart({'title': {'text': 'Pie'}, 'series': [{'type': 'pie', 'data': [{'name': 'A', 'value': 3}]}]})
        ui.echart({'title': {'text': 'Rows'},
                   'dataset': {'source': [['q', 'x1', 'x2'], ['Q1', 1, 2], ['Q2', 3, 4]]},
                   'xAxis': {'type': 'category'}, 'yAxis': {},
                   'series': [{'type': 'bar'}, {'type': 'bar'}]})
        ui.echart({'title': {'text': 'Objects'},
                   'dataset': {'source': [{'m': 'Jan', 'v': 9}]},
                   'xAxis': {'type': 'category'}, 'yAxis': {},
                   'series': [{'type': 'bar', 'encode': {'x': 'm', 'y': 'v'}}]})
        ui.echart({'title': {'text': 'Sideways'}, 'xAxis': {'type': 'value'},
                   'yAxis': {'type': 'category', 'data': ['p', 'q']},
                   'series': [{'type': 'bar', 'name': 'B', 'data': [7, 8]}]})
        ui.echart({'title': {'text': 'Legend'}, 'legend': {'selected': {'Off': False}},
                   'xAxis': {'type': 'category', 'data': ['a']}, 'yAxis': {},
                   'series': [{'name': 'On', 'type': 'bar', 'data': [1]}, {'name': 'Off', 'type': 'bar', 'data': [2]}]})
        attach()

    page_context = await capture(user)
    assert element_by_label(page_context, 'Pie').series[0].x == ['A']
    rows = element_by_label(page_context, 'Rows').series
    assert [(s.name, s.x, s.y) for s in rows] == [('x1', ['Q1', 'Q2'], [1, 3]), ('x2', ['Q1', 'Q2'], [2, 4])]
    assert element_by_label(page_context, 'Objects').series[0].y == [9]
    assert element_by_label(page_context, 'Sideways').series[0].x == ['p', 'q']
    legend = element_by_label(page_context, 'Legend').series
    assert [s.hidden for s in legend] == [False, True]


BUBBLES = [[10, 200, 5], [20, 300, 9]]
COUNTRIES = ['Spain', 'Italy']
SIZED = {':symbolSize': 'v => v[2]'}
READ_BUBBLES = [('S', [10, 20], [200, 300]), ('S size', [10, 20], [5, 9])]
POPULATION = [READ_BUBBLES[0], ('S population', [10, 20], [5, 9])]
AS_OBJECTS = [dict(zip(('gdp', 'life', 'population'), row, strict=True)) for row in BUBBLES]


@pytest.mark.parametrize('options, series, expected', [
    ({}, {'data': BUBBLES, **SIZED}, READ_BUBBLES),
    ({}, {'data': [{'value': row} for row in BUBBLES], ':symbolSize': '([x, y, size]) => size'}, READ_BUBBLES),
    ({}, {'data': [{'name': name, 'value': row} for name, row in zip(COUNTRIES, BUBBLES, strict=True)], **SIZED},
     [READ_BUBBLES[0], ('S name', [10, 20], COUNTRIES), READ_BUBBLES[1]]),
    ({}, {'data': [[5, 10, 200], [9, 20, 300]], 'encode': {'x': 1, 'y': 2}, ':symbolSize': 'v => v[0]'}, READ_BUBBLES),
    ({}, {'data': BUBBLES, 'dimensions': ['gdp', 'life', 'population'], **SIZED}, POPULATION),
    ({'dataset': {'source': [['gdp', 'life', 'population'], *BUBBLES]}}, SIZED, POPULATION),
    ({'dataset': {'source': AS_OBJECTS}}, {':symbolSize': 'v => v.population'}, POPULATION),
    ({'dataset': {'source': AS_OBJECTS}}, {':symbolSize': 'v => v["population"]'}, POPULATION),
    ({'visualMap': {}}, {'data': BUBBLES}, [READ_BUBBLES[0], ('S value', [10, 20], [5, 9])]),
    ({'visualMap': [{'dimension': 1}, {'seriesIndex': 3}]}, {'data': BUBBLES}, READ_BUBBLES[:1]),
    # A column that nothing on the chart draws is not on screen, so the assistant does not get it.
    ({}, {'data': [[10, 200, 'secret'], [20, 300, 'secret']], 'symbolSize': 20}, READ_BUBBLES[:1]),
    ({'xAxis': {'data': ['9h', '10h']}, 'yAxis': {'type': 'category', 'data': ['Mon', 'Tue']}},
     {'data': [[1, 0, 5], [0, 1, 9]], **SIZED}, [('S', ['10h', '9h'], ['Mon', 'Tue']), ('S size', ['10h', '9h'], [5, 9])]),
    ({}, {'type': 'line', 'data': BUBBLES}, READ_BUBBLES[:1]),
    ({'yAxis': {'type': 'category', 'data': ['a', 'b']}}, {'type': 'bar', 'data': [[7, 'a', 1], [8, 'b', 2]]},
     [('S', ['a', 'b'], [7, 8])]),
])
async def test_echart_rows_with_more_than_x_and_y(user: User, options, series, expected):
    @ui.page('/')
    def page():
        ui.echart({'xAxis': {}, 'yAxis': {}, **options, 'series': [{'type': 'scatter', 'name': 'S', **series}]})
        attach()

    chart = next(element for element in (await capture(user)).elements if element.kind == 'chart')
    assert [(s.name, s.x, s.y) for s in chart.series] == expected
    assert {s.chart_name for s in chart.series} == {'S'}


async def test_plotly_bubble_sizes(user: User):
    @ui.page('/')
    def page():
        figure = go.Figure(go.Scatter(name='S', x=[10, 20], y=[200, 300], mode='markers', marker={'size': [5, 9]},
                                      visible='legendonly'))
        figure.add_scatter(name='Plain', x=[1], y=[2], marker={'size': 12})
        ui.plotly(figure)
        attach()

    chart = next(element for element in (await capture(user)).elements if element.kind == 'chart')
    assert [(s.name, s.x, s.y) for s in chart.series] == [*READ_BUBBLES, ('Plain', [1], [2])]
    assert [s.hidden for s in chart.series] == [True, True, False]


async def test_names_of_bubbles_are_redacted(user: User):
    @ui.page('/')
    def page():
        ui.echart({'xAxis': {}, 'yAxis': {},
                   'series': [{'type': 'scatter', 'data': [{'name': 'ana@example.com', 'value': [1, 2]}]}]})
        attach(redact=lambda text: text.replace('ana@example.com', '[email]'))

    page_context = await capture(user)
    assert 'ana@example.com' not in page_context.rendered
    assert '[email]' in page_context.rendered


DAYS = ['2026-12-28', '2026-12-29', '2026-12-30']
CANDLES = [[100, 105, 98, 107], [105, 102, 101, 106], [102, 110, 100, 111]]
READ_CANDLES = [('ACME open', DAYS, [100, 105, 102]), ('ACME close', DAYS, [105, 102, 110]),
                ('ACME low', DAYS, [98, 101, 100]), ('ACME high', DAYS, [107, 106, 111])]
DATED = [[day, *row] for day, row in zip(DAYS, CANDLES, strict=True)]
HEADER = ['day', 'open', 'close', 'low', 'high']


@pytest.mark.parametrize('axis, options, series', [
    ({'type': 'category', 'data': DAYS}, {}, {'data': CANDLES}),
    ({'data': DAYS}, {}, {'data': [{'value': row, 'name': 'tip'} for row in CANDLES]}),
    ({'type': 'time'}, {}, {'data': DATED}),
    ({'type': 'category', 'data': DAYS}, {},
     {'data': [[index, *row] for index, row in enumerate(CANDLES)], 'encode': {'x': 0, 'y': [1, 2, 3, 4]}}),
    ({'type': 'category'}, {'dataset': {'source': DATED}}, {'encode': {'x': 0, 'y': [1, 2, 3, 4]}}),
    ({'type': 'category'}, {'dataset': {'source': [HEADER, *DATED]}}, {}),
    ({'type': 'category'}, {'dataset': {'source': [HEADER, *DATED]}}, {'encode': {'x': 'day', 'y': HEADER[1:]}}),
    ({'type': 'category'}, {'dataset': [{'id': 'other', 'source': [['x'], [1]]}, {
        'id': 'prices', 'source': [dict(zip(HEADER, row, strict=True)) for row in DATED]}]},
     {'datasetId': 'prices', 'encode': {'x': 'day', 'y': HEADER[1:]}}),
])
async def test_echart_candlestick_shapes(user: User, axis, options, series):
    @ui.page('/')
    def page():
        ui.echart({'xAxis': axis, 'yAxis': {}, **options, 'series': [{'type': 'candlestick', 'name': 'ACME', **series}]})
        attach()

    chart = next(element for element in (await capture(user)).elements if element.kind == 'chart')
    assert [(s.name, s.x, s.y) for s in chart.series] == READ_CANDLES
    assert {s.chart_name for s in chart.series} == {'ACME'}


async def test_echart_boxplots_gaps_and_a_line_beside_candles(user: User):
    @ui.page('/')
    def page():
        ui.echart({'title': {'text': 'Boxes'}, 'xAxis': {'type': 'value'}, 'yAxis': {'type': 'category', 'data': ['a', 'b']},
                   'series': [{'type': 'boxplot', 'name': 'Delay', 'data': [[1, 2, 3, 4, 5], '-']}]})
        # The browser computes these boxes, so the raw samples must not be read as boxes.
        ui.echart({'title': {'text': 'Computed'}, 'xAxis': {'type': 'category'}, 'yAxis': {},
                   'dataset': [{'source': [[850, 740, 900], [960, 940, 880]]}, {'transform': {'type': 'boxplot'}}],
                   'series': [{'type': 'boxplot', 'name': 'Speed', 'datasetIndex': 1}]})
        ui.echart({'title': {'text': 'Both'}, 'legend': {'selected': {'ACME': False}}, 'xAxis': {'type': 'category'},
                   'yAxis': {}, 'dataset': {'source': [[*row, 7] for row in DATED]},
                   'series': [{'type': 'candlestick', 'name': 'ACME'}, {'type': 'bar', 'name': 'Volume'}]})
        attach()

    page_context = await capture(user)
    boxes = element_by_label(page_context, 'Boxes').series
    assert [(s.name, s.x, s.y) for s in boxes] == [
        (f'Delay {part}', ['a', 'b'], [value, None])
        for part, value in (('min', 1), ('Q1', 2), ('median', 3), ('Q3', 4), ('max', 5))]
    assert [(s.name, s.y) for s in element_by_label(page_context, 'Computed').series] == [('Speed', [])]
    both = element_by_label(page_context, 'Both').series
    assert [(s.name, s.x, s.y) for s in both] == [*READ_CANDLES, ('Volume', DAYS, [7, 7, 7])]
    assert [s.hidden for s in both] == [True] * 4 + [False]


async def test_plotly_candlestick_ohlc_and_box(user: User):
    import pandas as pd

    prices = dict(zip(('open', 'close', 'low', 'high'), zip(*CANDLES, strict=True), strict=True))

    @ui.page('/')
    def page():
        frame = pd.DataFrame(prices, index=pd.to_datetime(DAYS))
        ui.plotly(go.Figure(go.Candlestick(name='ACME', x=frame.index, open=frame.open, high=frame.high, low=frame.low,
                                           close=frame.close), layout={'title': {'text': 'Candles'}}))
        ui.plotly({'data': [{'type': 'ohlc', 'name': 'ACME', 'x': DAYS, **prices, 'visible': 'legendonly'}],
                   'layout': {'title': 'Bars'}})
        ui.plotly({'data': [{'type': 'box', 'name': 'Delay', 'x': ['a'], 'q1': [2], 'median': [3], 'q3': [4]},
                            {'type': 'box', 'name': 'Samples', 'y': [1, 2, 3]}], 'layout': {'title': 'Boxes'}})
        attach()

    page_context = await capture(user)
    candles = element_by_label(page_context, 'Candles').series
    assert [(s.name, s.y) for s in candles] == [(name, y) for name, _, y in READ_CANDLES]
    assert all([str(x)[:10] for x in s.x] == DAYS for s in candles), candles[0].x
    bars = element_by_label(page_context, 'Bars').series
    assert [(s.name, s.x, s.y) for s in bars] == READ_CANDLES and all(s.hidden for s in bars)
    boxes = element_by_label(page_context, 'Boxes').series
    assert [(s.name, s.x, s.y) for s in boxes] == [
        ('Delay Q1', ['a'], [2]), ('Delay median', ['a'], [3]), ('Delay Q3', ['a'], [4]), ('Samples', None, [1, 2, 3])]


def test_browser_state_covers_every_part_of_a_candlestick():
    from glimpse.adapters.nicegui.probe import apply_echart_state, apply_plotly_state

    def chart():
        parts = [glimpse.Series(name=name, x=list(x), y=list(y), part_of='ACME') for name, x, y in READ_CANDLES]
        line = glimpse.Series(name='Volume', x=DAYS, y=[7, 8, 9])
        return glimpse.ElementSnapshot(id='chart-1', kind='chart', series=[*parts, line]), [parts, [line]]

    snapshot, _ = chart()
    apply_echart_state(snapshot, {'legend': {'Volume': False}, 'zoom': {
        'start': 50, 'end': 100, 'startValue': 1, 'endValue': 2}}, 'category', [])
    assert [s.hidden for s in snapshot.series] == [False] * 4 + [True]
    assert all(s.x == DAYS[1:] and s.total_points == 3 for s in snapshot.series)
    snapshot, _ = chart()
    apply_echart_state(snapshot, {'legend': {'ACME': False}}, 'category', [])
    assert [s.hidden for s in snapshot.series] == [True] * 4 + [False]
    assert 'Hidden by the user: ACME\n' in glimpse.text_serializer(glimpse.PageContext('/', '', [snapshot]), glimpse.Detail())

    snapshot, traces = chart()
    apply_plotly_state(snapshot, {'visible': [True, 'legendonly'], 'range': ['2026-12-28 12:00', '2026-12-29 12:00']}, [],
                       traces)
    assert [s.hidden for s in snapshot.series] == [False] * 4 + [True]
    assert all(s.x == DAYS[1:2] for s in snapshot.series)


def zoomed(x, apply, y=None):
    """The positions in the data of the points that are left after a zoom."""
    series = [glimpse.Series(name=name, x=None if x is None else list(x), y=list(range(len(y or x))), part_of='S')
              for name in ('S', 'S size')]
    snapshot = glimpse.ElementSnapshot(id='chart-1', kind='chart', series=series)
    apply(snapshot)
    assert series[0].y == series[1].y and series[0].x == series[1].x, 'sizes must stay with their points'
    assert series[0].total_points == len(y or x)
    assert x is None or series[0].x == [x[index] for index in series[0].y]
    return series[0].y


# The browser of the user is in New York, 300 minutes behind UTC: from 2 December 00:00 to 5 December 00:00 there.
NEW_YORK = {'startValue': 1796187600000, 'endValue': 1796446800000, 'offsets': [300, 300]}


@pytest.mark.parametrize('axis_type, categories, x, zoom, expected', [
    ('value', None, [10, 50, 20, None, 7], {'startValue': 9, 'endValue': 25}, [0, 2]),
    ('value', None, [10, 50, 20], {'startValue': 60, 'endValue': 70}, []),
    ('log', None, [10, 50, 20], {'startValue': 9, 'endValue': 25}, [0, 2]),
    ('category', ['a', 'b', 'c', 'd'], list('cadbacda'), {'startValue': 1, 'endValue': 2}, [0, 3, 5]),
    ('category', [{'value': 'a'}, {'value': 'b'}], ['b', 'a', 'b'], {'startValue': 1, 'endValue': 1}, [0, 2]),
    ('category', None, list('cadbacda'), {'startValue': 1, 'endValue': 2}, [1, 2, 4, 6, 7]),
    ('category', ['Mon', 'Mon', 'Tue'], ['Mon', 'Mon', 'Tue'], {'startValue': 1, 'endValue': 2}, [1, 2]),
    ('time', None, ['2026-12-03', '2026/12/1', '2026-12-20', '2026-12-04 23:30', '2026-12-02T04:59:00Z',
                    '2026-12-02T00:00:00-05:00', 1796187600000, dt.datetime(2026, 12, 5, 0, 1), None], NEW_YORK, [0, 3, 5, 6]),
    # A date that Glimpse cannot read: the percentage of the axis is all there is.
    ('time', None, ['3 Dec', '1 Dec', '20 Dec', '4 Dec', '2 Dec'], {**NEW_YORK, 'start': 50, 'end': 100}, [2, 3, 4]),
])
def test_echart_zoom_keeps_only_the_points_inside_it(axis_type, categories, x, zoom, expected):
    from glimpse.adapters.nicegui.probe import apply_echart_state

    state = {'zoom': {'start': 10, 'end': 60, **zoom}}
    assert zoomed(x, lambda snapshot: apply_echart_state(snapshot, state, axis_type, [], categories)) == expected


@pytest.mark.parametrize('x, state, expected', [
    ([10, 50, 20, None, 7], {'range': [9, 25]}, [0, 2]),
    (['2026-12-03T18:00:00', '2026-12-01T00:00:00', '2026-12-20', '2026-12-03T06:00:00', None],
     {'range': ['2026-12-01', '2026-12-03 12:00']}, [1, 3]),
    (list('cadbacda'), {'range': [0.5, 2.5], 'categories': ['b', 'c']}, [0, 3, 5]),
    ([2025.0, 2027.0, 2026.0], {'range': [-0.5, 1.5], 'categories': [2025, 2026]}, [0, 2]),
    (list('cadbacda'), {'range': [0.5, 2.5]}, [1, 2, 4, 6, 7]),
])
def test_plotly_zoom_keeps_only_the_points_inside_it(x, state, expected):
    from glimpse.adapters.nicegui.probe import apply_plotly_state

    assert zoomed(x, lambda snapshot: apply_plotly_state(snapshot, state, [], [snapshot.series])) == expected


def window(start, end, kind='value', **more):
    return {'start': 10, 'end': 60, 'startValue': start, 'endValue': end, 'type': kind, **more}


def scatter_and_line():
    """A scatter chart with sizes, and a line, which can cross the view between points outside it."""
    points = {'x': [10, 50, 20, 21], 'part_of': 'S'}
    groups = [[glimpse.Series(name='S', y=[5, 6, 30, 7], **points), glimpse.Series(name='S size', y=[0, 1, 2, 3], **points)],
              [glimpse.Series(name='L', x=[10, 50, 20, 21], y=[5, 6, 30, 7])]]
    snapshot = glimpse.ElementSnapshot(id='chart-1', kind='chart', series=[item for group in groups for item in group])
    return snapshot, groups


@pytest.mark.parametrize('zoom, zoom_y, horizontal, sizes, line, text', [
    (window(9, 25), window(4, 9.5), False, [0, 3], [5, 30, 7], '10% to 60% of the axis, y axis from 4 to 9.5'),
    (None, window(4, 9.5), False, [0, 1, 3], [5, 6, 30, 7], 'y axis from 4 to 9.5'),
    ({'start': 0, 'end': 100}, {'start': 0, 'end': 100}, False, [0, 1, 2, 3], [5, 6, 30, 7], None),
    # On a horizontal chart, a series' x is on the y axis.
    (window(4, 9.5), window(9, 25), True, [0, 3], [5, 30, 7], '10% to 60% of the axis, x axis from 4 to 9.5'),
    (None, window(0, 1, 'time'), False, [], [5, 6, 30, 7], '10% to 60% of the y axis'),
    (None, window('bad', None), False, [0, 1, 2, 3], [5, 6, 30, 7], '10% to 60% of the y axis'),
])
def test_echart_zoom_on_the_other_axis_leaves_out_points_but_not_lines(zoom, zoom_y, horizontal, sizes, line, text):
    from glimpse.adapters.nicegui.probe import apply_echart_state

    snapshot, groups = scatter_and_line()
    state = {'zoom': zoom, 'zoom_y': zoom_y, 'points': [{'x': zoom, 'y': zoom_y}]}
    apply_echart_state(snapshot, state, 'value', [], None, horizontal, groups)
    assert snapshot.series[1].y == sizes and snapshot.series[2].y == line
    assert snapshot.series[0].y == [[5, 6, 30, 7][index] for index in sizes]
    assert snapshot.state.get('zoom') == text


@pytest.mark.parametrize('state, sizes, line, text', [
    ({'range': [9, 25], 'points': [{'range': [4, 9.5]}, None]}, [0, 3], [5, 30, 7],
     'x axis from 9 to 25, y axis from 4 to 9.5'),
    ({'range': None, 'points': [{'range': [4, 9.5]}, None]}, [0, 1, 3], [5, 6, 30, 7], 'y axis from 4 to 9.5'),
    # The app's own range, with every point in it.
    ({'range': None, 'points': [{'range': [0, 100]}, None]}, [0, 1, 2, 3], [5, 6, 30, 7], None),
    ({'range': None, 'points': 'bad'}, [0, 1, 2, 3], [5, 6, 30, 7], None),
])
def test_plotly_box_zoom_leaves_out_points_but_not_lines(state, sizes, line, text):
    from glimpse.adapters.nicegui.probe import apply_plotly_state

    snapshot, groups = scatter_and_line()
    apply_plotly_state(snapshot, state, [], groups)
    assert snapshot.series[1].y == sizes and snapshot.series[2].y == line
    assert snapshot.state.get('zoom') == text


@pytest.mark.parametrize('series', [
    {'type': 'heatmap', 'coordinateSystem': 'geo', 'data': [[-3.7, 40.4, 5]]},
    {'type': 'radar', 'data': [{'name': 'Team', 'value': [1, 2, 3]}]},
    {'type': 'sankey', 'data': [{'name': 'a'}, {'name': 'b'}], 'links': [{'source': 'a', 'target': 'b', 'value': 1}]},
    {'type': 'treemap', 'data': [{'name': 'a', 'value': 3, 'children': [{'name': 'b', 'value': 3}]}]},
    {'type': 'bar3D', 'data': [[0, 0, 5]]},
    {'type': 'boxplot', 'datasetIndex': 1},
])
async def test_echart_series_that_text_cannot_hold_are_left_to_an_image(user: User, series):
    @ui.page('/')
    def page():
        ui.echart({'dataset': [{'source': [[850, 740], [960, 940]]}, {'transform': {'type': 'boxplot'}}],
                   'series': [{'name': 'S', **series}]})
        attach()

    chart = next(element for element in (await capture(user)).elements if element.kind == 'chart')
    assert not chart.readable and chart.has_unreadable_part
    assert [(s.name, s.kind, s.y, s.readable) for s in chart.series] == [('S', series['type'], [], False)]


GRID = [('Load Noon', ['Mon', 'Tue'], [30, 35]), ('Load Evening', ['Mon', 'Tue'], [22, None])]


@pytest.mark.parametrize('axes, options, series', [
    ((['Mon', 'Tue'], ['Noon', 'Evening']), {}, {'data': [[0, 0, 30], [1, 0, 35], [0, 1, 22], [1, 1, '-']]}),
    ((['Mon', 'Tue'], ['Noon', 'Evening']), {},
     {'data': [{'value': ['Tue', 'Noon', 35]}, {'value': ['Mon', 'Noon', 30]}, {'value': ['Mon', 'Evening', 22]}]}),
    ((None, None), {'dataset': {'source': [['v', 'day', 'time'], [30, 'Mon', 'Noon'], [35, 'Tue', 'Noon'], [22, 'Mon', 'Evening']],
                                'sourceHeader': True}}, {'encode': {'x': 'day', 'y': 'time', 'value': 'v'}}),
])
async def test_echart_heatmaps_are_read_by_row_and_offer_an_image(user: User, axes, options, series):
    @ui.page('/')
    def page():
        x, y = ({'type': 'category', **({'data': data} if data else {})} for data in axes)
        ui.echart({'xAxis': x, 'yAxis': y, **options, 'series': [{'type': 'heatmap', 'name': 'Load', **series}]})
        attach()

    chart = next(element for element in (await capture(user)).elements if element.kind == 'chart')
    assert [(s.name, s.x, s.y) for s in chart.series] == GRID
    assert chart.readable and chart.needs_image and not chart.has_unreadable_part
    assert {s.chart_name for s in chart.series} == {'Load'}


async def test_plotly_heatmaps_are_read_by_row_unless_they_are_pictures(user: User):
    import numpy as np

    def plot(title, **trace):
        ui.plotly({'data': [{'type': 'heatmap', 'name': 'Load', **trace}], 'layout': {'title': title}})

    @ui.page('/')
    def page():
        plot('Lists', x=['Mon', 'Tue'], y=['Noon', 'Evening'], z=[[30, 35], [22, None]])
        ui.plotly(go.Figure(go.Heatmap(name='Load', x=['Mon', 'Tue'], z=np.array([[30, 35], [22, 27]])),
                            layout={'title': {'text': 'NumPy'}}))
        plot('Edges', x=[0, 1, 2], z=[[30, 35]])
        plot('Picture', z=[[1, 2]] * 51)
        attach()

    page_context = await capture(user)
    assert [(s.name, s.x, s.y) for s in element_by_label(page_context, 'Lists').series] == GRID
    assert [(s.name, s.x, s.y) for s in element_by_label(page_context, 'NumPy').series] == [
        ('Load row 0', ['Mon', 'Tue'], [30, 35]), ('Load row 1', ['Mon', 'Tue'], [22, 27])]
    for title in ('Edges', 'Picture'):
        assert not element_by_label(page_context, title).readable, title
    assert all(element_by_label(page_context, title).needs_image for title in ('Lists', 'NumPy', 'Edges', 'Picture'))


async def test_charts_with_exact_values_stay_readable_and_a_mixed_chart_keeps_its_line(user: User):
    @ui.page('/')
    def page():
        ui.echart({'title': {'text': 'Flat'}, 'series': [{'type': 'treemap', 'data': [{'name': 'a', 'value': 3}]}]})
        ui.echart({'title': {'text': 'Calendar'}, 'calendar': {'range': '2026-12'},
                   'series': [{'type': 'heatmap', 'coordinateSystem': 'calendar', 'data': [['2026-12-28', 4]]}]})
        ui.echart({'title': {'text': 'Empty'}, 'xAxis': {}, 'yAxis': {}, 'series': [{'type': 'line', 'data': []}]})
        ui.plotly({'data': [{'type': 'contour', 'name': 'Heat', 'z': [[1, 2], [3, 4]]},
                            {'type': 'scatter', 'name': 'Line', 'x': ['a', 'b'], 'y': [1, 2]}], 'layout': {'title': 'Mixed'}})
        ui.plotly({'data': [{'type': 'scatterpolar', 'r': [1], 'theta': [90]}], 'layout': {'title': 'Polar'}})
        attach()

    page_context = await capture(user)
    flat, calendar = element_by_label(page_context, 'Flat'), element_by_label(page_context, 'Calendar')
    assert (flat.series[0].x, flat.series[0].y) == (['a'], [3])
    assert (calendar.series[0].x, calendar.series[0].y) == (['2026-12-28'], [4])
    assert not any(element_by_label(page_context, name).needs_image for name in ('Flat', 'Calendar', 'Empty'))
    mixed = element_by_label(page_context, 'Mixed')
    assert mixed.readable and mixed.has_unreadable_part
    assert [s.name for s in mixed.points] == ['Line']
    assert not element_by_label(page_context, 'Polar').readable


async def test_plotly_figure_dict_numpy_and_binary_encoding(user: User):
    import numpy as np

    @ui.page('/')
    def page():
        ui.plotly(go.Figure(go.Scatter(name='NumPy', x=np.array([1.5, 2.5]), y=np.array([3, 4])),
                            layout={'title': {'text': 'Numbers'}, 'xaxis': {'title': {'text': 'Time'}}}))
        ui.plotly({'data': [{'type': 'bar', 'name': 'Plain', 'x': ['a'], 'y': [1]},
                            {'type': 'bar', 'name': 'Off', 'x': ['a'], 'y': [2], 'visible': 'legendonly'}],
                   'layout': {'title': 'Dict figure'}})
        # How Plotly encodes numpy arrays when serializing.
        ui.plotly({'data': [{'type': 'scatter', 'name': 'Binary',
                             'y': {'dtype': 'i2', 'bdata': 'AQACAAMA'}}], 'layout': {'title': 'Encoded'}})
        ui.plotly({'data': [{'type': 'pie', 'labels': ['A', 'B'], 'values': [1, 2]}], 'layout': {'title': 'Pie'}})
        attach()

    page_context = await capture(user)
    numbers = element_by_label(page_context, 'Numbers')
    assert numbers.series[0].x == [1.5, 2.5] and numbers.series[0].y == [3, 4]
    assert numbers.state['x_axis'] == 'Time'
    plain = element_by_label(page_context, 'Dict figure').series
    assert plain[0].y == [1] and plain[1].hidden
    assert element_by_label(page_context, 'Encoded').series[0].y == [1, 2, 3]
    assert element_by_label(page_context, 'Pie').series[0].x == ['A', 'B']


async def test_pyplot_is_read_when_matplotlib_is_used(user: User):
    @ui.page('/')
    def page():
        with ui.pyplot() as figure:
            import matplotlib.pyplot as plt

            plt.plot([1, 2], [3, 4], label='Line A')
            plt.title('Matplotlib chart')
        assert figure
        attach()

    chart = element_by_label(await capture(user), 'Matplotlib chart')
    assert chart.series[0].name == 'Line A' and chart.series[0].y == [3, 4]


async def test_widgets_with_no_readable_data_say_so(user: User):
    @ui.page('/')
    def page():
        ui.label('Site map')
        ui.leaflet()
        ui.image('https://example.test/picture.png?token=abc')
        attach()

    page_context = await capture(user)
    site_map = next(element for element in page_context.elements if element.kind == 'map')
    assert not site_map.readable and site_map.label == 'Site map'
    assert 'no readable data' in page_context.rendered
    assert 'token=abc' not in page_context.rendered, 'image URLs can carry credentials'


async def test_sensitive_inputs_are_withheld_by_default(user: User):
    @ui.page('/')
    def page():
        ui.input('Plain', value='ok')
        ui.input('Hidden type', value='v1', password=True)
        ui.input('Revealed one', value='v2', password=True, password_toggle_button=True)
        ui.input('API key', value='v3')
        ui.input('Credit card', value='v4')
        ui.input('Autocomplete', value='v5').props('autocomplete=current-password')
        ui.input('Custom', value='v6')
        attach(exclude_fields=['custom'])

    page_context = await capture(user)
    values = {e.label: e.value for e in page_context.elements if e.has_value}
    assert values['Plain'] == 'ok'
    for label in ('Hidden type', 'Revealed one', 'API key', 'Credit card', 'Autocomplete', 'Custom'):
        assert values[label] == '[withheld]', label
    for secret in ('v1', 'v2', 'v3', 'v4', 'v5', 'v6'):
        assert f'= {secret}' not in page_context.rendered


async def test_exclude_fields_removes_table_columns_everywhere(user: User):
    import re

    @ui.page('/')
    def page():
        ui.table(columns=[{'name': 'n', 'label': 'Name', 'field': 'n'},
                          {'name': 's', 'label': 'Salary', 'field': 's'},
                          {'name': 'p', 'label': 'Password', 'field': 'p'}],
                 rows=[{'n': 'Ana', 's': 5000, 'p': 'pw1'}])
        ui.aggrid({'columnDefs': [{'field': 'n'}, {'field': 'home_salary'}],
                   'rowData': [{'n': 'Ben', 'home_salary': 6000}]})
        attach(exclude_fields=[re.compile('salary', re.I)], serializer=glimpse.json_serializer)

    page_context = await capture(user)
    tables = [element for element in page_context.elements if element.table]
    assert tables[0].table.columns == ['n'] and tables[1].table.columns == ['n']
    assert tables[0].state['withheld_columns'] == 2
    for secret in ('5000', '6000', 'pw1'):
        assert secret not in page_context.rendered, 'also when a custom serializer dumps whole rows'
    assert page_context.rendered.startswith('{'), 'the serializer is swappable'


async def test_describe_and_exclude(user: User):
    @ui.page('/')
    def page():
        glimpse.describe(ui.label('KPI'), id='kpi', description='Net of refunds', value={'target': 5})
        with ui.card() as card:
            ui.label('Plain card text')
        glimpse.describe(card, description='A card about refunds')
        with ui.card() as secret:
            ui.label('Top secret')
        glimpse.exclude(secret)
        attach()

    page_context = await capture(user)
    kpi = page_context.element('kpi')
    assert kpi.description == 'Net of refunds' and kpi.extra == {'target': 5}
    assert 'A card about refunds' in page_context.rendered and 'Plain card text' in page_context.rendered
    assert 'Top secret' not in page_context.rendered
    assert any('withheld' in note for note in page_context.notes)


async def test_custom_extractor_teaches_glimpse_a_new_widget(user: User):
    class Gauge(ui.element):
        def __init__(self, reading: int) -> None:
            super().__init__('div')
            self.reading = reading

    def read_gauge(element, walker):
        return glimpse.ElementSnapshot(id=f'gauge-{element.id}', kind='gauge', label='Gauge', has_value=True,
                                       value=element.reading)

    glimpse.register_extractor(Gauge, read_gauge)

    @ui.page('/')
    def page():
        Gauge(73)
        attach()

    assert element_by_label(await capture(user), 'Gauge').value == 73


async def test_refreshable_content_is_read_live(user: User):
    state = {'count': 1}

    @ui.page('/')
    def page():
        @ui.refreshable
        def counter():
            ui.label(f'Count is {state["count"]}')

        counter()
        glimpse.describe(ui.button('Bump', on_click=lambda: (state.update(count=2), counter.refresh())), id='bump')
        attach()

    await user.open('/')
    panel = panel_of(user)
    assert 'Count is 1' in (await ask(panel, 'What is on this page?')).page.rendered
    user.find('Bump').click()
    assert 'Count is 2' in (await ask(panel, 'What is on this page?')).page.rendered


async def test_snapshot_is_built_when_the_user_asks_not_before(user: User):
    """CAP-4: the snapshot reflects the moment of asking, so changes since then are not missed."""
    calls = []

    @ui.page('/')
    def page():
        label = ui.label('Before')
        ui.button('Change', on_click=lambda: label.set_text('After'))
        attach()
        calls.append(label)

    await user.open('/')
    panel = panel_of(user)
    assert panel.session.turns == []
    user.find('Change').click()
    assert 'After' in (await ask(panel, 'Now?')).page.rendered


async def test_every_nicegui_class_is_dispatched_on_purpose():
    """A NiceGUI upgrade can add a ValueElement subclass that is not an input. This makes that visible."""
    import inspect

    from nicegui.element import Element
    from nicegui.elements.mixins.value_element import ValueElement

    from glimpse.adapters.nicegui.capture import CONTAINER_CLASSES
    from glimpse.adapters.nicegui.extractors import REGISTRY, SKIPPED

    switching = {'TabPanels', 'Stepper', 'Carousel', 'Expansion', 'Dialog', 'Menu', 'Drawer', 'LeftDrawer',
                 'RightDrawer', 'Tabs'}
    real_inputs = {
        'Checkbox', 'CodeMirror', 'ColorInput', 'ColorPicker', 'Date', 'DateInput', 'Editor', 'Input', 'InputChips',
        'Knob', 'Number', 'Pagination', 'Radio', 'Range', 'Rating', 'Select', 'Slider', 'Switch', 'Textarea', 'Time',
        'TimeInput', 'Toggle', 'ChoiceElement', 'Codemirror', 'Chip', 'Popup',
    }
    unknown = set()
    for name in dir(ui):
        cls = getattr(ui, name)
        if inspect.isclass(cls) and issubclass(cls, ValueElement):
            known = cls.__name__ in switching | real_inputs | CONTAINER_CLASSES | SKIPPED | set(REGISTRY)
            if not known:
                unknown.add(cls.__name__)
    assert not unknown, f'decide how to read these ValueElement classes: {unknown}'
    assert issubclass(ui.element, Element)
