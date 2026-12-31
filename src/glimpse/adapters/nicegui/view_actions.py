"""Built-in view actions: filter, sort and zoom what the user sees, move maps, and open sections (ACT-7).

They only change presentation, so they run without asking, and each one offers Undo. The exception is set_control,
which runs the app's own code and lives in controls.py. They act on
the elements of one capture, bound to its client, and only on elements that capture could read:
a withheld element or column is not offered. An element on a tab that was never opened is not
mounted in the browser, so its section is opened first, and the user sees that happen.

The built-ins use the components' own APIs, so the browser events an app may listen for still fire:
filterChanged and sortChanged for grids, datazoom for charts, and moveend and zoomend for maps. Showing or
hiding an ECharts series fires legendselected or legendunselected, not the legendselectchanged that a click on
the legend fires.

zoom_chart works on any ECharts chart with a horizontal axis. A chart without a dataZoom gets a hidden one
for the zoom, which wheel and drag do not move, so the chart still behaves as the app made it. Undo takes it away.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from types import MappingProxyType
from typing import Any

from nicegui.client import Client
from nicegui.element import Element

from ...actions import BUILTIN_VIEW_ACTIONS, Action, ActionError, Undoable
from ...page import ElementSnapshot, PageContext
from . import _compat

MOUNT_TIMEOUT = 10.0
"""How long an element may take to load after its section opens."""
CALL_TIMEOUT = 5.0
"""How long the browser may take to answer one call. A page that is still drawing its charts can be busy for a second or
more, which is longer than NiceGUI's own default of 1 second."""
MIN_MAP_ZOOM, MAX_MAP_ZOOM = 0, 22
MAX_CHOICES = 50
"""The most elements one built-in offers, so its schema stays small."""
FILTER_OPS = ('equals', 'not_equals', 'contains', 'gt', 'gte', 'lt', 'lte')
_NO_X_AXIS = frozenset({'pie', 'sunburst', 'treemap', 'icicle', 'funnelarea', 'indicator', 'table', 'sankey',
                        'parcoords', 'parcats', 'scattergeo', 'choropleth', 'scatter3d', 'surface', 'mesh3d',
                        'cone', 'streamtube', 'volume', 'isosurface', 'scatterpolar', 'scatterpolargl', 'barpolar',
                        'scattermap', 'scattermapbox', 'choroplethmap', 'choroplethmapbox', 'densitymap',
                        'densitymapbox', 'scatterternary', 'scattersmith', 'splom'})
"""Plotly trace types drawn without a horizontal axis that zoom_chart could move."""
_NUMBER_TYPES = MappingProxyType({'equals': 'equals', 'not_equals': 'notEqual', 'gt': 'greaterThan',
                                  'gte': 'greaterThanOrEqual', 'lt': 'lessThan', 'lte': 'lessThanOrEqual'})
_TEXT_TYPES = MappingProxyType({'equals': 'equals', 'not_equals': 'notEqual', 'contains': 'contains'})

_CHART_STATE = r'''
const element = getElement(%(id)d);
if (!element) return null;
if (element.chart) {
  const option = element.chart.getOption();
  const zoom = (option.dataZoom || [])[0];
  return {kind: 'echart', zoom: zoom ? [zoom.start, zoom.end] : null,
          legend: option.legend && option.legend[0] ? option.legend[0].selected || {} : {}};
}
const plot = element.$el;
if (plot && plot.data) {
  return {kind: 'plotly', names: plot.data.map((t) => t.name || ''),
          visible: plot.data.map((t) => t.visible === undefined ? true : t.visible)};
}
return null;
'''

_LABEL_MATCH = r'''
const norm = (v) => String(v).trim().toLowerCase();
const pick = (labels, wanted, what) => {
  const want = norm(wanted);
  let found = labels.findIndex((label) => norm(label) === want);
  if (found < 0) {
    const close = labels.map((label, i) => [label, i]).filter(([label]) => norm(label).includes(want));
    if (close.length === 1) found = close[0][1];
    else if (close.length > 1) return {error: `${what} "${wanted}" matches ${close.length} labels: ` +
                                              close.slice(0, 12).map(([l]) => l).join(', ')};
  }
  if (found < 0) return {error: `The axis has no label "${wanted}". Labels: ` + labels.slice(0, 24).join(', ') +
                                (labels.length > 24 ? ', ...' : '')};
  return {index: found};
};
'''

_ZOOM_STATE = r'''
const element = getElement(%(id)d);
if (!element) return null;
if (element.chart) {
  const zoom = (element.chart.getOption().dataZoom || [])[0];
  return {kind: 'echart', previous: zoom ? [zoom.start, zoom.end] : null, added: !zoom};
}
const plot = element.$el;
if (!plot || !plot._fullLayout || !plot._fullLayout.xaxis) return null;
const layout = plot.layout.xaxis || {};
return {kind: 'plotly', previous: {range: layout.range ? layout.range.slice() : null, autorange: layout.autorange}};
'''

_ZOOM_CHART = _LABEL_MATCH + r'''
const element = getElement(%(id)d);
const args = %(args)s;
if (!element) return {error: 'The chart is not in the browser.'};
const chart = element.chart;
if (chart) {
  const option = chart.getOption();
  const axis = (option.xAxis || [])[0];
  if (!axis) return {error: 'The chart has no horizontal axis to zoom.'};
  const action = {type: 'dataZoom'};
  let shown = null;
  if (args.from !== null) {
    let from = args.from, to = args.to;
    if (axis.type === 'category' || (!axis.type && axis.data)) {
      const labels = (axis.data || []).map((item) => item && typeof item === 'object' ? item.value : item);
      const a = pick(labels, from, 'from'), b = pick(labels, to, 'to');
      if (a.error) return a;
      if (b.error) return b;
      if (a.index > b.index) [a.index, b.index] = [b.index, a.index];
      [from, to] = [a.index, b.index];
      shown = [String(labels[from]), String(labels[to])];
    } else {
      shown = [String(from), String(to)];
    }
    Object.assign(action, {startValue: from, endValue: to});
  } else {
    Object.assign(action, {start: args.start, end: args.end});
  }
  if (!(option.dataZoom || [])[0]) {
    chart.setOption({dataZoom: [{type: 'inside', id: 'glimpse-zoom', xAxisIndex: 0, filterMode: 'none',
                                 zoomOnMouseWheel: false, moveOnMouseMove: false, moveOnMouseWheel: false,
                                 preventDefaultMouseMove: false}]});
  }
  chart.dispatchAction(action);
  return {shown: shown};
}
const plot = element.$el;
if (!plot || !plot._fullLayout || !plot._fullLayout.xaxis) return {error: 'The chart did not answer in the browser.'};
const full = plot._fullLayout.xaxis;
let range, shown;
if (full.type === 'category' || full.type === 'multicategory') {
  const labels = (full._categories || []).map(String);
  if (!labels.length) return {error: 'The chart has no categories to zoom to.'};
  let a, b;
  if (args.from !== null) {
    const x = pick(labels, args.from, 'from'), y = pick(labels, args.to, 'to');
    if (x.error) return x;
    if (y.error) return y;
    [a, b] = [Math.min(x.index, y.index), Math.max(x.index, y.index)];
  } else {
    a = Math.round(args.start / 100 * (labels.length - 1));
    b = Math.round(args.end / 100 * (labels.length - 1));
  }
  range = [a - 0.5, b + 0.5];
  shown = [labels[a], labels[b]];
} else if (args.from !== null) {
  range = [args.from, args.to];
  shown = [String(args.from), String(args.to)];
} else {
  const date = full.type === 'date';
  const xs = plot.data.flatMap((trace) => Array.from(trace.x || []))
    .map((x) => date ? new Date(x).getTime() : Number(x)).filter((x) => Number.isFinite(x));
  if (!xs.length) return {error: 'The chart has no data to zoom to.'};
  const lo = Math.min(...xs), hi = Math.max(...xs);
  const at = (p) => lo + (hi - lo) * p / 100;
  range = [at(args.start), at(args.end)];
  if (date) range = range.map((x) => new Date(x).toISOString());
  shown = range.map(String);
}
Plotly.relayout(plot, {'xaxis.range': range});
return {shown: shown};
'''

_UNZOOM_CHART = r'''
const element = getElement(%(id)d);
const state = %(state)s;
if (!element) return;
if (state.kind === 'echart') {
  if (state.added) element.chart.setOption({dataZoom: []}, {replaceMerge: ['dataZoom']});
  else element.chart.dispatchAction({type: 'dataZoom', start: state.previous[0], end: state.previous[1]});
} else {
  const plot = element.$el;
  const previous = state.previous;
  Plotly.relayout(plot, previous.range && previous.autorange !== true
    ? {'xaxis.range': previous.range} : {'xaxis.autorange': true});
}
'''


def view_actions(client: Client, page: PageContext, allowed: Any) -> list[Action]:
    """The built-ins that make sense for this page, with element choices limited to what it holds."""
    wanted = set(BUILTIN_VIEW_ACTIONS if allowed is True else allowed or ())
    grids = {snapshot.id: snapshot for snapshot in page.elements if _is(client, snapshot, 'AgGrid') and snapshot.table}
    charts = {snapshot.id: snapshot for snapshot in page.elements
              if (_is(client, snapshot, 'EChart') or _is(client, snapshot, 'Plotly')) and snapshot.series}
    maps = {snapshot.id: snapshot for snapshot in page.elements if _is(client, snapshot, 'Leaflet')}
    # A table that asks the server for its rows does its own filtering and sorting there.
    tables = {snapshot.id: snapshot for snapshot in page.elements if _is(client, snapshot, 'Table') and snapshot.table
              and 'rowsNumber' not in (element_of(client, snapshot).pagination or {})}
    sections = {snapshot.id: snapshot for snapshot in page.elements
                if snapshot.reveal is not None and snapshot.hidden_reason}
    actions = []
    if grids and 'filter_table' in wanted:
        actions.append(_filter_table(client, grids))
    if tables and 'search_table' in wanted:
        actions.append(_search_table(client, tables))
    if (grids or tables) and 'sort_table' in wanted:
        actions.append(_sort_table(client, {**grids, **tables}))
    if (grids or tables) and 'clear_table_filters' in wanted:
        actions.append(_clear_filters(client, {**grids, **tables}))
    zoomable = {key: value for key, value in charts.items() if _has_horizontal_axis(client, value)}
    if zoomable and 'zoom_chart' in wanted:
        actions.append(_zoom_chart(client, zoomable))
    if charts and 'set_series_visible' in wanted:
        actions.append(_series_visible(client, charts))
    if maps and 'zoom_map' in wanted:
        actions.append(_zoom_map(client, maps))
    if sections and 'open_section' in wanted:
        actions.append(_open_section(client, sections))
    return actions


def _has_horizontal_axis(client: Client, snapshot: ElementSnapshot) -> bool:
    """Plotly charts have an x axis unless every trace is a pie or the like. ECharts ones need an xAxis."""
    element = element_of(client, snapshot)
    if element is None:
        return False
    if 'EChart' in _compat.class_names(element):
        return bool(element.options.get('xAxis'))
    figure = getattr(element, 'figure', None)
    data = figure.get('data') if isinstance(figure, dict) else getattr(figure, 'data', None)
    types = [(trace.get('type') if isinstance(trace, dict) else getattr(trace, 'type', None)) or 'scatter'
             for trace in data or ()]
    return any(str(kind) not in _NO_X_AXIS for kind in types)


def element_of(client: Client, snapshot: ElementSnapshot) -> Element | None:
    return client.elements.get(snapshot.handle) if isinstance(snapshot.handle, int) else None


def _is(client: Client, snapshot: ElementSnapshot, class_name: str) -> bool:
    element = element_of(client, snapshot)
    return element is not None and class_name in _compat.class_names(element)


def choice(snapshots: dict[str, ElementSnapshot], what: str) -> dict[str, Any]:
    return {'type': 'string', 'enum': list(snapshots)[:MAX_CHOICES], 'title': what,
            'description': 'The element ID from the page state.'}


def view_action(name: str, description: str, label: str, parameters: dict[str, Any],
            function: Callable[..., Any], optional: tuple[str, ...] = ()) -> Action:
    return Action(name=name, description=description, label=label, level='view', confirm=False, function=function,
                  parameters={'type': 'object', 'properties': parameters,
                              'required': [key for key in parameters if key not in optional]})


@asynccontextmanager
async def _mounted(client: Client, snapshot: ElementSnapshot) -> AsyncIterator[tuple[Element, Callable[[], None] | None]]:
    """The live element, mounted in the browser. Opens its section first if it has to, and gives how to close it.

    If the action fails, the section is closed again, as a failed action has no Undo. Once an action has asked the
    browser for a change it must not fail on a timeout: see _in_time.
    """
    element = element_of(client, snapshot)
    if element is None or element.is_deleted:
        raise ActionError(f'{snapshot.id} is not on the page any more.')
    close = None
    try:
        if not await _is_mounted(client, element, CALL_TIMEOUT):
            if snapshot.reveal is None:
                raise ActionError(f'{snapshot.id} is not showing in the browser, and cannot be opened.')
            close = _open(snapshot)
            loop = asyncio.get_running_loop()
            deadline = loop.time() + MOUNT_TIMEOUT
            while not await _is_mounted(client, element, max(deadline - loop.time(), 0.1)):
                if loop.time() > deadline:
                    raise ActionError(f'{snapshot.id} did not load in the browser in time.')
                await asyncio.sleep(0.05)
        yield element, close
    except Exception as error:
        if close is not None:
            close()
        if isinstance(error, TimeoutError):
            raise ActionError('The browser did not answer in time, so nothing was changed.') from error
        raise


async def _is_mounted(client: Client, element: Element, seconds: float) -> bool:
    try:
        return bool(await client.run_javascript(f'return !!getElement({int(element.id)})', timeout=seconds))
    except Exception:
        return False


async def _in_time(change: Awaitable[Any]) -> bool:
    """Wait for a change in the browser, and return whether it answered.

    A browser that is busy still makes the change when it gets to it. So an action that ran out of time cannot say that
    it failed: it says that it does not know, and still offers Undo.
    """
    try:
        await change
    except TimeoutError:
        return False
    return True


def _unconfirmed(what: str) -> str:
    return (f'{what}: the browser is busy and did not confirm this in time. It may be done already or in a moment. '
            'Tell the user that you could not confirm it, and that they can undo it.')


def _open(snapshot: ElementSnapshot) -> Callable[[], None]:
    """Open the tabs and sections around an element, and return how to put them back."""
    steps = getattr(snapshot.reveal, 'args', (None, ()))[1]
    client = getattr(snapshot.reveal, 'args', (None,))[0]
    previous = [(element_id, client.elements[element_id].value) for element_id, _ in steps
                if client is not None and element_id in client.elements]
    snapshot.reveal()

    def close() -> None:
        for element_id, value in reversed(previous):
            element = client.elements.get(element_id)
            if element is not None:
                element.value = value

    return close


def show(client: Client, snapshot: ElementSnapshot) -> tuple[Element, Callable[[], None] | None]:
    """The live element, for actions the server can do alone. Opens its section if the user cannot see it."""
    element = element_of(client, snapshot)
    if element is None or element.is_deleted:
        raise ActionError(f'{snapshot.id} is not on the page any more.')
    if not snapshot.hidden_reason:
        return element, None
    if snapshot.reveal is None:
        raise ActionError(f'{snapshot.id} is not on screen, and cannot be opened.')
    return element, _open(snapshot)


def undo_all(*steps: Callable[[], Any] | None) -> Callable[[], Any]:
    async def undo() -> None:
        for step in steps:
            if step is not None:
                result = step()
                if asyncio.iscoroutine(result):
                    await result
    return undo


def _column(snapshot: ElementSnapshot, name: str) -> str:
    table = snapshot.table
    for column in table.columns:
        if name in (column, table.label(column)):
            return column
    for column in table.columns:
        if name.lower() in (column.lower(), table.label(column).lower()):
            return column
    raise ActionError(f'{snapshot.id} has no column named {name}. Columns: {", ".join(table.columns)}')


def _definition(element: Element, field: str) -> dict[str, Any]:
    def walk(definitions: list[Any]) -> dict[str, Any] | None:
        for definition in definitions or ():
            if not isinstance(definition, dict):
                continue
            if 'children' in definition and (found := walk(definition['children'])):
                return found
            if field in (definition.get('field'), definition.get('colId')):
                return definition
        return None

    options = element.options
    found = walk(options.get('columnDefs') or [])
    default = options.get('defaultColDef') or {}
    return {**default, **(found or {})}


def _filter_table(client: Client, grids: dict[str, ElementSnapshot]) -> Action:
    async def filter_table(element_id: str, column: str, op: str, value: Any) -> Undoable:
        snapshot = grids[element_id]
        field = _column(snapshot, column)
        async with _mounted(client, snapshot) as (element, close):
            definition = _definition(element, field)
            kind = definition.get('filter')
            if not kind:
                raise ActionError(f'The {snapshot.table.label(field)} column of {element_id} cannot be filtered.')
            numeric = kind == 'agNumberColumnFilter'
            types = _NUMBER_TYPES if numeric else _TEXT_TYPES
            if op not in types:
                allowed = ', '.join(types)
                raise ActionError(f'The {snapshot.table.label(field)} column has a {"number" if numeric else "text"} filter, '
                                  f'which supports: {allowed}.')
            if numeric:
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    raise ActionError(f'The {snapshot.table.label(field)} column needs a number.') from None
            entry = {'filterType': 'number' if numeric else 'text', 'type': types[op],
                     'filter': value if numeric else str(value)}
            previous = await element.run_grid_method('getFilterModel', timeout=CALL_TIMEOUT) or {}
            text = f'{snapshot.label or element_id}: {snapshot.table.label(field)} {op.replace("_", " ")} {value}'
            undo = undo_all(_restore_filter(element, previous), close)
            if not await _in_time(element.run_grid_method('setFilterModel', {**previous, field: entry},
                                                          timeout=CALL_TIMEOUT)):
                return Undoable(_unconfirmed(f'Filter {text}'), undo)
            return Undoable(f'Filtered {text}.{await _rows_shown(element)}', undo)

    return view_action('filter_table', 'Filter a grid the user sees, adding to the filters already on it. Use it only '
                   'when the user asks to filter or show part of the data.', 'Filter a table', {
                       'element_id': choice(grids, 'table'),
                       'column': {'type': 'string', 'title': 'column', 'description': 'Column name or header.'},
                       'op': {'type': 'string', 'enum': list(FILTER_OPS), 'title': 'condition'},
                       'value': {'type': ['string', 'number'], 'title': 'value'},
                   }, filter_table)


def _restore_filter(element: Element, previous: dict[str, Any]) -> Callable[[], Any]:
    async def restore() -> None:
        await element.run_grid_method('setFilterModel', previous or None, timeout=CALL_TIMEOUT)
    return restore


async def _rows_shown(element: Element) -> str:
    """How many rows the grid shows, to follow what was done. Nothing if the browser does not say in time."""
    try:
        return f' {await element.run_grid_method("getDisplayedRowCount", timeout=CALL_TIMEOUT)} rows are shown now.'
    except TimeoutError:
        return ''


def _clear_filters(client: Client, grids: dict[str, ElementSnapshot]) -> Action:
    async def clear_table_filters(element_id: str) -> Undoable:
        snapshot = grids[element_id]
        if _is(client, snapshot, 'Table'):
            return _set_table_search(client, snapshot, '')
        async with _mounted(client, snapshot) as (element, close):
            previous = await element.run_grid_method('getFilterModel', timeout=CALL_TIMEOUT) or {}
            undo = undo_all(_restore_filter(element, previous), close)
            name = snapshot.label or element_id
            if not await _in_time(element.run_grid_method('setFilterModel', None, timeout=CALL_TIMEOUT)):
                return Undoable(_unconfirmed(f'Clear the filters on {name}'), undo)
            return Undoable(f'Cleared the filters on {name}.{await _rows_shown(element)}', undo)

    return view_action('clear_table_filters', 'Remove every filter from a grid the user sees.', 'Clear table filters',
                   {'element_id': choice(grids, 'table')}, clear_table_filters)


def _sort_table(client: Client, grids: dict[str, ElementSnapshot]) -> Action:
    async def sort_table(element_id: str, column: str, descending: bool = False) -> Undoable:
        snapshot = grids[element_id]
        field = _column(snapshot, column)
        if _is(client, snapshot, 'Table'):
            return _sort_plain_table(client, snapshot, field, descending)
        async with _mounted(client, snapshot) as (element, close):
            previous = await element.run_grid_method('getColumnState', timeout=CALL_TIMEOUT) or []

            async def restore() -> None:
                await element.run_grid_method('applyColumnState', {
                    'state': [{'colId': state.get('colId'), 'sort': state.get('sort'),
                               'sortIndex': state.get('sortIndex')} for state in previous if isinstance(state, dict)],
                    'defaultState': {'sort': None}}, timeout=CALL_TIMEOUT)

            undo = undo_all(restore, close)
            if not await _in_time(element.run_grid_method('applyColumnState', {
                    'state': [{'colId': field, 'sort': 'desc' if descending else 'asc'}],
                    'defaultState': {'sort': None}}, timeout=CALL_TIMEOUT)):
                return Undoable(_unconfirmed(f'Sort {snapshot.label or element_id} by {snapshot.table.label(field)}'), undo)
            return Undoable(_sorted_text(snapshot, field, descending), undo)

    return view_action('sort_table', 'Sort a grid the user sees by one column.', 'Sort a table', {
        'element_id': choice(grids, 'table'),
        'column': {'type': 'string', 'title': 'column', 'description': 'Column name or header.'},
        'descending': {'type': 'boolean', 'title': 'high to low', 'description': 'Sort from high to low.'},
    }, sort_table, optional=('descending',))


def _sorted_text(snapshot: ElementSnapshot, field: str, descending: bool) -> str:
    direction = 'high to low' if descending else 'low to high'
    return f'Sorted {snapshot.label or snapshot.id} by {snapshot.table.label(field)}, {direction}.'


# ui.table filters and sorts in the browser from props the server owns, so these need no JavaScript. Its filter is one
# text for the whole table, not one per column, so it has its own action rather than a filter_table that means less.


def _search_table(client: Client, tables: dict[str, ElementSnapshot]) -> Action:
    async def search_table(element_id: str, text: str) -> Undoable:
        return _set_table_search(client, tables[element_id], text.strip())

    return view_action('search_table', 'Show only the rows of a table that contain a text in any column, replacing the '
                   'search already on it. It cannot look in one column only or compare numbers. Use it only when the '
                   'user asks to filter or search the table.', 'Search a table', {
                       'element_id': choice(tables, 'table'),
                       'text': {'type': 'string', 'title': 'text', 'description': 'The text rows must contain.'},
                   }, search_table)


def _set_table_search(client: Client, snapshot: ElementSnapshot, text: str) -> Undoable:
    element, close = show(client, snapshot)
    previous = element.filter
    element.filter = text

    def restore() -> None:
        element.filter = previous

    name = snapshot.label or snapshot.id
    result = f'{name} now shows only rows with "{text}" in any column.' if text else f'Cleared the filter on {name}.'
    return Undoable(result, undo_all(restore, close))


def _sort_plain_table(client: Client, snapshot: ElementSnapshot, field: str, descending: bool) -> Undoable:
    element, close = show(client, snapshot)
    name = next((str(column.get('name') or field) for column in element.columns
                 if field in (column.get('field'), column.get('name'))), field)
    previous = {key: element.pagination.get(key) for key in ('sortBy', 'descending')}

    def sort(state: dict[str, Any]) -> None:
        # Through the prop: assigning element.pagination would also show the page controls of a table without any.
        element.props['pagination'] = {**element.pagination, **state}
        element.update()

    sort({'sortBy': name, 'descending': descending})
    return Undoable(_sorted_text(snapshot, field, descending), undo_all(lambda: sort(previous), close))


async def _chart_state(client: Client, element: Element) -> dict[str, Any]:
    state = await client.run_javascript(_CHART_STATE % {'id': int(element.id)}, timeout=CALL_TIMEOUT)
    if not isinstance(state, dict):
        raise ActionError('The chart did not answer in the browser.')
    return state


def _zoom_chart(client: Client, charts: dict[str, ElementSnapshot]) -> Action:
    async def zoom_chart(element_id: str, start: float | None = None, end: float | None = None,
                         from_value: str | float | None = None, to_value: str | float | None = None) -> Undoable:
        snapshot = charts[element_id]
        by_value = from_value is not None or to_value is not None
        if by_value:
            if from_value is None or to_value is None:
                raise ActionError('Give both from_value and to_value, or start and end as percentages.')
        else:
            start = 0 if start is None else start
            end = 100 if end is None else end
            if not 0 <= start < end <= 100:
                raise ActionError('start and end are percentages of the axis, with 0 <= start < end <= 100.')
        arguments = {'start': start, 'end': end,
                     'from': from_value if by_value else None, 'to': to_value if by_value else None}
        name = snapshot.label or element_id
        async with _mounted(client, snapshot) as (element, close):
            # Read before the zoom, so Undo works even if the browser does not answer the zoom in time.
            state = await client.run_javascript(_ZOOM_STATE % {'id': int(element.id)}, timeout=CALL_TIMEOUT)
            if not isinstance(state, dict):
                raise ActionError('The chart did not answer in the browser.')

            async def restore() -> None:
                await client.run_javascript(_UNZOOM_CHART % {'id': int(element.id), 'state': json.dumps(state)},
                                            timeout=CALL_TIMEOUT)

            undo = undo_all(restore, close)
            try:
                result = await client.run_javascript(
                    _ZOOM_CHART % {'id': int(element.id), 'args': json.dumps(arguments, default=str)},
                    timeout=CALL_TIMEOUT)
            except TimeoutError:
                return Undoable(_unconfirmed(f'Zoom {name}'), undo)
            if not isinstance(result, dict):
                raise ActionError('The chart did not answer in the browser.')
            if result.get('error'):
                raise ActionError(str(result['error']))
            shown = result.get('shown')
            if isinstance(shown, list) and len(shown) == 2:
                where = f'from {shown[0]} to {shown[1]}' if shown[0] != shown[1] else f'to {shown[0]}'
            else:
                where = f'to {start:g}% to {end:g}% of its axis'
            return Undoable(f'Zoomed {name} {where}.', undo)

    return view_action('zoom_chart', 'Zoom a chart the user sees to part of its horizontal axis. Give from_value and '
                   'to_value as axis labels, dates or numbers, such as "Mon 21 Dec" and "Wed 23 Dec", or start and '
                   'end as percentages of the axis. Use start 0 and end 100 to show all of it.', 'Zoom a chart', {
                       'element_id': choice(charts, 'chart'),
                       'from_value': {'type': ['string', 'number'], 'title': 'from',
                                      'description': 'First axis label, date or number to show.'},
                       'to_value': {'type': ['string', 'number'], 'title': 'to',
                                    'description': 'Last axis label, date or number to show.'},
                       'start': {'type': 'number', 'title': 'from %'},
                       'end': {'type': 'number', 'title': 'to %'},
                   }, zoom_chart, optional=('from_value', 'to_value', 'start', 'end'))


def _zoom_map(client: Client, maps: dict[str, ElementSnapshot]) -> Action:
    async def zoom_map(element_id: str, latitude: float, longitude: float, zoom: float | None = None) -> Undoable:
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            raise ActionError('latitude must be between -90 and 90, and longitude between -180 and 180.')
        if zoom is not None and not MIN_MAP_ZOOM <= zoom <= MAX_MAP_ZOOM:
            raise ActionError(f'zoom goes from {MIN_MAP_ZOOM} (the whole world) to {MAX_MAP_ZOOM} (a street).')
        snapshot = maps[element_id]
        async with _mounted(client, snapshot) as (element, close):
            center, previous_zoom = _map_view(element)

            async def restore() -> None:
                await _set_map_view(element, center, previous_zoom)

            undo = undo_all(restore, close)
            where = f'{snapshot.label or element_id} to {latitude:.4g}, {longitude:.4g}'
            try:
                settled_zoom = await _set_map_view(element, (latitude, longitude),
                                                   previous_zoom if zoom is None else zoom)
            except TimeoutError:
                return Undoable(_unconfirmed(f'Move {where}'), undo)
            return Undoable(f'Moved {where} at zoom {settled_zoom:g}.', undo)

    return view_action('zoom_map', 'Centre a map the user sees on a place and zoom it. Give the latitude and longitude '
                   'of the place, for example of a city, and a zoom from 1 (the whole world) to 18 (a street): '
                   'about 6 shows a country, 10 a city. Leave zoom out to keep the current one.', 'Move a map', {
                       'element_id': choice(maps, 'map'),
                       'latitude': {'type': 'number', 'title': 'latitude'},
                       'longitude': {'type': 'number', 'title': 'longitude'},
                       'zoom': {'type': 'number', 'title': 'zoom'},
                   }, zoom_map, optional=('zoom',))


def _map_view(element: Element) -> tuple[tuple[float, float], float]:
    """Where the map is now, as the browser last reported it."""
    center = getattr(element, 'center', None)
    if isinstance(center, dict):
        center = (center.get('lat'), center.get('lng'))
    latitude, longitude = (float(value) for value in center)
    return (latitude, longitude), float(getattr(element, 'zoom', 1))


async def _set_map_view(element: Element, center: tuple[float, float], zoom: float) -> float:
    """Move the map without animation, so the capture after the action shows it in place. Return its new zoom.

    That zoom can differ from the one asked for: Leaflet rounds it to the map's zoomSnap (whole numbers unless the
    app changes it) and keeps it between minZoom and maxZoom. So the map is asked which zoom it settled on.

    setView is not awaited: it returns the map itself, which cannot be sent back. The map reports its new view with
    moveend, which NiceGUI keeps in element.center and element.zoom, so that is what is waited for.

    :raises TimeoutError: if the browser is busy. The map may still move when it gets to it
    """
    def there() -> bool:
        try:
            (latitude, longitude), now = _map_view(element)
        except (TypeError, ValueError):
            return False
        # Leaflet rounds the view to whole pixels, so the centre it reports can be off by a pixel or so.
        near = 2 * 360 / (256 * 2**zoom)
        return abs(latitude - center[0]) < near and abs(longitude - center[1]) < near and abs(now - zoom) < 1e-6

    if there():
        return zoom
    deadline = asyncio.get_running_loop().time() + CALL_TIMEOUT
    element.run_map_method('setView', list(center), zoom, {'animate': False})
    # NiceGUI sends a call that is not awaited on the event loop's next turn. Without this pause, some versions, such
    # as 3.19, send getZoom first, and it answers with the old zoom.
    await asyncio.sleep(0)
    try:
        zoom = float(await element.run_map_method('getZoom', timeout=CALL_TIMEOUT))
    except (TypeError, ValueError) as error:
        raise ActionError('The map did not answer in the browser.') from error
    while not there():
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError('The map did not move in the browser in time.')
        await asyncio.sleep(0.05)
    return zoom


def _series_visible(client: Client, charts: dict[str, ElementSnapshot]) -> Action:
    async def set_series_visible(element_id: str, series: str, visible: bool) -> Undoable:
        snapshot = charts[element_id]
        # A candlestick is read as several series, but the chart shows and hides it whole, by its own name.
        names = list(dict.fromkeys(item.chart_name for item in snapshot.series or []))
        parts = {item.name.lower(): item.chart_name for item in snapshot.series or []}
        name = next((item for item in names if item.lower() == series.lower()), parts.get(series.lower()))
        if name is None:
            raise ActionError(f'{element_id} has no series named {series}. Series: {", ".join(names)}')
        async with _mounted(client, snapshot) as (element, close):
            state = await _chart_state(client, element)
            if state.get('kind') == 'echart':
                was = state.get('legend', {}).get(name, True) is not False

                async def show_series(show: Any) -> None:
                    # legendToggle does nothing on a legend without explicit data, so select and unselect are used.
                    # They fire legendselected and legendunselected, not the legendselectchanged of a click.
                    await element.run_chart_method(
                        'dispatchAction', {'type': 'legendSelect' if show else 'legendUnSelect', 'name': name},
                        timeout=CALL_TIMEOUT)

                wanted = visible
            else:
                index = next((i for i, item in enumerate(state.get('names', []))
                              if str(item).lower() == name.lower()), None)
                if index is None:
                    raise ActionError(f'{element_id} has no series named {series} in the browser.')
                was = state.get('visible', [])[index] if index < len(state.get('visible', [])) else True

                async def show_series(show: Any) -> None:
                    await element.run_plot_method('restyle', {'visible': show}, [index], timeout=CALL_TIMEOUT)

                wanted = True if visible else 'legendonly'
            undo = undo_all(lambda: show_series(was), close)
            where = f'{name} on {snapshot.label or element_id}'
            if not await _in_time(show_series(wanted)):
                return Undoable(_unconfirmed(f'{"Show" if visible else "Hide"} {where}'), undo)
            return Undoable(f'{"Showed" if visible else "Hid"} {where}.', undo)

    return view_action('set_series_visible', 'Show or hide one series of a chart the user sees.', 'Show or hide a series', {
        'element_id': choice(charts, 'chart'),
        'series': {'type': 'string', 'title': 'series'},
        'visible': {'type': 'boolean', 'title': 'visible'},
    }, set_series_visible)


def _open_section(client: Client, sections: dict[str, ElementSnapshot]) -> Action:
    async def open_section(element_id: str) -> Undoable:
        snapshot = sections[element_id]
        close = _open(snapshot)
        return Undoable(f'Opened {snapshot.section or snapshot.label or element_id} so the user sees {element_id}.',
                        undo_all(close))

    return view_action('open_section', 'Open the tab, slide or collapsed section that holds an element, so the user sees '
                   'it. Use it when the user asks to see or go to something that is not on screen.', 'Open a section',
                   {'element_id': choice(sections, 'element')}, open_section)
