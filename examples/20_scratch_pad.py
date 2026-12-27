"""Scratch pad: the assistant builds charts, tables and reports on the page.

Run:    python examples/20_scratch_pad.py

The chat panel is too narrow for a chart. So this page gives the assistant an
empty area, with scratch_pad=, and it fills it when you ask:

1. Ask "Plot sales by month". The Analysis tab opens with the chart.
2. Ask "Make it a line chart, one line per region". The same chart changes.
3. Ask "Show the top 5 customers", then remove an item, or press Clear.
4. Filter the Orders grid, and ask for a chart again: it uses the rows you see,
   and says so under its title.

The model chooses the data, the calculation and the kind of chart. Glimpse
computes the values from the page, so the numbers in a chart are never the
model's own.

With an API key, a model does this for any request. Without one, a small demo
engine understands the three requests above.
"""

import datetime
import random

from nicegui import ui

import glimpse
from glimpse.engines import detect_model

REGIONS = ['EMEA', 'Americas', 'APAC']
CUSTOMERS = ['Acme', 'Globex', 'Initech', 'Umbrella', 'Hooli', 'Stark', 'Wayne', 'Soylent']


def make_orders() -> list[dict]:
    rng = random.Random(7)
    start = datetime.date(2026, 1, 1)
    return [{'order': f'SO-{1000 + i}', 'date': (start + datetime.timedelta(days=i)).isoformat(), 'region': REGIONS[i % 3],
             'customer': rng.choice(CUSTOMERS), 'amount': rng.randint(50, 900)} for i in range(240)]


async def demo_engine(messages: list[glimpse.Message], page: glimpse.PageContext):
    """Understands three requests without a model, and calls the pad's tools through page.tools like any engine."""
    question = messages[-1].content.rsplit('The user asks: ', 1)[-1].lower()
    tools = {tool.name: tool for tool in page.tools}
    orders = next(element for element in page.elements if element.table and 'order' in element.table.columns)
    charts = [element.id for element in page.elements if element.id.startswith('pad-') and element.kind == 'chart']
    chart = {'element_id': orders.id, 'x': 'Date', 'y': ['Amount'], 'operation': 'sum', 'period': 'month'}
    if 'top 5' in question:
        await tools['pad_table'].run({'element_id': orders.id, 'title': 'Top 5 customers', 'group_by': ['Customer'],
                                      'columns': ['Amount'], 'operation': 'sum', 'order': 'high_to_low', 'limit': 5})
        yield 'The five customers with the highest sales are on the Analysis tab.'
    elif 'line' in question and charts:
        await tools['pad_chart'].run({**chart, 'chart': 'line', 'title': 'Sales by month and region', 'split_by': 'Region',
                                      'replaces': charts[-1]})
        yield f'The chart now has one line per region [ref:{charts[-1]}].'
    elif 'month' in question:
        await tools['pad_chart'].run({**chart, 'chart': 'bar', 'title': 'Sales by month'})
        yield 'Sales by month are on the Analysis tab.'
    else:
        yield ('In demo mode I understand "Plot sales by month", "Make it a line chart, one line per region" and '
               '"Show the top 5 customers".')


@ui.page('/')
def orders_page() -> None:
    ui.label('Orders').classes('text-h4')
    with ui.tabs() as tabs:
        orders_tab = ui.tab('Orders')
        analysis_tab = ui.tab('Analysis')
    with ui.tab_panels(tabs, value=orders_tab).classes('w-full'):
        with ui.tab_panel(orders_tab):
            grid = ui.aggrid({
                'columnDefs': [
                    {'field': 'order', 'headerName': 'Order'},
                    {'field': 'date', 'headerName': 'Date'},
                    {'field': 'region', 'headerName': 'Region', 'filter': True},
                    {'field': 'customer', 'headerName': 'Customer', 'filter': True},
                    {'field': 'amount', 'headerName': 'Amount', 'filter': 'agNumberColumnFilter'},
                ],
                'rowData': make_orders(),
            }).classes('h-96')
            glimpse.describe(grid, label='Orders')
        with ui.tab_panel(analysis_tab):
            area = ui.card().classes('w-full')

    glimpse.attach(
        engine='auto' if detect_model() else demo_engine,
        scratch_pad=area,
        suggestions=['Plot sales by month', 'Show the top 5 customers'],
        open=True,
    )


ui.run(title='Glimpse scratch pad')
