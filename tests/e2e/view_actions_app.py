"""Built-in view actions in a real browser. A scripted engine calls them by name, as a model would.

Ask "<action> <json arguments>" to call one, for example: filter_table {"column": "Amount", ...}.
The element_id is filled in from the kind of element the action needs.
"""

import json

import plotly.graph_objects as go
from nicegui import ui

import glimpse
from glimpse.tools import ToolInputError

REGIONS = ['EMEA', 'Americas', 'APAC']
DAYS = ['Mon 21 Dec', 'Tue 22 Dec', 'Wed 23 Dec', 'Thu 24 Dec', 'Fri 25 Dec', 'Sat 26 Dec', 'Sun 27 Dec']


DATES = [f'2026-12-{day}' for day in range(21, 28)]
CANDLES = [[100 + i, 105 + i, 98 + i, 107 + i] for i in range(7)]
"""ECharts' order: open, close, low, high."""


async def scripted(messages, page):
    name, _, raw = messages[-1].content.split('The user asks: ')[-1].partition(' ')
    arguments = json.loads(raw or '{}')
    tool = next((tool for tool in page.tools if tool.name == name), None)
    if tool is None:
        yield f'NO TOOL {name}'
        return
    if 'element_id' in tool.parameters['properties'] and 'element_id' not in arguments:
        arguments['element_id'] = tool.parameters['properties']['element_id']['enum'][arguments.pop('pick', 0)]
    try:
        yield (await tool.run(arguments)).split('\n\n')[0]
    except ToolInputError as error:
        yield f'ERROR {error}'


@ui.page('/')
def page() -> None:
    counts = {'filterChanged': 0, 'legendselectchanged': 0, 'datazoom': 0, 'moveend': 0}
    events = ui.label().classes('events')

    def count(name: str) -> None:
        counts[name] += 1
        events.text = json.dumps(counts)

    count_label = events
    count_label.text = json.dumps(counts)
    with ui.tabs() as tabs:
        charts_tab = ui.tab('Charts')
        orders_tab = ui.tab('Orders')
    with ui.tab_panels(tabs, value=charts_tab).classes('w-full'):
        with ui.tab_panel(charts_tab):
            trend = ui.echart({
                'title': {'text': 'Revenue'}, 'legend': {}, 'dataZoom': [{'type': 'slider'}],
                'xAxis': {'type': 'category', 'data': [f'M{i}' for i in range(12)]}, 'yAxis': {'type': 'value'},
                'series': [{'name': 'Revenue', 'type': 'line', 'data': list(range(12))},
                           {'name': 'Cost', 'type': 'line', 'data': list(range(0, 24, 2))}],
            }).classes('w-96 h-64')
            ui.plotly(go.Figure([go.Bar(name='North', x=['A', 'B'], y=[1, 2]),
                                 go.Bar(name='South', x=['A', 'B'], y=[3, 4])])).classes('w-96 h-64')
            # No dataZoom: zoom_chart adds a hidden one, and Undo takes it away.
            ui.echart({
                'title': {'text': 'Stock'},
                'xAxis': {'type': 'category', 'data': DAYS}, 'yAxis': {'type': 'value'},
                'series': [{'name': 'Stock', 'type': 'line', 'data': list(range(7))}],
            }).classes('w-96 h-64')
            ui.plotly(go.Figure([go.Scatter(name='Visits', x=[f'2026-12-{day:02d}' for day in range(1, 31)],
                                            y=list(range(30)))])).classes('w-96 h-64')
            ui.echart({
                'title': {'text': 'Prices'}, 'legend': {}, 'xAxis': {'type': 'category', 'data': DAYS},
                'yAxis': {'scale': True},
                'series': [{'name': 'ACME', 'type': 'candlestick', 'data': CANDLES}],
            }).classes('w-96 h-64')
            ui.plotly(go.Figure([
                go.Candlestick(name='Fund', x=DATES, open=[row[0] for row in CANDLES], close=[row[1] for row in CANDLES],
                               low=[row[2] for row in CANDLES], high=[row[3] for row in CANDLES]),
                go.Scatter(name='Average', x=DATES, y=list(range(7)))])).classes('w-96 h-64')
            ui.label('Depots')
            depots = ui.leaflet(center=(40.4, -3.7), zoom=5).classes('w-96 h-64')
        with ui.tab_panel(orders_tab):
            grid = ui.aggrid({'columnDefs': [{'field': 'order', 'headerName': 'Order'},
                                             {'field': 'region', 'headerName': 'Region', 'filter': True},
                                             {'field': 'amount', 'headerName': 'Amount',
                                              'filter': 'agNumberColumnFilter'}],
                              'rowData': [{'order': f'SO-{1000 + i}', 'region': REGIONS[i % 3], 'amount': 100 + i}
                                          for i in range(30)]}).classes('h-64')
    grid.on('filterChanged', lambda: count('filterChanged'))
    trend.on('chart:legendselectchanged', lambda: count('legendselectchanged'))
    trend.on('chart:datazoom', lambda: count('datazoom'))
    depots.on('map-moveend', lambda: count('moveend'))
    glimpse.attach(engine=scripted, view_actions=True, open=True)


ui.run()
