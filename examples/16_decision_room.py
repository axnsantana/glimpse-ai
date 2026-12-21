"""A decision room: a team of Google ADK agents reads a map, charts and tables, recommends a decision,
and applies it once the user approves.

    pip install "glimpse-ai[adk,anthropic]"      # or [adk,gemini], or [adk,vertex]
    ANTHROPIC_API_KEY=... python examples/16_decision_room.py

    pip install "glimpse-ai[adk]" litellm          # or open models on Neuralwatt
    NEURALWATT_API_KEY=... python examples/16_decision_room.py

The page is a supply control tower for bottled water in Spain. A storm is about to close roads on
the east coast, and Madrid will run short next week. No single widget holds the answer:

- the demand and stock charts say how much Madrid needs, and by when,
- the inventory grid and the lanes table say who can spare stock, at what cost,
- the trucks chart says how much can move tomorrow,
- and only the map shows which warehouse the storm cuts off. It has no readable data, so the
  agent that reads it looks at an image of it, with screenshots="unreadable".

Four ADK agents share the work. Three specialists read their own kind of evidence at the same time
(a ParallelAgent), each with Glimpse's read tools, and none of them can change the page. A decision
lead then weighs their findings, checks the numbers it relies on, recommends one transfer, and
calls schedule_transfer. That action changes app state, so the user approves it on a card first.
The page updates, and Undo puts it back. Only the lead's text is the answer: the specialists show
as progress ("map_analyst is working"), and "What the assistant saw" lists every agent's tool calls.

Try this:

1. Ask "Madrid will run short of water next week. Find the best transfer and schedule it once I
   approve." Read the evidence, then press Allow. The grid, the charts, the map and the transfers
   table change. Press Undo under the answer to put them back.
2. Ask "Why not ship from Valencia? It has the most stock."
3. Open "What the assistant saw" to see each agent's tool calls and the image of the map.

GLIMPSE_MODEL picks the model, for example anthropic:claude-opus-5-5, gemini:gemini-flash-latest or
vertex:gemini-flash-latest (with GOOGLE_CLOUD_PROJECT), or neuralwatt:deepseek-v4.1-flash for an open
model on Neuralwatt's OpenAI-compatible API, through ADK's LiteLlm. Pick a Neuralwatt model that takes
images, or the team cannot read the map. GLIMPSE_SPECIALIST_MODEL can give the three
specialists a cheaper model. Each question costs four or more model calls, three of them at once, so a free-tier Gemini key
is likely to hit its rate limit; use a key with billing. Without a key, the page
still runs, with the offline demo engine, and says what is missing.
"""

import os
from typing import Any, Literal

from nicegui import ui

import glimpse

START = '2026-12-21'
DAYS = ['21 Dec', '22 Dec', '23 Dec', '24 Dec', '25 Dec', '26 Dec', '27 Dec',
        '28 Dec', '29 Dec', '30 Dec', '31 Dec', '1 Jan', '2 Jan', '3 Jan']
ShipDate = Literal['21 Dec', '22 Dec', '23 Dec', '24 Dec', '25 Dec', '26 Dec', '27 Dec']
Code = Literal['MAD', 'BCN', 'VLC', 'SVQ', 'ZAZ']
PALLETS_PER_TRUCK = 26
SAFETY_DAYS = 5
STORM_CLOSED = ('21 Dec', '22 Dec', '23 Dec', '24 Dec')

WAREHOUSES: dict[str, dict[str, Any]] = {
    'MAD': {'name': 'Madrid', 'latlng': (40.42, -3.70), 'on_hand': 310, 'reserved': 60, 'outbound': 52},
    'BCN': {'name': 'Barcelona', 'latlng': (41.39, 2.17), 'on_hand': 330, 'reserved': 70, 'outbound': 45},
    'VLC': {'name': 'Valencia', 'latlng': (39.47, -0.38), 'on_hand': 860, 'reserved': 100, 'outbound': 30},
    'SVQ': {'name': 'Sevilla', 'latlng': (37.39, -5.98), 'on_hand': 350, 'reserved': 50, 'outbound': 34},
    'ZAZ': {'name': 'Zaragoza', 'latlng': (41.65, -0.88), 'on_hand': 600, 'reserved': 80, 'outbound': 28},
}
FORECAST = {  # Pallets a day, from the demand planning model.
    'Madrid': [52, 55, 60, 88, 96, 102, 99, 74, 66, 61, 58, 57, 55, 54],
    'Barcelona': [45, 44, 46, 47, 45, 44, 46, 45, 44, 43, 45, 44, 44, 43],
    'Valencia': [30, 58, 71, 64, 40, 33, 31, 30, 30, 29, 30, 30, 29, 29],
    'Sevilla': [34, 33, 35, 34, 33, 34, 35, 34, 33, 34, 33, 33, 34, 33],
    'Zaragoza': [28, 27, 29, 28, 28, 27, 28, 29, 28, 27, 28, 28, 27, 28],
}
LANES = [  # Lanes into Madrid, and the trucks carriers have offered for tomorrow.
    {'lane': 'ZAZ → MAD', 'origin': 'ZAZ', 'hours': 3.5, 'cost': 850, 'trucks': 12},
    {'lane': 'VLC → MAD', 'origin': 'VLC', 'hours': 4.0, 'cost': 900, 'trucks': 14},
    {'lane': 'SVQ → MAD', 'origin': 'SVQ', 'hours': 5.5, 'cost': 1200, 'trucks': 4},
    {'lane': 'BCN → MAD', 'origin': 'BCN', 'hours': 6.5, 'cost': 1400, 'trucks': 6},
]
LABEL_SIDE = {'BCN': 'top', 'ZAZ': 'left'}
STORM_AREA = [(40.35, -1.25), (40.10, 0.35), (39.30, 0.25), (38.55, -0.20), (38.70, -1.20), (39.55, -1.60)]

QUESTION = 'Madrid will run short of water next week. Find the best transfer and schedule it once I approve.'


# The team of agents. Each one is plain ADK: Glimpse adds the page tools and its rules to every LlmAgent.

SPECIALIST_RULES = (
    'You are one specialist on a supply planning team. Report facts from your own sources only, as a short '
    'bulleted list with exact numbers and [ref:element-id] citations. Do not recommend a decision, and do not '
    'try to change the page: a decision lead reads your report and decides.')

TABLE_ANALYST = (
    f'{SPECIALIST_RULES}\n\nYour sources are the tables: the Inventory grid and the Lanes into Madrid table. '
    'For each warehouse except Madrid, which receives, report its available pallets, its daily outbound, and how '
    'many pallets it could send '
    f'while keeping at least {SAFETY_DAYS} days of cover (available minus {SAFETY_DAYS} times daily outbound). '
    'For each lane into Madrid, report the transit time and the cost per truck. Use aggregate_rows or get_rows '
    'for exact values rather than reading them off the page state.')

CHART_ANALYST = (
    f'{SPECIALIST_RULES}\n\nYour sources are the charts: Demand forecast, Madrid projected stock and Trucks '
    'available tomorrow. Report the first day Madrid\'s projected stock falls below zero, the total Madrid demand '
    'over the 7 days from 21 Dec to 27 Dec, any other region with a demand spike, and how many trucks each lane '
    f'offers tomorrow. A truck carries {PALLETS_PER_TRUCK} pallets. Use get_series for exact points.')

MAP_ANALYST = (
    f'{SPECIALIST_RULES}\n\nYour source is the Network map. It has no readable data, so look at it with look_at '
    'before you answer. Report which warehouses are inside or next to any weather warning area, which roads are '
    'closed and on which dates, and which warehouses can still ship to Madrid. Say only what the image shows.')

DECISION_LEAD = (
    'You are the decision lead of a supply planning team. Three specialists have read the page for you, and '
    'their reports are below. Use them to recommend one stock transfer that covers Madrid\'s demand for the 7 '
    f'days from 21 Dec to 27 Dec, ships on time, keeps every sending warehouse at {SAFETY_DAYS} or more days of '
    f'cover, and costs least. Send whole trucks of {PALLETS_PER_TRUCK} pallets. Check any number you rely on with '
    'the page tools, and say so if the reports disagree with each other or with the page.\n\n'
    'Answer in this order: the decision in one sentence; the evidence, one short line each for the map, the '
    'charts and the tables, with [ref:element-id] citations; the options you ruled out and why.\n\n'
    'If the user asked you to schedule or apply the transfer, call schedule_transfer with your recommendation. '
    'The user approves it on a card before it runs. Otherwise end by asking whether to schedule it. After it '
    'runs, say what changed on the page.\n\nReports from your team:\n\n'
    '<table_analyst>\n{tables}\n</table_analyst>\n\n<chart_analyst>\n{charts}\n</chart_analyst>\n\n'
    '<map_analyst>\n{map}\n</map_analyst>')


NEURALWATT_URL = 'https://api.neuralwatt.com/v1'


def adk_model(model: str) -> Any:
    """An ADK model object for "anthropic:", "gemini:", "vertex:" or "neuralwatt:" model strings."""
    provider, _, name = model.partition(':')
    if provider == 'neuralwatt':
        # Any OpenAI-compatible API works the same way: LiteLlm's "openai/" prefix with its own base URL.
        from google.adk.models.lite_llm import LiteLlm

        return LiteLlm(model=f'openai/{name}', api_base=NEURALWATT_URL, api_key=os.environ['NEURALWATT_API_KEY'])
    if provider == 'anthropic':
        import anthropic
        from google.adk.models.anthropic_llm import AnthropicLlm

        return AnthropicLlm(model=name, client=anthropic.AsyncAnthropic(), max_tokens=8000)
    from google.adk.models import Gemini

    if provider == 'vertex':
        return Gemini(model=name, client_kwargs={'vertexai': True, 'project': os.environ.get('GOOGLE_CLOUD_PROJECT'),
                                                 'location': os.environ.get('GOOGLE_CLOUD_LOCATION', 'global')})
    return Gemini(model=name)


def only_read(tool: Any, args: dict, tool_context: Any) -> dict | None:
    """A specialist's before_tool_callback: it may read the page, and never call an action."""
    if tool.name in ('get_rows', 'aggregate_rows', 'get_series', 'get_element', 'look_at'):
        return None
    return {'error': 'Specialists only read the page. Report your findings, and the decision lead will act.'}


def lead_instruction(context: Any) -> str:
    # A function, so that ADK does not read braces in page text as state keys.
    state = context.state
    return DECISION_LEAD.format(tables=state.get('tables', '(no report)'), charts=state.get('charts', '(no report)'),
                                map=state.get('map', '(no report)'))


def decision_team(model: str, specialist_model: str | None = None) -> Any:
    """Three specialists read in parallel, then the lead decides and acts."""
    from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent

    lead, specialist = adk_model(model), adk_model(specialist_model or model)

    def analyst(name: str, instruction: str, key: str, description: str) -> Any:
        return LlmAgent(name=name, model=specialist, instruction=instruction, output_key=key, description=description,
                        before_tool_callback=only_read)

    evidence = ParallelAgent(name='evidence_team', sub_agents=[
        analyst('table_analyst', TABLE_ANALYST, 'tables', 'Reads the inventory and lanes tables.'),
        analyst('chart_analyst', CHART_ANALYST, 'charts', 'Reads the demand, stock and trucks charts.'),
        analyst('map_analyst', MAP_ANALYST, 'map', 'Looks at the network map.'),
    ])
    decision_lead = LlmAgent(name='decision_lead', model=lead, instruction=lead_instruction,
                             description='Weighs the evidence, recommends a decision and applies it once approved.')
    return SequentialAgent(name='decision_room', sub_agents=[evidence, decision_lead])


def default_model() -> str | None:
    if model := os.environ.get('GLIMPSE_MODEL'):
        return model
    if os.environ.get('ANTHROPIC_API_KEY'):
        return 'anthropic:claude-opus-5-5'
    if os.environ.get('GEMINI_API_KEY') or os.environ.get('GOOGLE_API_KEY'):
        return 'gemini:gemini-flash-latest'
    if os.environ.get('GOOGLE_CLOUD_PROJECT'):
        return 'vertex:gemini-flash-latest'
    if os.environ.get('NEURALWATT_API_KEY'):
        return 'neuralwatt:deepseek-v4.1-flash'
    return None


# The page. Nothing in it is written for the assistant, apart from the action.


def plan() -> dict[str, Any]:
    """The state one user works on: stock per warehouse and the transfers scheduled so far."""
    return {'stock': {code: dict(w) for code, w in WAREHOUSES.items()},
            'trucks': {lane['origin']: lane['trucks'] for lane in LANES}, 'transfers': []}


def inventory_rows(state: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for code, w in state['stock'].items():
        available = w['on_hand'] - w['reserved']
        rows.append({'code': code, 'warehouse': w['name'], 'on_hand': w['on_hand'], 'reserved': w['reserved'],
                     'available': available, 'outbound': w['outbound'], 'cover': round(available / w['outbound'], 1)})
    return rows


def madrid_projection(state: dict[str, Any]) -> list[int]:
    mad = state['stock']['MAD']
    stock, points = mad['on_hand'] - mad['reserved'], []
    arrivals = {t['ship_date']: 0 for t in state['transfers']}
    for t in state['transfers']:
        arrivals[t['ship_date']] += t['pallets'] if t['destination'] == 'MAD' else 0
    stock -= sum(t['pallets'] for t in state['transfers'] if t['destination'] == 'MAD')  # Not on hand until it lands.
    for day, demand in zip(DAYS[:7], FORECAST['Madrid'][:7], strict=True):
        stock += arrivals.get(day, 0) - demand
        points.append(stock)
    return points


@ui.page('/')
def control_tower() -> None:
    state = plan()

    ui.label('Iberia control tower · Bottled water').classes('text-h5')
    ui.label(f'Planning week starting {START}. Stock and demand in pallets.').classes('text-grey-7')
    with ui.row().classes('items-center gap-2 bg-orange-1 text-orange-10 q-pa-sm rounded-borders'):
        ui.icon('warning')
        ui.label('Weather warning on the east coast. See the map for the affected area and road closures.')

    with ui.row().classes('w-full no-wrap gap-4'):
        with ui.card().classes('w-1/2'):
            ui.label('Network map')
            network = ui.leaflet(center=(39.5, -2.4), zoom=6, options={'zoomControl': False}).classes('w-full h-96')
            for code, w in WAREHOUSES.items():
                network.marker(latlng=w['latlng'])
                network.generic_layer(name='tooltip', args=[w['latlng'], {
                    'content': f'{code} {w["name"]}', 'permanent': True, 'direction': LABEL_SIDE.get(code, 'right'),
                    'offset': [0, -20] if code in LABEL_SIDE else [10, -20]}])
            network.generic_layer(name='polygon', args=[STORM_AREA, {'color': '#c92a2a', 'fillOpacity': 0.25}])
            network.generic_layer(name='tooltip', args=[(38.55, -0.7), {
                'content': 'Storm warning: roads closed 21 to 24 Dec', 'permanent': True, 'direction': 'bottom'}])
            network.generic_layer(name='polyline', args=[[WAREHOUSES['VLC']['latlng'], (39.6, -1.9),
                                                          WAREHOUSES['MAD']['latlng']],
                                                         {'color': '#c92a2a', 'weight': 5, 'dashArray': '8 8'}])
            network.generic_layer(name='tooltip', args=[(40.0, -2.85), {
                'content': 'A-3 closed', 'permanent': True, 'direction': 'left', 'offset': [-8, 0]}])
            routes: list[Any] = []
        with ui.card().classes('w-1/2'):
            ui.echart({
                'title': {'text': 'Demand forecast (pallets a day)', 'textStyle': {'fontSize': 14}},
                'legend': {'bottom': 0}, 'grid': {'top': 40, 'bottom': 56}, 'tooltip': {'trigger': 'axis'},
                'xAxis': {'type': 'category', 'data': DAYS},
                'yAxis': {'type': 'value'},
                'series': [{'name': region, 'type': 'line', 'data': values} for region, values in FORECAST.items()],
            }).classes('w-full h-80')

    with ui.row().classes('w-full no-wrap gap-4'):
        with ui.card().classes('w-1/2'):
            projection_chart = ui.echart({
                'title': {'text': 'Madrid projected stock, planning week (pallets)', 'textStyle': {'fontSize': 14}},
                'tooltip': {'trigger': 'axis'}, 'legend': {'bottom': 0}, 'grid': {'top': 40, 'bottom': 56},
                'xAxis': {'type': 'category', 'data': DAYS[:7]},
                'yAxis': {'type': 'value'},
                'series': [{'name': 'Projected stock', 'type': 'line', 'data': [], 'areaStyle': {'opacity': 0.15}},
                           {'name': 'Stockout line', 'type': 'line', 'data': [0] * 7,
                            'lineStyle': {'type': 'dashed'}, 'symbol': 'none'}],
            }).classes('w-full h-64')
        with ui.card().classes('w-1/2'):
            trucks_chart = ui.echart({
                'title': {'text': f'Trucks available tomorrow, {DAYS[0]}', 'textStyle': {'fontSize': 14}},
                'tooltip': {}, 'grid': {'top': 48},
                'xAxis': {'type': 'category', 'data': [lane['lane'] for lane in LANES]},
                'yAxis': {'type': 'value', 'name': 'trucks'},
                'series': [{'name': 'Trucks', 'type': 'bar', 'data': []}],
            }).classes('w-full h-64')

    with ui.row().classes('w-full no-wrap gap-4'):
        with ui.card().classes('w-1/2'):
            ui.label('Inventory')
            grid = ui.aggrid({
                'columnDefs': [{'field': 'code', 'headerName': 'Code'},
                               {'field': 'warehouse', 'headerName': 'Site', 'filter': True},
                               {'field': 'available', 'headerName': 'Available', 'filter': 'agNumberColumnFilter',
                                'minWidth': 120},
                               {'field': 'outbound', 'headerName': 'Out/day'},
                               {'field': 'cover', 'headerName': 'Cover', 'filter': 'agNumberColumnFilter'}],
                'defaultColDef': {'flex': 1, 'minWidth': 70},
                'rowData': [],
            }).classes('w-full h-64')
            ui.label(f'Policy: a warehouse that sends stock keeps at least {SAFETY_DAYS} days of cover. '
                     'Cover is in days: available ÷ daily outbound (Out/day).').classes('text-caption text-grey-7')
        with ui.card().classes('w-1/2'):
            ui.table(title='Lanes into Madrid', row_key='lane', columns=[
                {'name': 'lane', 'label': 'Lane', 'field': 'lane'},
                {'name': 'hours', 'label': 'Transit (hours)', 'field': 'hours'},
                {'name': 'cost', 'label': 'Cost per truck (EUR)', 'field': 'cost'},
            ], rows=[{k: lane[k] for k in ('lane', 'hours', 'cost')} for lane in LANES]).classes('w-full')
            transfers = ui.table(title='Scheduled transfers', row_key='id', columns=[
                {'name': 'route', 'label': 'Route', 'field': 'route'},
                {'name': 'pallets', 'label': 'Pallets', 'field': 'pallets'},
                {'name': 'trucks', 'label': 'Trucks', 'field': 'trucks'},
                {'name': 'ship_date', 'label': 'Ships', 'field': 'ship_date'},
                {'name': 'cost', 'label': 'Cost (EUR)', 'field': 'cost'},
            ], rows=[]).classes('w-full')

    def refresh() -> None:
        grid.options['rowData'] = inventory_rows(state)
        grid.update()
        projection_chart.options['series'][0]['data'] = madrid_projection(state)
        projection_chart.update()
        trucks_chart.options['series'][0]['data'] = [state['trucks'][lane['origin']] for lane in LANES]
        trucks_chart.update()
        transfers.rows = [{'id': i, 'route': f'{t["origin"]} → {t["destination"]}', 'pallets': t['pallets'],
                           'trucks': t['trucks'], 'ship_date': t['ship_date'], 'cost': t['cost']}
                          for i, t in enumerate(state['transfers'])]
        transfers.update()
        for layer in routes:
            network.remove_layer(layer)
        routes.clear()
        for t in state['transfers']:
            origin, destination = WAREHOUSES[t['origin']]['latlng'], WAREHOUSES[t['destination']]['latlng']
            routes.append(network.generic_layer(name='polyline', args=[[origin, destination],
                                                                       {'color': '#2f9e44', 'weight': 6}]))
            # Two thirds of the way to the origin, so the label stays clear of the destination's pin.
            middle = ((origin[0] * 2 + destination[0]) / 3, (origin[1] * 2 + destination[1]) / 3)
            routes.append(network.generic_layer(name='tooltip', args=[middle, {
                'content': f'Transfer: {t["pallets"]} pallets, {t["ship_date"]}', 'permanent': True,
                'direction': 'right', 'offset': [12, 0]}]))

    refresh()

    @glimpse.action(level='change', label='Schedule a stock transfer')
    def schedule_transfer(origin: Code, destination: Code, pallets: int, ship_date: ShipDate) -> glimpse.Undoable:
        """Schedule trucks to move bottled water from one warehouse to another. Pallets are rounded up to whole
        trucks of 26. Changes the stock plan, so the user approves it first."""
        if origin == destination:
            raise glimpse.ActionError('The origin and the destination are the same warehouse.')
        if pallets <= 0:
            raise glimpse.ActionError('Send at least one pallet.')
        if origin == 'VLC' and ship_date in STORM_CLOSED:
            raise glimpse.ActionError('Roads out of Valencia are closed from 21 to 24 Dec.')
        trucks = -(-pallets // PALLETS_PER_TRUCK)
        pallets = trucks * PALLETS_PER_TRUCK
        sender = state['stock'][origin]
        spare = sender['on_hand'] - sender['reserved'] - SAFETY_DAYS * sender['outbound']
        if pallets > spare:
            raise glimpse.ActionError(f'{sender["name"]} can send at most {max(spare, 0)} pallets and keep '
                                      f'{SAFETY_DAYS} days of cover.')
        lane = next((lane for lane in LANES if lane['origin'] == origin), None)
        if destination == 'MAD' and lane and ship_date == DAYS[0] and trucks > state['trucks'][origin]:
            raise glimpse.ActionError(f'Only {state["trucks"][origin]} trucks are available on {lane["lane"]} '
                                      f'tomorrow.')
        cost = trucks * (lane['cost'] if lane and destination == 'MAD' else 1000)
        before = {'stock': {code: dict(w) for code, w in state['stock'].items()}, 'trucks': dict(state['trucks']),
                  'transfers': list(state['transfers'])}
        sender['on_hand'] -= pallets
        state['stock'][destination]['on_hand'] += pallets
        if destination == 'MAD' and lane and ship_date == DAYS[0]:
            state['trucks'][origin] -= trucks
        state['transfers'].append({'origin': origin, 'destination': destination, 'pallets': pallets, 'trucks': trucks,
                                   'ship_date': ship_date, 'cost': cost})
        refresh()

        def undo() -> None:
            state.update(before)
            refresh()

        return glimpse.Undoable(f'Scheduled {trucks} trucks ({pallets} pallets) from {origin} to {destination}, '
                                f'shipping {ship_date}, for {cost:,} EUR.', undo)

    model, specialist_model = default_model(), os.environ.get('GLIMPSE_SPECIALIST_MODEL')
    engine: Any = 'offline'
    if model is not None:
        try:
            engine = glimpse.AdkEngine(decision_team(model, specialist_model),
                                       answer_from=['decision_lead'])
        except ImportError:
            ui.notify('This demo needs Google ADK: pip install "glimpse-ai[adk,anthropic]", '
                      'or "glimpse-ai[adk]" litellm for Neuralwatt', type='warning')
    if engine == 'offline':
        ui.label('The agents are off: set ANTHROPIC_API_KEY, GEMINI_API_KEY, GOOGLE_CLOUD_PROJECT or '
                 'NEURALWATT_API_KEY, and install google-adk. The panel answers from simple rules until '
                 'then.').classes('text-caption text-grey-7')

    glimpse.attach(
        engine=engine,
        title='Decision room',
        actions=[schedule_transfer],
        view_actions=True,
        screenshots='unreadable',
        # Glimpse knows that Claude and Gemini take images. For a model behind LiteLlm, say so.
        vision=True if any((m or '').startswith('neuralwatt:') for m in (model, specialist_model)) else None,
        budget=24000,
        suggestions=[QUESTION, 'Why not ship from Valencia? It has the most stock.'],
        open=True,
    )


ui.run(title='Glimpse decision room')
