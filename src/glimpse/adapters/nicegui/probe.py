"""Read state that only the browser holds: grid filters and sort, chart zoom and legend (CAP-5).

The probe asks the browser for facts, not data. A grid returns row indices, and the server
looks those rows up in its own copy. That keeps messages small, and it means a tampered
browser can only change what its own user's assistant is told about row order.

If the probe fails, the page is still captured from the server, and the context says so. A
silent failure here would produce confident answers about rows the user has filtered out.

Elements on other tabs are probed too. A tab the user has opened stays mounted, with its
filters, after they leave it. One they have not opened is not mounted, and shows the
server's data when they do, so for those the server's copy is the view.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from nicegui.client import Client

from ...config import GlimpseConfig
from ...page import ElementSnapshot, Series

log = logging.getLogger('glimpse')

MAX_INDICES = 50_000
"""Keeps the reply under Socket.IO's 1 MB message limit. Past that, the context says rows are partial."""
MAX_SELECTED = 20
MAX_CATEGORIES = 5_000

_SCRIPT = r'''
const read = (id, reader) => {
  const element = getElement(id);
  if (!element) return {unmounted: true};
  try { return reader(element); } catch (error) { return {error: String(error)}; }
};
const out = {grids: {}, echarts: {}, plotlies: {}};
for (const id of %(grids)s) out.grids[id] = read(id, (element) => {
  const api = element.api;
  const rows = [];
  let total = 0;
  api.forEachNodeAfterFilterAndSort((node) => {
    if (node.group) return;
    total += 1;
    if (rows.length < %(max_indices)d) rows.push(node.sourceRowIndex);
  });
  const paginated = api.paginationIsLastPageFound ? api.getGridOption('pagination') : false;
  return {
    rows, total,
    filter: api.getFilterModel(),
    quick: api.getGridOption('quickFilterText') || '',
    sort: api.getColumnState().filter((c) => c.sort)
      .sort((a, b) => (a.sortIndex || 0) - (b.sortIndex || 0)).map((c) => [c.colId, c.sort]),
    displayed: api.getAllDisplayedColumns().map((c) => c.getColDef().field || c.getColId()),
    selected: api.getSelectedNodes().slice(0, %(max_selected)d).map((n) => n.sourceRowIndex),
    selected_count: api.getSelectedNodes().length,
    page: paginated ? api.paginationGetCurrentPage() + 1 : null,
    page_size: paginated ? api.paginationGetPageSize() : null,
  };
});
for (const id of %(echarts)s) out.echarts[id] = read(id, (element) => {
  const option = element.chart.getOption();
  // The model also knows the zooms that getOption() leaves out, such as the toolbox's, and the axes each one moves.
  const model = element.chart.getModel();
  const windows = {x: {}, y: {}};
  // On a time axis, a date without a time zone is in the browser's.
  const offset = (value) => typeof value === 'number' ? new Date(value).getTimezoneOffset() : null;
  model.eachComponent({mainType: 'dataZoom'}, (zoom) => zoom.eachTargetAxis((name, index) => {
    if (!windows[name]) return;
    const {start, end, startValue, endValue} = zoom.option;
    const axis = model.getComponent(name + 'Axis', index).axis;
    const labels = axis.type === 'category' ? axis.scale.getOrdinalMeta().categories.slice(startValue, endValue + 1) : null;
    windows[name][index] = {start, end, startValue, endValue, offsets: [offset(startValue), offset(endValue)], type: axis.type,
                            labels: labels && labels.length <= %(max_categories)d ? labels : null};
  }));
  // A line can cross the view between points outside it. A scatter chart shows only the points inside.
  const points = [];
  model.eachRawSeries((series) => {
    if (!['scatter', 'effectScatter'].includes(series.subType)) return;
    points[series.seriesIndex] = {x: windows.x[series.get('xAxisIndex') || 0],
                                  y: windows.y[series.get('yAxisIndex') || 0]};
  });
  return {
    zoom: windows.x[0] || null, zoom_y: windows.y[0] || null, points: Array.from(points, (item) => item || null),
    legend: option.legend && option.legend[0] ? option.legend[0].selected : null,
  };
});
for (const id of %(plotlies)s) out.plotlies[id] = read(id, (element) => {
  const plot = element.$el;
  const view = (name) => {
    const axis = plot.layout[name] || {};
    if (axis.autorange || !axis.range) return null;
    const range = axis.type === 'log' ? axis.range.map((value) => 10 ** value) : axis.range;
    // Only Plotly knows the order of its categories, so ask for the ones in view.
    const drawn = (plot._fullLayout || {})[name] || {};
    let categories = null;
    if (drawn.type === 'category' && Array.isArray(drawn._categories)) {
      categories = drawn._categories.slice(Math.max(Math.ceil(range[0]), 0), Math.max(Math.floor(range[1]) + 1, 0));
      if (categories.length > %(max_categories)d) categories = null;
    }
    return {range: range, categories: categories};
  };
  // A line can cross the view between points outside it. A trace with only markers shows the points inside.
  const points = plot.data.map((trace, index) => {
    const full = (plot._fullData || []).find((item) => item.index === index) || trace;
    if (!['scatter', 'scattergl'].includes(full.type) || !full.mode || full.mode.includes('lines')) return null;
    return view('yaxis' + (full.yaxis || 'y').slice(1));
  });
  return {...(view('xaxis') || {range: null}), points: points,
          visible: plot.data.map((t) => t.visible === undefined ? true : t.visible)};
});
return out;
'''


def build_script(grids: list[int], echarts: list[int], plotlies: list[int]) -> str:
    """Build the probe. Only integer element IDs go into the script."""
    return _SCRIPT % {
        'grids': [int(value) for value in grids],
        'echarts': [int(value) for value in echarts],
        'plotlies': [int(value) for value in plotlies],
        'max_indices': MAX_INDICES,
        'max_selected': MAX_SELECTED,
        'max_categories': MAX_CATEGORIES,
    }


async def apply_browser_state(client: Client, walker: Any, config: GlimpseConfig) -> None:
    if not (walker.grids or walker.echarts or walker.plotlies):
        return
    script = build_script([element.id for element, _ in walker.grids],
                          [item[0].id for item in walker.echarts],
                          [element.id for element, _, _ in walker.plotlies])
    try:
        result = await client.run_javascript(script, timeout=config.probe_timeout)
    except Exception as error:  # A timeout, or a client that has gone away.
        log.debug('Glimpse browser probe failed: %s', error)
        walker.notes.append(_unavailable_note(walker))
        return
    if not isinstance(result, dict):
        walker.notes.append(_unavailable_note(walker))
        return
    for element, snapshot in walker.grids:
        apply_grid_state(snapshot, _entry(result, 'grids', element.id), walker.notes)
    for element, snapshot, axis_type, categories, horizontal, groups in walker.echarts:
        apply_echart_state(snapshot, _entry(result, 'echarts', element.id), axis_type, walker.notes, categories,
                           horizontal, groups)
    for element, snapshot, traces in walker.plotlies:
        apply_plotly_state(snapshot, _entry(result, 'plotlies', element.id), walker.notes, traces)


def _entry(result: dict, group: str, element_id: int) -> dict:
    entries = result.get(group)
    entry = entries.get(str(element_id)) if isinstance(entries, dict) else None
    return entry if isinstance(entry, dict) else {'error': 'missing'}


def _unavailable_note(walker: Any) -> str:
    return ('The browser did not report its current state. Any grid filter or sort, chart zoom, or hidden legend '
            'entry the user applied in the browser is unknown, so tables and charts below may include data the '
            'user has filtered out or hidden. Say so if it matters to the answer.')


def _element_note(snapshot: ElementSnapshot) -> str:
    return (f'{snapshot.id} did not report its browser state, so it may include data the user has filtered out or '
            'hidden.')


def _shows_server_data(snapshot: ElementSnapshot, state: dict) -> bool:
    """Off screen and not mounted, such as on a tab the user has not opened: it will show the server's data."""
    return bool(state.get('unmounted')) and bool(snapshot.hidden_reason)


def _failed(state: dict) -> bool:
    return 'error' in state or bool(state.get('unmounted'))


def apply_grid_state(snapshot: ElementSnapshot, state: dict, notes: list[str]) -> None:
    table = snapshot.table
    if table is None or _shows_server_data(snapshot, state):
        return
    if _failed(state) or not isinstance(state.get('rows'), list):
        notes.append(_element_note(snapshot))
        return
    source = table.rows
    indices = [index for index in state['rows'] if isinstance(index, int) and 0 <= index < len(source)]
    total = state.get('total') if isinstance(state.get('total'), int) else len(indices)
    table.rows = [source[index] for index in indices]
    table.source_rows = len(source)
    if total > len(indices):
        notes.append(f'{snapshot.id}: the browser reported only the first {len(indices):,} of {total:,} displayed rows, '
                     'so statistics cover those rows only.')
    if state.get('filter'):
        snapshot.state['filter'] = state['filter']
    if state.get('quick'):
        snapshot.state['quick_filter'] = state['quick']
    if state.get('sort'):
        snapshot.state['sorted_by'] = [f'{table.label(str(column))} {direction}' for column, direction in state['sort']
                                       if str(column) in table.columns]
    displayed = state.get('displayed')
    if isinstance(displayed, list) and displayed:
        table.columns = [str(column) for column in displayed if str(column) in table.columns] or table.columns
    if state.get('selected_count'):
        snapshot.state['selected_rows'] = state['selected_count']
        chosen = [source[index] for index in state.get('selected') or []
                  if isinstance(index, int) and 0 <= index < len(source)]
        if chosen and table.columns:
            first = table.columns[0]
            snapshot.state['selected'] = [row.get(first) if isinstance(row, dict) else None for row in chosen]
    if state.get('page') and state.get('page_size'):
        snapshot.state['page'] = state['page']
        snapshot.state['rows_per_page'] = state['page_size']


def apply_echart_state(snapshot: ElementSnapshot, state: dict, axis_type: str, notes: list[str],
                       categories: list[Any] | None = None, horizontal: bool = False,
                       groups: list[list[Series]] | None = None) -> None:
    """Apply the legend and the zoom. A group holds what is read from one series, such as points and their sizes."""
    if snapshot.series is None or _shows_server_data(snapshot, state):
        return
    if _failed(state):
        notes.append(_element_note(snapshot))
        return
    legend = state.get('legend')
    if isinstance(legend, dict):
        for series in snapshot.series:
            if legend.get(series.chart_name) is False:
                series.hidden = True
    names = ('y', 'x') if horizontal else ('x', 'y')
    zooms = {'x': state.get('zoom'), 'y': state.get('zoom_y')}
    zoom = zooms[names[0]] if _is_zoomed(zooms[names[0]]) else None
    seen = []
    if zoom is not None:
        seen.append(_range_text(names[0], zoom) if _has_numbers(zoom)
                    else f'{zoom["start"]:g}% to {zoom["end"]:g}% of the axis')
    if _is_zoomed(across := zooms[names[1]]):
        seen.append(_range_text(names[1], across))
    points = state.get('points')
    points = points if isinstance(points, list) else []
    positions = _category_positions(snapshot.series, categories) if axis_type == 'category' else {}
    for index, group in enumerate(groups or [[series] for series in snapshot.series]):
        windows = points[index] if index < len(points) and isinstance(points[index], dict) else {}
        window = windows.get(names[1])
        inside = _echart_values_in_zoom(group[0].y, window, str(window.get('type'))) if group and _is_zoomed(window) else None
        for series in group:
            kept = None if zoom is None else _echart_points_in_zoom(series, zoom, axis_type, positions)
            _keep_both(series, kept, inside)
    if seen:
        snapshot.state['zoom'] = ', '.join(seen)


def _is_zoomed(zoom: Any) -> bool:
    if not isinstance(zoom, dict):
        return False
    start, end = zoom.get('start'), zoom.get('end')
    return _is_number(start) and _is_number(end) and not (start <= 0 and end >= 100)


def _has_numbers(zoom: dict) -> bool:
    """Whether the ends of a zoom mean something to a reader. From a percentage, a model guesses the values wrong."""
    return zoom.get('type') in ('value', 'log') and _is_number(zoom.get('startValue')) and _is_number(zoom.get('endValue'))


def _range_text(name: str, zoom: dict) -> str:
    if _has_numbers(zoom):
        return f'{name} axis from {zoom["startValue"]:.10g} to {zoom["endValue"]:.10g}'
    return f'{zoom["start"]:g}% to {zoom["end"]:g}% of the {name} axis'


def _echart_points_in_zoom(series: Series, zoom: dict, axis_type: str, positions: dict[str, int]) -> Iterable[int]:
    """The points inside the zoom. They need not be next to each other, as a scatter chart's rows can be in any order."""
    start, end = zoom.get('startValue'), zoom.get('endValue')
    if axis_type == 'category' and isinstance(start, int) and isinstance(end, int):
        return _in_category_range(series.x, len(series.y), positions, start, end)
    if series.x is not None and (kept := _echart_values_in_zoom(series.x, zoom, axis_type)) is not None:
        return kept
    # Anything else: fall back on the percentage of the axis.
    last = len(series.y) - 1
    return range(math.floor(zoom['start'] / 100 * last), math.ceil(zoom['end'] / 100 * last) + 1)


def _echart_values_in_zoom(values: list[Any], zoom: dict, axis_type: str) -> list[int] | None:
    """Which values on one axis are inside its zoom, or None when that cannot be told."""
    if axis_type == 'category':
        labels = zoom.get('labels')
        return _with_label(values, labels) if isinstance(labels, list) else None
    start, end = zoom.get('startValue'), zoom.get('endValue')
    if not (_is_number(start) and _is_number(end)):
        return None
    if axis_type in ('value', 'log') and _all_numbers(values):
        return [index for index, value in enumerate(values) if value is not None and start <= value <= end]
    if axis_type != 'time':
        return None
    times = [_time(value) for value in values]
    if any(time is None and value is not None for time, value in zip(times, values, strict=True)):
        return None
    offsets = zoom.get('offsets')
    if not (isinstance(offsets, list) and len(offsets) == 2 and all(_is_number(item) for item in offsets)):
        offsets = [0, 0]
    # A time without a zone is compared with the clock of the user's browser, as ECharts reads it.
    clock = start - offsets[0] * 60_000, end - offsets[1] * 60_000
    return [index for index, time in enumerate(times) if time is not None
            and (start <= time[0] <= end if time[1] else clock[0] <= time[0] <= clock[1])]


_ECHART_TIME = re.compile(
    r'(\d{4})(?:[-/](\d{1,2})(?:[-/](\d{1,2})(?:[T ](\d{1,2})(?::(\d{1,2})(?::(\d{1,2})(?:[.,](\d+))?)?)?'
    r'(Z|[+-]\d\d:?\d\d)?)?)?)?')
"""The dates that ECharts reads, from a year to a full time with a zone."""


def _time(value: Any) -> tuple[float, bool] | None:
    """A point on a time axis in milliseconds since 1970, and whether that is exact or a clock time without a zone."""
    if _is_number(value):
        return value, True
    if isinstance(value, date):
        value = value.isoformat()
    match = _ECHART_TIME.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    year, month, day, hour, minute, second, fraction, zone = match.groups()
    try:
        moment = datetime(int(year), int(month or 1), int(day or 1), int(hour or 0), int(minute or 0), int(second or 0),
                          int((fraction or '0')[:3].ljust(3, '0')) * 1000, tzinfo=UTC)
    except ValueError:
        return None
    if zone and zone != 'Z':
        shift = timedelta(hours=int(zone[1:3]), minutes=int(zone[-2:]))
        moment += shift if zone[0] == '-' else -shift
    return moment.timestamp() * 1000, zone is not None


def _category_positions(series: list[Series], categories: list[Any] | None) -> dict[str, int]:
    """Where each category is on its axis. Without a list of them, a chart takes them in the order they appear."""
    if categories:
        names = [item.get('value') if isinstance(item, dict) else item for item in categories]
        labels = [_label(name) for name in names]
        # A name that is there twice does not tell where a point is, but the point's own position does.
        return {label: index for index, label in enumerate(labels)} if len(set(labels)) == len(labels) else {}
    found = dict.fromkeys(_label(x) for item in series for x in item.x or [] if x is not None)
    return {label: index for index, label in enumerate(found)}


def _in_category_range(x: list[Any] | None, count: int, positions: dict[str, int], start: float, end: float) -> list[int]:
    if x is None or not positions:
        return [index for index in range(count) if start <= index <= end]
    # A row can also give its category by position.
    places = [positions.get(_label(value), value) for value in x]
    return [index for index, place in enumerate(places) if _is_number(place) and start <= place <= end]


def _with_label(values: list[Any], labels: list[Any]) -> list[int]:
    wanted = {_label(label) for label in labels}
    return [index for index, value in enumerate(values) if _label(value) in wanted]


def _label(value: Any) -> str:
    """The name of a category, where 1 and 1.0 are the same, as in the browser."""
    return str(int(value) if isinstance(value, float) and value.is_integer() else value)


def _keep_both(series: Series, along: Iterable[int] | None, across: list[int] | None) -> None:
    """Keep the points that are inside the zoom on each axis that has one."""
    if along is None and across is None:
        return
    if along is None:
        _keep(series, across)
    elif across is None:
        _keep(series, along)
    else:
        wanted = set(across)
        _keep(series, [index for index in along if index in wanted])


def _keep(series: Series, indices: Iterable[int]) -> None:
    count = len(series.y)
    if not count:
        return
    kept = [index for index in indices if 0 <= index < count]
    series.total_points = count
    series.y = [series.y[index] for index in kept]
    if series.x is not None:
        series.x = [series.x[index] for index in kept if index < len(series.x)]


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _all_numbers(values: list[Any]) -> bool:
    """Whether a list holds only numbers, apart from points without a value."""
    return all(value is None or _is_number(value) for value in values)


def apply_plotly_state(snapshot: ElementSnapshot, state: dict, notes: list[str], traces: list[list[Series]]) -> None:
    if snapshot.series is None or _shows_server_data(snapshot, state):
        return
    if _failed(state):
        notes.append(_element_note(snapshot))
        return
    visible = state.get('visible')
    if isinstance(visible, list):
        # The browser reports one flag per trace, and a candlestick trace is read as several series.
        for trace, flag in zip(traces, visible, strict=False):
            if flag in (False, 'legendonly'):
                for series in trace:
                    series.hidden = True
    seen = []
    window = state if _is_range(state.get('range')) else None
    if window is not None:
        seen.append('x axis from {} to {}'.format(*window['range']))
    points = state.get('points')
    points = points if isinstance(points, list) else []
    # Read before any point is left out, as this order is what gives a category its place.
    positions = _category_positions(snapshot.series, None) if window is not None else {}
    for index, trace in enumerate(traces or [[series] for series in snapshot.series]):
        across = points[index] if index < len(points) else None
        inside = None
        if trace and isinstance(across, dict) and _is_range(across.get('range')):
            inside = _plotly_values_in_range(trace[0].y, len(trace[0].y), across, {})
            text = 'y axis from {} to {}'.format(*across['range'])
            # An app can set this range too, so it is only worth a word when it leaves points out.
            if inside is not None and len(inside) < len(trace[0].y) and text not in seen:
                seen.append(text)
        for series in trace:
            kept = None if window is None else _plotly_values_in_range(series.x, len(series.y), window, positions)
            _keep_both(series, kept, inside)
    if seen:
        snapshot.state['zoom'] = ', '.join(seen)


def _is_range(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 2


def _plotly_values_in_range(values: list[Any] | None, count: int, window: dict, positions: dict[str, int]) -> list[int] | None:
    """Which values on one axis are inside its range, or None when that cannot be told."""
    low, high = window['range']
    numeric = _is_number(low) and _is_number(high)
    if values is None:
        return [index for index in range(count) if low <= index <= high] if numeric else None
    if isinstance(window.get('categories'), list):
        return _with_label(values, window['categories'])
    if numeric and _all_numbers(values):
        return [index for index, value in enumerate(values) if value is not None and low <= value <= high]
    if numeric:
        # Plotly gives category axes a numeric range by position.
        return _in_category_range(values, count, positions, low, high) if positions else None
    first, last = _date_text(low), _date_text(high)
    return [index for index, value in enumerate(values) if value is not None and first <= _date_text(value) <= last]


def _date_text(value: Any) -> str:
    """A date as Plotly writes it, with a space before the time, so that dates compare as text."""
    return str(value).replace('T', ' ')
