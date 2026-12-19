"""Built-in view actions: filter, sort and zoom what the user sees, and open sections (ACT-7).

They only change presentation, so they run without asking, and each one offers Undo. They act on
the elements of one capture, bound to its client, and only on elements that capture could read:
a withheld element or column is not offered. An element on a tab that was never opened is not
mounted in the browser, so its section is opened first, and the user sees that happen.

The built-ins use the components' own APIs, so the browser events an app may listen for still fire:
filterChanged and sortChanged for grids, and datazoom for charts. Showing or hiding an ECharts series
fires legendselected or legendunselected, not the legendselectchanged that a click on the legend fires.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import MappingProxyType
from typing import Any

from nicegui.client import Client
from nicegui.element import Element

from ...actions import BUILTIN_VIEW_ACTIONS, Action, ActionError, Undoable
from ...page import ElementSnapshot, PageContext
from . import _compat

MOUNT_TIMEOUT = 2.0
MAX_CHOICES = 50
"""The most elements one built-in offers, so its schema stays small."""
FILTER_OPS = ('equals', 'not_equals', 'contains', 'gt', 'gte', 'lt', 'lte')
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


def view_actions(client: Client, page: PageContext, allowed: Any) -> list[Action]:
    """The built-ins that make sense for this page, with element choices limited to what it holds."""
    wanted = set(BUILTIN_VIEW_ACTIONS if allowed is True else allowed or ())
    grids = {snapshot.id: snapshot for snapshot in page.elements if _is(client, snapshot, 'AgGrid') and snapshot.table}
    echarts = {snapshot.id: snapshot for snapshot in page.elements if _is(client, snapshot, 'EChart')}
    charts = {snapshot.id: snapshot for snapshot in page.elements
              if (_is(client, snapshot, 'EChart') or _is(client, snapshot, 'Plotly')) and snapshot.series}
    sections = {snapshot.id: snapshot for snapshot in page.elements
                if snapshot.reveal is not None and snapshot.hidden_reason}
    actions = []
    if grids and 'filter_table' in wanted:
        actions.append(_filter_table(client, grids))
    if grids and 'sort_table' in wanted:
        actions.append(_sort_table(client, grids))
    if grids and 'clear_table_filters' in wanted:
        actions.append(_clear_filters(client, grids))
    zoomable = {key: value for key, value in echarts.items() if _element(client, value) is not None
                and _element(client, value).options.get('dataZoom')}
    if zoomable and 'zoom_chart' in wanted:
        actions.append(_zoom_chart(client, zoomable))
    if charts and 'set_series_visible' in wanted:
        actions.append(_series_visible(client, charts))
    if sections and 'open_section' in wanted:
        actions.append(_open_section(client, sections))
    return actions


def _element(client: Client, snapshot: ElementSnapshot) -> Element | None:
    return client.elements.get(snapshot.handle) if isinstance(snapshot.handle, int) else None


def _is(client: Client, snapshot: ElementSnapshot, class_name: str) -> bool:
    element = _element(client, snapshot)
    return element is not None and class_name in _compat.class_names(element)


def _choice(snapshots: dict[str, ElementSnapshot], what: str) -> dict[str, Any]:
    return {'type': 'string', 'enum': list(snapshots)[:MAX_CHOICES], 'title': what,
            'description': 'The element ID from the page state.'}


def _action(name: str, description: str, label: str, parameters: dict[str, Any],
            function: Callable[..., Any], optional: tuple[str, ...] = ()) -> Action:
    return Action(name=name, description=description, label=label, level='view', confirm=False, function=function,
                  parameters={'type': 'object', 'properties': parameters,
                              'required': [key for key in parameters if key not in optional]})


async def _mounted(client: Client, snapshot: ElementSnapshot) -> tuple[Element, Callable[[], None] | None]:
    """The live element, mounted in the browser. Opens its section first if it has to, and returns how to close it."""
    element = _element(client, snapshot)
    if element is None or element.is_deleted:
        raise ActionError(f'{snapshot.id} is not on the page any more.')
    undo_section = None
    if not await _is_mounted(client, element):
        if snapshot.reveal is None:
            raise ActionError(f'{snapshot.id} is not showing in the browser, and cannot be opened.')
        undo_section = _open(snapshot)
        deadline = asyncio.get_running_loop().time() + MOUNT_TIMEOUT
        while not await _is_mounted(client, element):
            if asyncio.get_running_loop().time() > deadline:
                undo_section()
                raise ActionError(f'{snapshot.id} did not load in the browser in time.')
            await asyncio.sleep(0.05)
    return element, undo_section


async def _is_mounted(client: Client, element: Element) -> bool:
    try:
        return bool(await client.run_javascript(f'return !!getElement({int(element.id)})', timeout=1.0))
    except Exception:
        return False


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


def _undo(*steps: Callable[[], Any] | None) -> Callable[[], Any]:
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
        element, close = await _mounted(client, snapshot)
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
        previous = await element.run_grid_method('getFilterModel') or {}
        await element.run_grid_method('setFilterModel', {**previous, field: entry})
        shown = await element.run_grid_method('getDisplayedRowCount')
        restore = _restore_filter(element, previous)
        text = f'{snapshot.label or element_id}: {snapshot.table.label(field)} {op.replace("_", " ")} {value}'
        return Undoable(f'Filtered {text}. {shown} rows are shown now.', _undo(restore, close))

    return _action('filter_table', 'Filter a grid the user sees, adding to the filters already on it. Use it only '
                   'when the user asks to filter or show part of the data.', 'Filter a table', {
                       'element_id': _choice(grids, 'table'),
                       'column': {'type': 'string', 'title': 'column', 'description': 'Column name or header.'},
                       'op': {'type': 'string', 'enum': list(FILTER_OPS), 'title': 'condition'},
                       'value': {'type': ['string', 'number'], 'title': 'value'},
                   }, filter_table)


def _restore_filter(element: Element, previous: dict[str, Any]) -> Callable[[], Any]:
    async def restore() -> None:
        await element.run_grid_method('setFilterModel', previous or None)
    return restore


def _clear_filters(client: Client, grids: dict[str, ElementSnapshot]) -> Action:
    async def clear_table_filters(element_id: str) -> Undoable:
        snapshot = grids[element_id]
        element, close = await _mounted(client, snapshot)
        previous = await element.run_grid_method('getFilterModel') or {}
        await element.run_grid_method('setFilterModel', None)
        shown = await element.run_grid_method('getDisplayedRowCount')
        return Undoable(f'Cleared the filters on {snapshot.label or element_id}. {shown} rows are shown now.',
                        _undo(_restore_filter(element, previous), close))

    return _action('clear_table_filters', 'Remove every filter from a grid the user sees.', 'Clear table filters',
                   {'element_id': _choice(grids, 'table')}, clear_table_filters)


def _sort_table(client: Client, grids: dict[str, ElementSnapshot]) -> Action:
    async def sort_table(element_id: str, column: str, descending: bool = False) -> Undoable:
        snapshot = grids[element_id]
        field = _column(snapshot, column)
        element, close = await _mounted(client, snapshot)
        previous = await element.run_grid_method('getColumnState') or []
        await element.run_grid_method('applyColumnState', {
            'state': [{'colId': field, 'sort': 'desc' if descending else 'asc'}], 'defaultState': {'sort': None}})

        async def restore() -> None:
            await element.run_grid_method('applyColumnState', {
                'state': [{'colId': state.get('colId'), 'sort': state.get('sort'), 'sortIndex': state.get('sortIndex')}
                          for state in previous if isinstance(state, dict)], 'defaultState': {'sort': None}})

        direction = 'high to low' if descending else 'low to high'
        return Undoable(f'Sorted {snapshot.label or element_id} by {snapshot.table.label(field)}, {direction}.',
                        _undo(restore, close))

    return _action('sort_table', 'Sort a grid the user sees by one column.', 'Sort a table', {
        'element_id': _choice(grids, 'table'),
        'column': {'type': 'string', 'title': 'column', 'description': 'Column name or header.'},
        'descending': {'type': 'boolean', 'title': 'high to low', 'description': 'Sort from high to low.'},
    }, sort_table, optional=('descending',))


async def _chart_state(client: Client, element: Element) -> dict[str, Any]:
    state = await client.run_javascript(_CHART_STATE % {'id': int(element.id)}, timeout=1.0)
    if not isinstance(state, dict):
        raise ActionError('The chart did not answer in the browser.')
    return state


def _zoom_chart(client: Client, charts: dict[str, ElementSnapshot]) -> Action:
    async def zoom_chart(element_id: str, start: float, end: float) -> Undoable:
        if not 0 <= start < end <= 100:
            raise ActionError('start and end are percentages of the axis, with 0 <= start < end <= 100.')
        snapshot = charts[element_id]
        element, close = await _mounted(client, snapshot)
        previous = (await _chart_state(client, element)).get('zoom') or [0, 100]
        await element.run_chart_method('dispatchAction', {'type': 'dataZoom', 'start': start, 'end': end})

        async def restore() -> None:
            await element.run_chart_method('dispatchAction', {'type': 'dataZoom', 'start': previous[0],
                                                              'end': previous[1]})

        return Undoable(f'Zoomed {snapshot.label or element_id} to {start:g}% to {end:g}% of its axis.',
                        _undo(restore, close))

    return _action('zoom_chart', 'Zoom a chart the user sees to part of its horizontal axis, given as percentages. '
                   'Use 0 and 100 to show all of it.', 'Zoom a chart', {
                       'element_id': _choice(charts, 'chart'),
                       'start': {'type': 'number', 'title': 'from %'},
                       'end': {'type': 'number', 'title': 'to %'},
                   }, zoom_chart)


def _series_visible(client: Client, charts: dict[str, ElementSnapshot]) -> Action:
    async def set_series_visible(element_id: str, series: str, visible: bool) -> Undoable:
        snapshot = charts[element_id]
        names = [item.name for item in snapshot.series or []]
        name = next((item for item in names if item.lower() == series.lower()), None)
        if name is None:
            raise ActionError(f'{element_id} has no series named {series}. Series: {", ".join(names)}')
        element, close = await _mounted(client, snapshot)
        state = await _chart_state(client, element)
        if state.get('kind') == 'echart':
            was = state.get('legend', {}).get(name, True) is not False

            def select(show: bool) -> Callable[[], Any]:
                async def run() -> None:
                    # legendToggle does nothing on a legend without explicit data, so select and unselect are used.
                    # They fire legendselected and legendunselected, not the legendselectchanged of a click.
                    await element.run_chart_method('dispatchAction', {'type': 'legendSelect' if show else 'legendUnSelect',
                                                                      'name': name})
                return run

            await select(visible)()
            restore = select(was)
        else:
            index = next((i for i, item in enumerate(state.get('names', [])) if str(item).lower() == name.lower()), None)
            if index is None:
                raise ActionError(f'{element_id} has no series named {series} in the browser.')
            was_value = state.get('visible', [])[index] if index < len(state.get('visible', [])) else True
            await element.run_plot_method('restyle', {'visible': True if visible else 'legendonly'}, [index])

            async def restore() -> None:
                await element.run_plot_method('restyle', {'visible': was_value}, [index])

        verb = 'Showed' if visible else 'Hid'
        return Undoable(f'{verb} {name} on {snapshot.label or element_id}.', _undo(restore, close))

    return _action('set_series_visible', 'Show or hide one series of a chart the user sees.', 'Show or hide a series', {
        'element_id': _choice(charts, 'chart'),
        'series': {'type': 'string', 'title': 'series'},
        'visible': {'type': 'boolean', 'title': 'visible'},
    }, set_series_visible)


def _open_section(client: Client, sections: dict[str, ElementSnapshot]) -> Action:
    async def open_section(element_id: str) -> Undoable:
        snapshot = sections[element_id]
        close = _open(snapshot)
        return Undoable(f'Opened {snapshot.section or snapshot.label or element_id} so the user sees {element_id}.',
                        _undo(close))

    return _action('open_section', 'Open the tab, slide or collapsed section that holds an element, so the user sees '
                   'it. Use it when the user asks to see or go to something that is not on screen.', 'Open a section',
                   {'element_id': _choice(sections, 'element')}, open_section)
