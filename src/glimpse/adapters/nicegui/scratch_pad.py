"""The scratch pad: an area of the page where the assistant puts charts, tables and text (#62).

The model chooses the source, the columns, the calculation and the kind of chart. compute.py works out the values from
the page snapshot, and this file builds the options, so no option name ever comes from the model or the page. That
matters: NiceGUI runs an option whose name starts with ":" as JavaScript. Text goes through the sanitizer of the
answers, and its blocks become plain NiceGUI elements that set text, never HTML.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from nicegui import ui
from nicegui.client import Client
from nicegui.element import Element

from ...actions import Action, ActionError, Undoable
from ...compute import OPERATIONS, ORDERS, PERIODS, Computed, compute, table_of
from ...labels import Labels
from ...page import ElementSnapshot, PageContext
from ...sanitize import render_safe
from ...summarize import as_number
from ...tools import FILTERS_SCHEMA, ToolInputError
from . import _compat
from .capture import META_ATTRIBUTE, get_meta, reveal
from .view_actions import choice, view_action

CHARTS = ('bar', 'line', 'area', 'pie', 'scatter')
MAX_ITEMS = 12
MAX_POINTS = 2000
MAX_BARS = 200
MAX_SLICES = 12
MAX_ROWS = 1000
MAX_TEXT = 20_000
MAX_TITLE = 120
ROWS_TOLD = 30
"""Rows of results the model gets back, so that what it says matches what the user sees."""
PAD_MARK = 'scratch_pad'


class PadBody(ui.column):
    """Holds the items. Capture names it, so the model knows who made what is inside."""


class PadChrome(ui.row):
    """Titles, captions and buttons of the pad. Capture skips them."""


class PadText(ui.column):
    """A text item. Capture reads its source, and not the many small elements that show it."""

    source = ''


@dataclass
class Item:
    id: str
    title: str
    caption: str
    draw: Callable[[], Element]
    """Builds the content inside the card, and returns the element that answers can cite."""
    card: Element | None = field(default=None, repr=False)


def scratch_pad(element: Any) -> Any:
    """Mark an element, such as an empty card, as the area where the assistant puts charts, tables and text.

    Use it when attach() is called once for the whole app. For one page, attach(scratch_pad=element) does the same.

    :return: the element
    """
    setattr(element, META_ATTRIBUTE, {**get_meta(element), PAD_MARK: True})
    return element


def find_pad(client: Client) -> Element | None:
    marked = [element for element in client.elements.values() if get_meta(element).get(PAD_MARK) and not element.is_deleted]
    return marked[-1] if marked else None


class ScratchPad:
    """The items on one page's pad."""

    def __init__(self, client: Client, area: Element, labels: Labels, allowed_link_hosts: Any = ()) -> None:
        self.client = client
        self.area = area
        self.labels = labels
        self.allowed_link_hosts = allowed_link_hosts
        self.items: list[Item] = []
        self._made = 0
        with area:
            self.empty = PadChrome()
            with self.empty:
                ui.label(labels.get('pad_empty')).classes('text-grey-7')
            self.head = PadChrome().classes('w-full items-center justify-between')
            with self.head:
                ui.label(labels.get('pad_title')).classes('text-subtitle1')
                ui.button(labels.get('pad_clear'), on_click=self.clear).props('flat dense no-caps size=sm')
            self.body = PadBody().classes('w-full gap-4')
        self._update_chrome()

    def item(self, item_id: str) -> Item:
        found = next((item for item in self.items if item.id == item_id), None)
        if found is None:
            listed = ', '.join(item.id for item in self.items) or 'nothing'
            raise ActionError(f'{item_id} is not on the scratch pad. It holds: {listed}.')
        return found

    def put(self, title: str, caption: str, draw: Callable[[], Element], replaces: str | None) -> tuple[Item, Callable[[], None]]:
        """Add an item, or put it in the place of another one. Returns it, and how to undo that."""
        old = self.item(replaces) if replaces else None
        if old is None and len(self.items) >= MAX_ITEMS:
            raise ActionError(f'The scratch pad is full, with {MAX_ITEMS} items. Replace one, or remove one first.')
        if old is None:
            self._made += 1
        item = Item(old.id if old else f'pad-{self._made}', title, caption, draw)
        index = self.items.index(old) if old else len(self.items)
        self._insert(item, index)
        if old is not None:
            self._take(old)

        def undo() -> None:
            # The user may have removed it since, or cleared the pad. Then there is nothing to take away.
            position = self.items.index(item) if item in self.items else None
            if position is not None:
                self._take(item)
            if old is not None:
                self.restore(old, len(self.items) if position is None else position)

        return item, undo

    def _insert(self, item: Item, index: int) -> None:
        with self.body:
            item.card = ui.card().classes('w-full')
        item.card.move(target_index=index)
        try:
            with item.card:
                with PadChrome().classes('w-full items-start justify-between no-wrap'):
                    with ui.column().classes('gap-0'):
                        ui.label(item.title).classes('text-subtitle1 text-weight-medium')
                        ui.label(item.caption).classes('text-caption text-grey-7')
                    remove = ui.button(icon='close', on_click=lambda: self.remove(item)).props('flat round dense size=sm')
                    remove.props['aria-label'] = self.labels.get('pad_remove', title=item.title)
                content = item.draw()
        except Exception:
            item.card.delete()
            raise
        described = {**get_meta(content), 'id': item.id, 'label': item.title, 'description': item.caption}
        setattr(content, META_ATTRIBUTE, described)
        self.items.insert(index, item)
        self._update_chrome()

    def _take(self, item: Item) -> None:
        self.items.remove(item)
        if item.card is not None and not item.card.is_deleted:
            item.card.delete()
        self._update_chrome()

    def remove(self, item: Item) -> None:
        if item in self.items:
            self._take(item)

    def restore(self, item: Item, index: int) -> None:
        if not any(other.id == item.id for other in self.items):
            self._insert(item, min(index, len(self.items)))

    def clear(self) -> None:
        for item in list(self.items):
            self._take(item)

    def _update_chrome(self) -> None:
        self.empty.set_visibility(not self.items)
        self.head.set_visibility(bool(self.items))

    def show(self, item: Item) -> None:
        """Open the tab the pad is on, if the user is elsewhere, and scroll to the item."""
        reveal(self.client, _steps_to(self.area))
        self.client.run_javascript(
            f'setTimeout(() => document.getElementById({json.dumps(item.card.html_id)})'
            '?.scrollIntoView({behavior: "smooth", block: "nearest"}), 150)')

    async def now(self) -> str:
        """The date and time as the user's browser writes them."""
        try:
            shown = await self.client.run_javascript(
                f'return new Date({int(time.time() * 1000)}).toLocaleString([], {{dateStyle: "medium", timeStyle: "short"}})',
                timeout=1.0)
            if isinstance(shown, str) and shown:
                return shown[:60]
        except Exception:
            pass  # The page may have just closed. The time is still worth showing.
        return time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())


def _steps_to(element: Element) -> tuple[tuple[int, Any], ...]:
    """What to open so that this element shows, outermost first."""
    steps: list[tuple[int, Any]] = []
    for ancestor in element.ancestors(include_self=True):
        names = _compat.class_names(ancestor)
        if 'Expansion' in names:
            steps.append((ancestor.id, True))
        elif {'TabPanel', 'Step', 'CarouselSlide'} & set(names) and ancestor.parent_slot is not None:
            steps.append((ancestor.parent_slot.parent.id, ancestor.props.get('name')))
    return tuple(reversed(steps))


def pad_actions(pad: ScratchPad, page: PageContext) -> list[Action]:
    """The tools for the pad. They only change the pad, so they run without asking, and each one offers Undo."""
    sources = {element.id: element for element in page.elements if element.table is not None
               or any(series.readable for series in element.series or ())}
    labels = pad.labels
    replaces = {'type': 'string', 'title': 'replaces',
                'description': 'To change an item, its id, such as pad-1. The new one takes its place.'}
    title = {'type': 'string', 'title': 'title', 'description': 'A short title for the user.'}

    def source_of(element_id: str) -> ElementSnapshot:
        # An earlier action in this answer may have changed the page, or removed this element.
        element = page.element(element_id)
        if element is None or (element.table is None and not element.series):
            raise ActionError(f'{element_id} is not a table or a chart on this page.')
        return element

    async def computed(element: ElementSnapshot, **options: Any) -> Computed:
        def work() -> Computed:
            return compute(table_of(element), **options, header=lambda column, operation: labels.get(
                f'pad_{operation}', column=column) if column else labels.get('pad_rows'))
        try:
            return await asyncio.to_thread(work)
        except ToolInputError as error:
            raise ActionError(str(error)) from None

    async def add(what: str, name: str, caption: str, draw: Callable[[], Element], replaces: str | None,
                  told: str = '') -> Undoable:
        item, undo = pad.put(_title(name), caption, draw, replaces)
        pad.show(item)
        done = f'Replaced {item.id} with a {what}' if replaces else f'Added a {what} to the scratch pad as {item.id}'
        return Undoable(f'{done}, titled "{item.title}". Cite it as [ref:{item.id}].{told}', undo)

    async def pad_chart(element_id: str, chart: str, title: str, x: str, y: list[str] | None = None,
                        operation: str = 'none', split_by: str | None = None, period: str | None = None,
                        filters: list[Any] | None = None, order: str = 'as_is', order_by: str | None = None,
                        limit: int | None = None, replaces: str | None = None) -> Undoable:
        element = source_of(element_id)
        result = await computed(element, group_by=[x], values=y or [], operation=operation, split_by=split_by,
                                period=period, filters=filters, order=order, order_by=order_by, limit=limit)
        options = _chart_options(chart, result, labels)
        caption = _caption(labels, element, filters, result, await pad.now())
        return await add(f'{chart} chart', title, caption, lambda: ui.echart(options).classes('w-full h-80'), replaces,
                         _told(result))

    async def pad_table(element_id: str, title: str, columns: list[str] | None = None, group_by: list[str] | None = None,
                        operation: str = 'none', period: str | None = None, filters: list[Any] | None = None,
                        order: str = 'as_is', order_by: str | None = None, limit: int | None = None,
                        replaces: str | None = None) -> Undoable:
        element = source_of(element_id)
        groups = group_by or []
        if operation == 'none' and groups:
            raise ActionError('group_by needs an operation, such as sum or count.')
        result = await computed(element, group_by=groups, values=columns or [], operation=operation, period=period,
                                filters=filters, order=order, order_by=order_by, limit=min(limit or MAX_ROWS, MAX_ROWS))
        caption = _caption(labels, element, filters, result, await pad.now())
        return await add('table', title, caption, lambda: _table(result), replaces, _told(result))

    async def pad_text(title: str, text: str, replaces: str | None = None) -> Undoable:
        if not text.strip():
            raise ActionError('The text is empty.')
        if len(text) > MAX_TEXT:
            raise ActionError(f'The text is too long. Keep it under {MAX_TEXT} characters.')
        caption = labels.get('pad_written', time=await pad.now())
        hosts = pad.allowed_link_hosts
        return await add('text', title, caption, lambda: _text(text, hosts, labels), replaces)

    async def pad_remove(item_id: str) -> Undoable:
        item = pad.item(item_id)
        index = pad.items.index(item)
        pad.remove(item)
        return Undoable(f'Removed {item_id} from the scratch pad.', lambda: pad.restore(item, index))

    actions = []
    if sources:
        common = {
            'element_id': {**choice(sources, 'source'), 'description': 'The table or chart on the page to take data from. '
                           'For a chart, the columns are "x" and the names of its series.'},
            'title': title,
        }
        more = {
            'period': {'type': 'string', 'enum': list(PERIODS), 'title': 'period',
                       'description': 'Put dates together by this period. Only for a column of dates such as 2026-12-27.'},
            'filters': {**FILTERS_SCHEMA, 'title': 'filters'},
            'order': {'type': 'string', 'enum': list(ORDERS), 'title': 'order',
                      'description': 'as_is keeps the order of the page, such as months.'},
            'order_by': {'type': 'string', 'title': 'order by', 'description': 'Column to sort by. Default: the first values.'},
            'limit': {'type': 'integer', 'title': 'limit', 'description': 'Keep only the first ones after sorting, for a top 5.'},
            'replaces': replaces,
        }
        operation = {'type': 'string', 'enum': list(OPERATIONS), 'title': 'calculation'}
        names = {'type': 'array', 'items': {'type': 'string'}}
        actions.append(view_action(
            'pad_chart', 'Put a chart on the scratch pad, a wide area of the page made for your charts, tables and text. '
            'Say which data to use, and the values are computed exactly from the page. Use it when the user asks for a '
            'chart, or to change one there.', 'Add a chart', {
                **common,
                'chart': {'type': 'string', 'enum': list(CHARTS), 'title': 'chart'},
                'x': {'type': 'string', 'title': 'x', 'description': 'Column for the horizontal axis, or the slices of a pie.'},
                'y': {**names, 'title': 'y', 'description': 'Columns of numbers, one series each. Leave out to count rows.'},
                'operation': {**operation, 'description': 'How to combine the rows with the same x. none draws every row.'},
                'split_by': {'type': 'string', 'title': 'split by', 'description': 'One series for each value of this column. '
                             'Needs an operation and one y.'},
                **more,
            }, pad_chart, optional=('y', 'operation', 'split_by', *more)))
        actions.append(view_action(
            'pad_table', 'Put a table on the scratch pad: rows of a table or chart on the page, or totals by group. The '
            'values are computed exactly from the page. Use it for a table that is too wide or long for the chat.',
            'Add a table', {
                **common,
                'columns': {**names, 'title': 'columns',
                            'description': 'Columns to show, or to calculate when there is an operation.'},
                'group_by': {**names, 'title': 'group by', 'description': 'One row for each combination of these columns.'},
                'operation': {**operation, 'description': 'The calculation for each group. none shows the rows as they are.'},
                **more,
            }, pad_table, optional=('columns', 'group_by', 'operation', *more)))
    actions.append(view_action(
        'pad_text', 'Put a text on the scratch pad, such as a summary or a short report. Use it when the user asks for a '
        'text to keep or one too long for the chat. Take every number from the page state or a tool, as in an answer.',
        'Add a text', {
            'title': title,
            'text': {'type': 'string', 'title': 'text', 'description': 'Markdown, without images, HTML or [ref:...] marks.'},
            'replaces': replaces,
        }, pad_text, optional=('replaces',)))
    if pad.items:
        actions.append(view_action('pad_remove', 'Remove one item from the scratch pad, when the user asks.', 'Remove an item', {
            'item_id': {'type': 'string', 'title': 'item', 'description': 'Its id, such as pad-1.'}}, pad_remove))
    return actions


def _title(text: str) -> str:
    text = ' '.join(text.split())
    return text if len(text) <= MAX_TITLE else f'{text[:MAX_TITLE - 1].rstrip()}…'


def _told(result: Computed) -> str:
    rows = result.rows[:ROWS_TOLD]
    more = f' First {len(rows)} of {len(result.rows)} rows.' if len(rows) < len(result.rows) else ''
    return f' It shows:{more}\n{json.dumps({"columns": result.columns, "rows": rows}, default=str, ensure_ascii=False)}'


def _caption(labels: Labels, element: ElementSnapshot, filters: Any, result: Computed, when: str) -> str:
    """Where it comes from, with what was filtered, on the page and for this item only."""
    signs = {'equals': '=', 'contains': '~', 'gt': '>', 'gte': '≥', 'lt': '<', 'lte': '≤'}
    parts = [element.label or element.kind]
    for name in ('filter', 'quick_filter'):
        if element.state.get(name):
            value = element.state[name]
            parts.append(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)[:200])
    parts += [f'{condition["column"]} {signs[condition["op"]]} {condition["value"]}' for condition in filters or ()]
    text = labels.get('pad_made', source=', '.join(parts), time=when)
    if len(result.rows) < result.total:
        text += f' · {labels.get("pad_limited", count=len(result.rows), total=result.total)}'
    return text


def _name(value: Any, labels: Labels) -> str:
    return labels.get('pad_no_value') if value is None or value == '' else str(value)


def _chart_options(chart: str, result: Computed, labels: Labels) -> dict[str, Any]:
    """ECharts options from computed values. Every key is written here. Text from the page only becomes a value."""
    series = result.columns[1:]
    if not series:
        raise ActionError('A chart needs at least one column in y, or operation "count".')
    if not any(as_number(value) is not None for row in result.rows for value in row[1:]):
        raise ActionError(f'{", ".join(series)} holds no numbers to draw.')
    most = {'pie': MAX_SLICES, 'bar': MAX_BARS}.get(chart, MAX_POINTS)
    if len(result.rows) > most:
        raise ActionError(f'{len(result.rows)} values are too many for a {chart} chart, which takes {most}. Use an operation, '
                          'a longer period, a filter, or order with limit.')
    # richText draws the tooltip on the canvas. The other mode builds HTML.
    options: dict[str, Any] = {'aria': {'enabled': True},
                               'tooltip': {'trigger': 'axis', 'renderMode': 'richText', 'confine': True}}
    if chart == 'pie':
        if len(series) != 1:
            raise ActionError('A pie shows one column of numbers.')
        slices = [{'name': _name(row[0], labels), 'value': as_number(row[1])} for row in result.rows]
        if any((item['value'] or 0) < 0 for item in slices):
            raise ActionError('A pie cannot show negative numbers. Use a bar chart.')
        options['tooltip']['trigger'] = 'item'
        return {**options, 'legend': {'type': 'scroll', 'top': 0},
                'series': [{'type': 'pie', 'name': series[0], 'radius': '65%', 'center': ['50%', '56%'], 'data': slices}]}
    if len(series) > 1:
        options['legend'] = {'type': 'scroll', 'top': 0}
    options['grid'] = {'left': 16, 'right': 24, 'bottom': 8, 'top': 64 if len(series) > 1 else 40, 'containLabel': True}
    options['yAxis'] = {'type': 'value', 'scale': chart in ('line', 'scatter')}
    if result.measure or len(series) == 1:
        options['yAxis'] |= {'name': result.measure or series[0], 'nameTextStyle': {'align': 'left'}}
    if chart == 'scatter':
        if any(as_number(row[0]) is None for row in result.rows):
            raise ActionError(f'A scatter chart needs numbers in x, and {result.columns[0]} has other values. '
                              'Use a line or bar chart.')
        options['tooltip']['trigger'] = 'item'
        options['xAxis'] = {'type': 'value', 'scale': True, 'name': result.columns[0], 'nameLocation': 'middle', 'nameGap': 28}
        options['grid']['bottom'] = 28
        options['series'] = [{'type': 'scatter', 'name': name,
                              'data': [[as_number(row[0]), as_number(row[index])] for row in result.rows]}
                             for index, name in enumerate(series, start=1)]
        return options
    options['xAxis'] = {'type': 'category', 'data': [_name(row[0], labels) for row in result.rows]}
    options['series'] = [
        {'type': 'bar' if chart == 'bar' else 'line', 'name': name, 'data': [as_number(row[index]) for row in result.rows],
         **({'areaStyle': {'opacity': 0.25}} if chart == 'area' else {})}
        for index, name in enumerate(series, start=1)]
    return options


def _table(result: Computed) -> Element:
    # Our own field names: one from the page could be anything.
    fields = [f'c{index}' for index in range(len(result.columns))]
    numeric = [any(as_number(row[index]) is not None for row in result.rows) for index in range(len(fields))]
    return ui.table(
        columns=[{'name': name, 'field': name, 'label': label, 'sortable': True, 'align': 'right' if number else 'left'}
                 for name, label, number in zip(fields, result.columns, numeric, strict=True)],
        rows=[{'id': number, **{name: value if isinstance(value, (int, float, str, bool)) or value is None else str(value)
                                for name, value in zip(fields, row, strict=True)}}
              for number, row in enumerate(result.rows)],
        row_key='id',
        pagination=10 if len(result.rows) > 10 else None,
    ).classes('w-full').props('flat')


def _text(text: str, allowed_link_hosts: Any, labels: Labels) -> Element:
    document = render_safe(text, allowed_link_hosts=allowed_link_hosts)
    with PadText().classes('w-full gap-2') as column:
        for block in labels.blocks(document.blocks):
            _block(block)
    column.source = text
    return column


def _block(block: dict[str, Any]) -> None:
    kind = block['t']
    if kind == 'code':
        ui.label(block['v']).classes('w-full').style('white-space: pre-wrap; font-family: monospace')
    elif kind == 'hr':
        ui.separator()
    elif kind in ('ul', 'ol'):
        with ui.element(kind).style(f'padding-left: 1.5em; list-style: {"disc" if kind == "ul" else "decimal"}'):
            for item in block['items']:
                with ui.element('li'):
                    _inline(item)
    elif kind == 'table':
        with ui.element('table').style('border-collapse: collapse'):
            for tag, cells in [('th', block['head']), *(('td', row) for row in block['rows'])]:
                with ui.element('tr'):
                    for cell in cells:
                        with ui.element(tag).style('padding: 4px 12px 4px 0; text-align: left; border-bottom: 1px solid #8884'):
                            _inline(cell)
    else:
        with ui.element('blockquote' if kind == 'quote' else 'div') as line:
            _inline(block['c'])
        if kind == 'h':
            line.classes('text-weight-bold' + (' text-subtitle1' if block['level'] <= 2 else ''))
        elif kind == 'quote':
            line.style('border-left: 3px solid #8886; padding-left: 12px')


def _inline(nodes: list[dict[str, Any]], style: str = '') -> None:
    for node in nodes:
        kind = node['t']
        if kind in ('b', 'i'):
            _inline(node['c'], f'{style}; {"font-weight: 600" if kind == "b" else "font-style: italic"}')
        elif kind == 'a':
            ui.link(''.join(_plain(node['c'])), node['href'], new_tab=True).props('rel="noopener noreferrer"')
        elif kind in ('text', 'code', 'note'):
            extra = {'code': '; font-family: monospace', 'note': '; opacity: .7'}.get(kind, '')
            ui.label(node['v']).style(f'display: inline; white-space: pre-wrap{style}{extra}')


def _plain(nodes: list[dict[str, Any]]) -> list[str]:
    return [part for node in nodes for part in (_plain(node['c']) if 'c' in node else [str(node.get('v', ''))])]
