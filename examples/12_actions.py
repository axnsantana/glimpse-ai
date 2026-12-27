"""Page actions: let the assistant change the page, not just read it.

Run:    python examples/12_actions.py

Actions are off unless you pass them to attach(). Each one is a plain function with
type hints and a docstring, decorated with @glimpse.action, and its level decides
whether the user is asked first:

- "view" only changes what the user sees, so it runs at once.
- "change" changes app state, so the user approves it on a card in the panel.
- "consequential" writes or sends something, so the user always approves it.

With view_actions=True, the assistant can also filter and sort the grid, zoom the
chart, show or hide a series and open a tab, through built-in actions. These only
change what the user sees, so they run at once, and each one has an Undo button.
It can also set the page's own controls. Changing a control runs your code, so the
user is asked first, unless describe(element, control="allow") says it only changes the
view, as for the Region dropdown here. control=False keeps the assistant off the
switch that allows emails.

Try this:

1. Ask "Show only EMEA". The Region dropdown changes at once, and the page with it.
   Then ask "Filter amount over 500" and "Zoom the chart to the second half",
   and click Undo on either.
2. Ask "Flag SO-1003 for review". A card asks you first. Allow it, and the
   Flagged column changes.
3. Ask "Email the report to ana@example.com". Nothing happens, because the action
   is off until you turn on the switch. Turn it on, ask again, and decline the card.
4. Open "What the assistant saw" to see each action, its arguments and who approved it.

With an API key, a model chooses the actions. Without one, a small demo engine
understands the three requests above, and goes through the same approval cards:
no engine, including your own, can call an action without them.
"""

import re

from nicegui import ui

import glimpse
from glimpse.engines import detect_model
from glimpse.tools import ToolInputError

REGIONS = ['All', 'EMEA', 'Americas', 'APAC']


def make_orders() -> list[dict]:
    return [{'order': f'SO-{1000 + i}', 'region': REGIONS[1 + i % 3], 'amount': 50 + (i * 37) % 850, 'flagged': ''}
            for i in range(60)]


async def demo_engine(messages: list[glimpse.Message], page: glimpse.PageContext):
    """Understands three requests without a model, and calls actions through page.tools like any engine."""
    question = messages[-1].content.split('The user asks:')[-1].lower()
    tools = {tool.name: tool for tool in page.tools if tool.level != 'read'}

    async def call(name: str, arguments: dict) -> str:
        if name not in tools:
            return 'That action is turned off on this page.'
        try:
            result = await tools[name].run(arguments)
        except ToolInputError as error:
            return str(error)
        return result.split('\n\n')[0]  # The first paragraph is the action's own result.

    if match := re.search(r'filter (\w+) (over|under|above|below) (\d+)', question):
        op = 'gt' if match.group(2) in ('over', 'above') else 'lt'
        yield await call('filter_table', {'element_id': next(e.id for e in page.elements if e.kind == 'table'),
                                          'column': match.group(1), 'op': op, 'value': int(match.group(3))})
    elif 'zoom' in question:
        yield await call('zoom_chart', {'element_id': next(e.id for e in page.elements if e.kind == 'chart'),
                                        'start': 50, 'end': 100})
    elif (region := next((name for name in REGIONS[1:] if name.lower() in question), None)) and 'show' in question:
        yield await call('set_control', {'element_id': next(e.id for e in page.elements if e.label == 'Region'),
                                         'value': region})
    elif match := re.search(r'flag (so-\d+)', question):
        yield await call('flag_order', {'order_id': match.group(1).upper(), 'note': 'Asked in the panel'})
    elif match := re.search(r'email .*?to (\S+@\S+)', question):
        yield await call('email_report', {'to': match.group(1).rstrip('.')})
    else:
        yield ('This demo understands "Show only EMEA", "Filter amount over 500", "Zoom the chart to the second half", '
               '"Flag SO-1003 for review" and "Email the report to ...".')


@ui.page('/')
def orders_page() -> None:
    orders = make_orders()

    def refresh() -> None:
        shown = [o for o in orders if region_select.value == 'All' or o['region'] == region_select.value]
        grid.options['rowData'] = shown
        grid.update()
        chart.options['series'][0]['data'] = [o['amount'] for o in shown]
        chart.options['xAxis']['data'] = [o['order'] for o in shown]
        chart.update()
        total.text = f'{len(shown)} orders, {sum(o["amount"] for o in shown):,} k EUR'

    ui.label('Orders').classes('text-h4')
    with ui.row().classes('items-center gap-6'):
        region_select = ui.select(REGIONS, value='All', label='Region', on_change=refresh).classes('w-40')
        glimpse.describe(region_select, control='allow')  # It only filters what is shown, so there is no need to ask.
        total = ui.label().classes('text-h6')
        allow_email = ui.switch('Allow emailing reports', value=False)
        glimpse.describe(allow_email, control=False)  # Only the user may turn this on.
    with ui.row().classes('w-full no-wrap gap-4'):
        grid = ui.aggrid({
            'columnDefs': [{'field': 'order', 'headerName': 'Order'},
                           {'field': 'region', 'headerName': 'Region', 'filter': True},
                           {'field': 'amount', 'headerName': 'Amount', 'filter': 'agNumberColumnFilter'},
                           {'field': 'flagged', 'headerName': 'Flagged'}],
            'rowData': orders,
        }).classes('w-1/2 h-80')
        chart = ui.echart({
            'title': {'text': 'Amount by order'},
            'dataZoom': [{'type': 'slider'}],
            'xAxis': {'type': 'category', 'data': []},
            'yAxis': {'type': 'value'},
            'series': [{'name': 'Amount', 'type': 'bar', 'data': []}],
        }).classes('w-1/2 h-80')
    audit = ui.log(max_lines=20).classes('h-24')
    refresh()

    @glimpse.action(level='change', label='Flag an order for review')
    def flag_order(order_id: str, note: str) -> str:
        """Flag one order for review by the sales team, with a short note. Changes the order data."""
        order = next((o for o in orders if o['order'] == order_id), None)
        if order is None:
            raise glimpse.ActionError(f'There is no order {order_id}.')
        order['flagged'] = note
        refresh()
        return f'{order_id} is flagged.'

    @glimpse.action(level='consequential', label='Email the report', available=lambda: allow_email.value)
    async def email_report(to: str) -> str:
        """Email the current orders report to one address. This sends an email outside the app."""
        ui.notify(f'Pretending to email the report to {to}')
        return f'The report was sent to {to}.'

    glimpse.attach(
        engine='auto' if detect_model() else demo_engine,
        actions=[flag_order, email_report],
        view_actions=True,
        on_action=lambda record: audit.push(f'{record.label}: {record.status}'
                                            + (' (approved by the user)' if record.confirmed else '')),
        on_feedback=lambda feedback: audit.push(f'Feedback: {feedback.rating} {feedback.comment}'.strip()),
        suggestions=['Show only EMEA', 'Filter amount over 500', 'Flag SO-1003 for review'],
        open=True,
    )


ui.run(title='Glimpse page actions')
