"""Read each kind of NiceGUI element into a framework-neutral snapshot, with no annotations (CAP-1, CAP-3)."""

from __future__ import annotations

import base64
import html.parser
import re
import struct
from collections.abc import Callable, Collection
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from nicegui.element import Element

from ...page import WITHHELD_VALUE, ElementSnapshot, Series, TableData
from . import _compat

DEFAULT_SENSITIVE = re.compile(
    r'pass\s*(word|wd|phrase|code)|\bpwd\b|\bsecret\b|\b(access|auth|api|refresh|bearer|session)[-_ ]?(token|key)\b'
    r'|^token$|private[-_ ]?key|\bssn\b|social security|credit[-_ ]?card|card[-_ ]?number|\bcvv\b|\bcvc\b',
    re.IGNORECASE,
)
HIDDEN_CLASSES = frozenset({'hidden', 'invisible', 'sr-only', 'opacity-0'})
MAX_STATE_ITEMS = 20


def is_css_hidden(classes: Collection[str], styles: dict[str, str]) -> bool:
    """Detect the usual ways to hide text, which is also how hidden prompt injection works."""
    if HIDDEN_CLASSES.intersection(classes):
        return True
    return _style_hides(styles)


def _style_hides(styles: dict[str, str]) -> bool:
    def number(name: str) -> float | None:
        match = re.match(r'\s*(-?[\d.]+)', styles.get(name, ''))
        return float(match.group(1)) if match else None

    if styles.get('display', '').strip().lower() == 'none':
        return True
    if styles.get('visibility', '').strip().lower() in ('hidden', 'collapse'):
        return True
    return number('opacity') == 0 or number('font-size') == 0


def field_is_excluded(name: str, exclude: Collection[Any]) -> bool:
    if not name:
        return False
    if DEFAULT_SENSITIVE.search(name):
        return True
    for rule in exclude:
        if isinstance(rule, str):
            if rule.casefold() == name.casefold():
                return True
        elif rule.search(name):
            return True
    return False


class _VisibleText(html.parser.HTMLParser):
    """Text of an HTML fragment that a user would see. Skips scripts, comments and hidden nodes."""

    VOID = frozenset({'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.VOID:
            return
        if self.hidden_depth or tag in ('script', 'style', 'template', 'head', 'noscript') or self._hides(attrs):
            self.hidden_depth += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        pass

    def handle_endtag(self, tag: str) -> None:
        if tag not in self.VOID and self.hidden_depth:
            self.hidden_depth -= 1
        if tag in ('p', 'div', 'li', 'tr', 'br', 'h1', 'h2', 'h3', 'h4'):
            self.parts.append(' ')

    def handle_data(self, data: str) -> None:
        if not self.hidden_depth:
            self.parts.append(data)

    @staticmethod
    def _hides(attrs: list[tuple[str, str | None]]) -> bool:
        attributes = dict(attrs)
        if 'hidden' in attributes or attributes.get('aria-hidden') == 'true':
            return True
        if is_css_hidden((attributes.get('class') or '').split(), {}):
            return True
        styles = {}
        for declaration in (attributes.get('style') or '').split(';'):
            if ':' in declaration:
                key, value = declaration.split(':', 1)
                styles[key.strip().lower()] = value.strip()
        return _style_hides(styles)


def visible_text_of_html(markup: str) -> str:
    parser = _VisibleText()
    parser.feed(markup)
    parser.close()
    return re.sub(r'\s+', ' ', ''.join(parser.parts)).strip()


def strip_markdown_comments(markup: str) -> str:
    return re.sub(r'<!--.*?-->', '', markup, flags=re.DOTALL).strip()


@dataclass(frozen=True)
class Extractor:
    function: Callable[[Element, Any], ElementSnapshot | None]
    descend: bool = False
    """Whether to read the children too. Data widgets keep theirs to themselves."""


def label_of(element: Element) -> str:
    """The name a user would give this element: its own label, or a short text right before it."""
    props = element.props
    for name in ('label', 'aria-label', 'title', 'placeholder'):
        value = props.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ''


def nearby_label(element: Element) -> str:
    previous = _compat.previous_sibling(element)
    if previous is not None and 'TextElement' in _compat.class_names(previous):
        text = str(getattr(previous, 'text', '') or '').strip()
        if 0 < len(text) <= 80:
            return text
    return ''


def _snapshot(element: Element, walker: Any, kind: str, **fields: Any) -> ElementSnapshot:
    # IDs have no spaces, so that a citation such as [ref:3d-scene-7] can name them.
    return ElementSnapshot(id=f'{kind.replace(" ", "-")}-{element.id}', kind=kind, dom_id=element.html_id,
                           handle=element.id, **fields)


# Text and simple content.


def text_element(element: Element, walker: Any) -> ElementSnapshot | None:
    text = str(getattr(element, 'text', '') or '').strip()
    return _snapshot(element, walker, 'text', text=text) if text else None


def button(element: Element, walker: Any) -> ElementSnapshot | None:
    text = str(getattr(element, 'text', '') or '').strip()
    return _snapshot(element, walker, 'button', label=text) if text else None


def link(element: Element, walker: Any) -> ElementSnapshot | None:
    # The target is left out: URLs can carry tokens, and models should not be handed them to repeat.
    text = str(getattr(element, 'text', '') or '').strip()
    return _snapshot(element, walker, 'link', label=text) if text else None


def pad_text(element: Element, walker: Any) -> ElementSnapshot | None:
    return _snapshot(element, walker, 'text', text=element.source)


def markdown(element: Element, walker: Any) -> ElementSnapshot | None:
    text = strip_markdown_comments(str(getattr(element, 'content', '') or ''))
    return _snapshot(element, walker, 'text', text=visible_text_of_html(text) if '<' in text else text) if text else None


def html_element(element: Element, walker: Any) -> ElementSnapshot | None:
    text = visible_text_of_html(str(getattr(element, 'content', '') or ''))
    return _snapshot(element, walker, 'text', text=text) if text else None


def code(element: Element, walker: Any) -> ElementSnapshot | None:
    content = str(getattr(element, 'content', '') or '')
    return _snapshot(element, walker, 'code', text=content, label=str(getattr(element, 'language', '') or ''))


def mermaid(element: Element, walker: Any) -> ElementSnapshot | None:
    return _snapshot(element, walker, 'diagram', text=str(getattr(element, 'content', '') or ''))


def chat_message(element: Element, walker: Any) -> ElementSnapshot | None:
    props = element.props
    text = props.get('text')
    text = ' '.join(str(part) for part in text) if isinstance(text, list) else str(text or '')
    return _snapshot(element, walker, 'message', label=str(props.get('name') or ''), text=visible_text_of_html(text))


def tree(element: Element, walker: Any) -> ElementSnapshot | None:
    props = element.props
    state = {}
    if props.get('selected') is not None:
        state['selected'] = props['selected']
    if props.get('ticked'):
        state['ticked'] = props['ticked']
    if props.get('expanded'):
        state['expanded'] = props['expanded']
    labels = _tree_labels(props.get('nodes') or [], props.get('label-key', 'label'))
    return _snapshot(element, walker, 'tree', text=', '.join(labels[:200]), state=state)


def _tree_labels(nodes: list[dict], key: str) -> list[str]:
    labels: list[str] = []
    for node in nodes:
        labels.append(str(node.get(key, '')))
        labels.extend(_tree_labels(node.get('children') or [], key))
    return labels


def image(element: Element, walker: Any) -> ElementSnapshot | None:
    # The source is left out: it can be a data URL, or a URL with credentials.
    props = element.props
    return _snapshot(element, walker, 'image', label=str(props.get('alt') or nearby_label(element)), readable=False)


def unreadable(kind: str) -> Callable[[Element, Any], ElementSnapshot | None]:
    def extract(element: Element, walker: Any) -> ElementSnapshot | None:
        return _snapshot(element, walker, kind, label=nearby_label(element), readable=False)

    return extract


def leaflet_map(element: Element, walker: Any) -> ElementSnapshot | None:
    """A map's layers are left to screenshots, but where it is centred and how far it is zoomed is view state."""
    state: dict[str, Any] = {}
    center = getattr(element, 'center', None)
    if isinstance(center, dict):
        center = (center.get('lat'), center.get('lng'))
    try:
        latitude, longitude = (float(value) for value in center)
        state['center'] = {'lat': round(latitude, 4), 'lng': round(longitude, 4)}
    except (TypeError, ValueError):
        pass
    zoom = getattr(element, 'zoom', None)
    if isinstance(zoom, (int, float)) and not isinstance(zoom, bool):
        state['zoom'] = zoom
    return _snapshot(element, walker, 'map', label=nearby_label(element), readable=False, state=state)


# Inputs: applied state, with sensitive values withheld (CAP-2, SEC-5).


def _is_sensitive_input(element: Element, label: str, walker: Any) -> bool:
    props = element.props
    if props.get('type') == 'password':
        return True
    # A revealed password keeps its toggle icon in the append slot, though its type is now "text".
    if 'append' in element.slots:
        for child in element.slots['append'].children:
            if child.props.get('name') in ('visibility', 'visibility_off'):
                return True
    if str(props.get('autocomplete') or '').lower() in ('current-password', 'new-password', 'cc-number', 'cc-csc'):
        return True
    return field_is_excluded(label, walker.exclude_fields) or field_is_excluded(str(props.get('name') or ''),
                                                                                walker.exclude_fields)


TEXT_INPUTS = frozenset({'Input', 'DateInput', 'TimeInput', 'ColorInput'})
"""Cleared, these hold '' on NiceGUI 4 and None on 3.19. The assistant sees '' on both. ui.textarea is an Input."""


def value_input(element: Element, walker: Any) -> ElementSnapshot | None:
    label = label_of(element) or str(getattr(element, 'text', '') or '').strip() or nearby_label(element)
    snapshot = _snapshot(element, walker, 'input', label=label, has_value=True)
    if _is_sensitive_input(element, label, walker):
        snapshot.value = WITHHELD_VALUE
        return snapshot
    value = getattr(element, 'value', None)
    if value is None and TEXT_INPUTS.intersection(_compat.class_names(element)):
        value = ''
    snapshot.value = value
    return snapshot


def choice_input(element: Element, walker: Any) -> ElementSnapshot | None:
    snapshot = value_input(element, walker)
    if snapshot is None or snapshot.value == WITHHELD_VALUE:
        return snapshot
    options = getattr(element, 'options', None)
    if isinstance(options, dict):
        value = snapshot.value
        snapshot.value = [options.get(item, item) for item in value] if isinstance(value, list) else options.get(value, value)
        snapshot.options = [str(option) for option in options.values()]
        snapshot.choices = list(options)
    elif isinstance(options, list):
        snapshot.options = [str(option) for option in options]
        snapshot.choices = list(options)
    return snapshot


def tabs(element: Element, walker: Any) -> ElementSnapshot | None:
    names = []
    for child in _compat.children_of(element):
        props = child.props
        names.append(str(props.get('label') or props.get('name') or ''))
    value = getattr(element, 'value', None)
    current = value.props.get('name') if isinstance(value, Element) else value
    return _snapshot(element, walker, 'tabs', label='Tabs', has_value=True, value=current, options=names)


# Tables (CAP-2, CAP-3).


def _drop_fields(
    columns: list[str], labels: dict[str, str], exclude: Collection[Any], state: dict[str, Any],
) -> list[str]:
    kept = [c for c in columns if not (field_is_excluded(c, exclude) or field_is_excluded(labels.get(c, ''), exclude))]
    if len(kept) != len(columns):
        state['withheld_columns'] = len(columns) - len(kept)
    return kept


def table(element: Element, walker: Any) -> ElementSnapshot | None:
    props = element.props
    visible = props.get('visible-columns')
    names: dict[str, str] = {}
    labels: dict[str, str] = {}
    columns: list[str] = []
    for column in element.columns:
        name = str(column.get('name') or column.get('field') or '')
        field = column.get('field')
        field = field if isinstance(field, str) else name
        if not name or (visible is not None and name not in visible):
            continue
        columns.append(field)
        names[name] = field
        labels[field] = str(column.get('label') or name)
    state: dict[str, Any] = {}
    columns = _drop_fields(columns, labels, walker.exclude_fields, state)
    data = TableData(columns=columns, labels=labels, rows=list(element.rows), source_rows=len(element.rows))

    # ui.table reports its filter and sort to the server, so no probe is needed.
    data.filter_text = str(getattr(element, 'filter', '') or '')
    if data.filter_text:
        state['filter'] = data.filter_text
    pagination = element.pagination or {}
    sort_by = pagination.get('sortBy')
    if sort_by:
        data.sort_by = names.get(sort_by, sort_by) if names.get(sort_by, sort_by) in columns else ''
        data.descending = bool(pagination.get('descending'))
        state['sorted_by'] = f'{labels.get(data.sort_by, sort_by)} {"descending" if data.descending else "ascending"}'
    if pagination.get('rowsPerPage'):
        state['page'] = pagination.get('page', 1)
        state['rows_per_page'] = pagination['rowsPerPage']
    selected = element.selected
    if selected:
        key = element.row_key
        state['selected'] = [row.get(key) for row in selected[:MAX_STATE_ITEMS]] if key in columns else len(selected)
    return _snapshot(element, walker, 'table', label=str(props.get('title') or nearby_label(element)),
                     table=data, state=state)


def _grid_columns(definitions: list[dict], parent: str = '') -> tuple[list[str], dict[str, str], list[str]]:
    columns: list[str] = []
    labels: dict[str, str] = {}
    computed: list[str] = []
    for definition in definitions:
        if 'children' in definition:
            sub_columns, sub_labels, sub_computed = _grid_columns(definition['children'], definition.get('headerName', ''))
            columns += sub_columns
            labels |= sub_labels
            computed += sub_computed
            continue
        field = definition.get('field') or definition.get('colId')
        header = definition.get('headerName') or field
        if not field:
            if header:
                computed.append(str(header))
            continue
        if definition.get('hide'):
            continue
        columns.append(field)
        labels[field] = f'{parent} {header}'.strip() if parent else str(header)
    return columns, labels, computed


def aggrid(element: Element, walker: Any) -> ElementSnapshot | None:
    options = element.options
    rows = options.get('rowData') or []
    definitions = options.get('columnDefs')
    if definitions:
        columns, labels, computed = _grid_columns(definitions)
    else:
        columns = list(rows[0]) if rows and isinstance(rows[0], dict) else []
        labels, computed = {}, []
    state: dict[str, Any] = {}
    columns = _drop_fields(columns, labels, walker.exclude_fields, state)
    if computed:
        state['computed_columns_not_readable'] = computed
    data = TableData(columns=columns, labels=labels, rows=list(rows), source_rows=len(rows),
                     dotted_fields=not options.get('suppressFieldDotNotation'))
    snapshot = _snapshot(element, walker, 'table', label=str(options.get('title') or nearby_label(element)),
                         table=data, state=state)
    walker.probe_grid(element, snapshot)
    return snapshot


# Charts (CAP-3).


def _first(value: Any) -> dict:
    if isinstance(value, list):
        return value[0] if value and isinstance(value[0], dict) else {}
    return value if isinstance(value, dict) else {}


def _plain(value: Any) -> Any:
    """Turn numpy arrays and Plotly's binary encoding into plain lists, with no numpy import."""
    if hasattr(value, 'tolist'):
        return value.tolist()
    if isinstance(value, dict) and 'bdata' in value:
        return _decode_bdata(value)
    if isinstance(value, tuple):
        return list(value)
    return value


_BDATA_FORMATS = {'f8': 'd', 'f4': 'f', 'i4': 'i', 'u4': 'I', 'i2': 'h', 'u2': 'H', 'i1': 'b', 'u1': 'B',
                  'int8': 'b', 'uint8': 'B', 'int16': 'h', 'uint16': 'H', 'int32': 'i', 'uint32': 'I',
                  'float32': 'f', 'float64': 'd'}


def _decode_bdata(value: dict) -> list[Any]:
    code = _BDATA_FORMATS.get(str(value.get('dtype')))
    if code is None:
        return []
    raw = base64.b64decode(value['bdata'])
    return list(struct.unpack(f'<{len(raw) // struct.calcsize(code)}{code}', raw))


_ECHART_PARTS = MappingProxyType({
    'candlestick': ('open', 'close', 'low', 'high'),
    'boxplot': ('min', 'Q1', 'median', 'Q3', 'max'),
})
"""Series whose points hold several values, in the order ECharts reads them."""


_ECHART_DRAWN_ONLY = frozenset({'radar', 'graph', 'sankey', 'chord', 'tree', 'themeRiver', 'parallel',
                                'lines', 'custom', 'surface', 'flowGL', 'graphGL', 'linesGL'})
"""Series types whose data is lost as a list of points, so an image tells more."""


def _echart_is_drawn_only(options: dict, dataset: dict | None) -> bool:
    kind = str(options.get('type') or '')
    data = _plain(options.get('data'))
    data = data if isinstance(data, list) else []
    if dataset and 'transform' in dataset and dataset.get('source') is None:
        return True  # The browser computes the data, so it is not here to read.
    if kind in ('treemap', 'sunburst'):
        return any(isinstance(item, dict) and item.get('children') for item in data)
    return kind in _ECHART_DRAWN_ONLY or kind.endswith('3D')


MAX_HEATMAP_ROWS = 50
"""A heatmap with more rows is a picture rather than a table, so it is left to an image."""


def _heatmap(name: str, kind: str, columns: list[Any] | None, rows: list[Any], cells: list[list[Any]],
             hidden: bool = False) -> list[Series]:
    """One series for each row of a heatmap, named after the row, with the columns as x."""
    if len(rows) > MAX_HEATMAP_ROWS:
        return [_drawn_only(name, kind, hidden)]
    return [Series(name=f'{name} {row}', kind=kind, x=None if columns is None else list(columns), y=values, part_of=name,
                   hidden=hidden, visual=True) for row, values in zip(rows, cells, strict=True)]


def _axis_position(value: Any, categories: list[Any], open_ended: bool) -> int | None:
    """Where a cell sits on an axis: by the name of its category, or by its position."""
    if value in categories and not isinstance(value, int):
        return categories.index(value)
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(categories):
        return value
    if open_ended and isinstance(value, str) and value != '-':
        categories.append(value)
        return len(categories) - 1
    return None


def _echart_heatmap(name: str, options: dict, chart: dict, dataset: dict | None) -> list[Series]:
    """Read [x, y, value] cells on two category axes. Any other heatmap is left to an image."""
    axes: list[list[Any]] = []
    listed: list[bool] = []
    for key in ('xAxis', 'yAxis'):
        given = chart.get(key)
        given = given if isinstance(given, list) else [given]
        position = options.get(f'{key}Index') or 0
        axis = given[position] if isinstance(position, int) and 0 <= position < len(given) else None
        axis = axis if isinstance(axis, dict) else {}
        data = _plain(axis.get('data'))
        if (axis.get('type') or ('category' if data else 'value')) != 'category':
            return [_drawn_only(name, 'heatmap')]
        axes.append([item.get('value') if isinstance(item, dict) else item for item in data or []])
        listed.append(bool(data))
    if options.get('coordinateSystem', 'cartesian2d') != 'cartesian2d':
        return [_drawn_only(name, 'heatmap')]
    if dataset is not None:
        names, rows = _dataset_rows(dataset)
    else:
        names, rows = [], [_plain(point.get('value') if isinstance(point, dict) else point)
                           for point in _plain(options.get('data')) or []]
    encode = options.get('encode') or {}
    keys = [_one(encode.get(key, index)) for index, key in enumerate(('x', 'y', 'value'))]
    cells: dict[tuple[int, int], Any] = {}
    for row in rows:
        x, y, value = (_cell(row, key, names) for key in keys)
        column, line = _axis_position(x, axes[0], not listed[0]), _axis_position(y, axes[1], not listed[1])
        if column is not None and line is not None:
            cells[line, column] = value
    if rows and not cells:
        return [_drawn_only(name, 'heatmap')]
    columns, lines = axes
    return _heatmap(name, 'heatmap', columns, lines,
                    [[cells.get((line, column)) for column in range(len(columns))] for line in range(len(lines))])


def _plotly_heatmap(name: str, trace: dict, hidden: bool) -> list[Series]:
    """Read a heatmap whose z is a list of rows. Any other form is left to an image."""
    z = trace.get('z')
    cells = _plain(z)
    if isinstance(z, dict) and isinstance(cells, list):
        shape = [int(part) for part in re.findall(r'\d+', str(z.get('shape') or ''))]
        width = shape[1] if len(shape) == 2 else 0
        cells = [cells[start:start + width] for start in range(0, len(cells), width)] if width else None
    cells = [_plain(row) for row in cells] if isinstance(cells, list) else []
    width = len(cells[0]) if cells and isinstance(cells[0], list) else 0
    columns, rows = _plain(trace.get('x')), _plain(trace.get('y'))
    fits = (width and all(isinstance(row, list) and len(row) == width for row in cells) and not trace.get('transpose')
            and (columns is None or len(columns) == width) and (rows is None or len(rows) == len(cells)))
    if not fits:
        return [_drawn_only(name, 'heatmap', hidden)]
    return _heatmap(name, 'heatmap', columns, rows or [f'row {index}' for index in range(len(cells))], cells, hidden)


def _drawn_only(name: str, kind: str, hidden: bool = False) -> Series:
    return Series(name=name, kind=kind, y=[], hidden=hidden, readable=False)


def _any_readable(series: list[Series]) -> bool:
    return not series or any(item.readable for item in series)


def _parts(name: str, kind: str, x: list[Any] | None, parts: dict[str, list[Any]]) -> list[Series]:
    """One series for each value of a candlestick or a box, all with the same x."""
    return [Series(name=f'{name} {part}', kind=kind, x=None if x is None else list(x), y=y, part_of=name)
            for part, y in parts.items()]


def echart(element: Element, walker: Any) -> ElementSnapshot | None:
    options = element.options
    title = _first(options.get('title')).get('text') or nearby_label(element)
    x_axis, y_axis = _first(options.get('xAxis')), _first(options.get('yAxis'))
    # As ECharts decides it: an axis with data and no type is a category axis.
    x_type, y_type = (axis.get('type') or ('category' if axis.get('data') else 'value') for axis in (x_axis, y_axis))
    horizontal = y_type == 'category' and x_type != 'category'
    category_axis = y_axis if horizontal else x_axis
    categories = category_axis.get('data')
    series_options = options.get('series')
    if isinstance(series_options, dict):
        series_options = [series_options]
    axis_type = str(category_axis.get('type') or ('category' if categories else 'value'))
    groups: list[list[Series]] = []
    column = 1
    for index, item in enumerate(series_options or []):
        if not isinstance(item, dict):
            groups.append([])
            continue
        dataset = _echart_dataset(options.get('dataset'), item) if item.get('data') is None else None
        labels = _ECHART_PARTS.get(str(item.get('type')))
        if _echart_is_drawn_only(item, dataset):
            groups.append([_drawn_only(str(item.get('name') or f'Series {index + 1}'), str(item.get('type') or ''))])
        elif item.get('type') == 'heatmap' and item.get('coordinateSystem') != 'calendar':
            # On a calendar there is one value for each date, which reads like a line.
            groups.append(_echart_heatmap(str(item.get('name') or f'Series {index + 1}'), item, options, dataset))
        elif labels:
            groups.append(_echart_parts(item, index, labels, categories, dataset, axis_type, horizontal, column))
        else:
            groups.append(_echart_series(item, index, options, categories, dataset, horizontal, column))
        # Without an encode, series that share a dataset take its columns in turn.
        column += len(labels) if labels and dataset else 1
    series = [item for group in groups for item in group]
    legend = _first(options.get('legend')).get('selected')
    if isinstance(legend, dict):
        for item in series:
            if legend.get(item.chart_name) is False:
                item.hidden = True
    state: dict[str, Any] = {}
    if x_axis.get('name'):
        state['x_axis'] = x_axis['name']
    if y_axis.get('name'):
        state['y_axis'] = y_axis['name']
    snapshot = _snapshot(element, walker, 'chart', label=str(title or ''), series=series, state=state,
                         readable=_any_readable(series))
    walker.probe_echart(element, snapshot, axis_type, _plain(categories), horizontal, groups)
    return snapshot


def _echart_dataset(datasets: Any, options: dict) -> dict:
    """The dataset a series reads. One that the browser computes with a transform has no source here."""
    if isinstance(datasets, dict):
        datasets = [datasets]
    datasets = [item for item in datasets or [] if isinstance(item, dict)]
    wanted = options.get('datasetId')
    if wanted is not None:
        return next((item for item in datasets if item.get('id') == wanted), {})
    position = options.get('datasetIndex') or 0
    return datasets[position] if isinstance(position, int) and 0 <= position < len(datasets) else {}


def _echart_parts(
    options: dict, index: int, labels: tuple[str, ...], categories: list | None, dataset: dict | None,
    axis_type: str, horizontal: bool, column: int,
) -> list[Series]:
    """Read a candlestick or a boxplot, where every number of a row is a value."""
    name = str(options.get('name') or f'Series {index + 1}')
    kind = str(options['type'])
    if axis_type != 'category':
        horizontal = options.get('layout') == 'vertical'
    base, values = ('y', 'x') if horizontal else ('x', 'y')
    encode = options.get('encode') or {}
    if dataset is not None:
        names, rows = _dataset_rows(dataset)
        own_x = True
    else:
        names = []
        rows = [point.get('value') if isinstance(point, dict) else point for point in _plain(options.get('data')) or []]
        rows = [_plain(row) for row in rows]
        # On a category axis, a row holds only the values, and its position gives the category.
        own_x = axis_type != 'category' or base in encode
        column = 1 if own_x else 0
    names = [item.get('name') if isinstance(item, dict) else item for item in options.get('dimensions') or names]
    x_key = _one(encode.get(base, 0))
    keys = encode.get(values)
    if keys is None:
        keys = range(column, column + len(labels))
    if isinstance(keys, (str, int)) or len(keys) < len(labels) or not rows:
        return [Series(name=name, kind=kind, y=[])]
    x: list[Any] | None = None
    if own_x:
        x = [_cell(row, x_key, names) for row in rows]
    if categories:
        # A row can name its category by position.
        positions = range(len(rows)) if x is None else x
        x = [categories[item] if isinstance(item, int) and 0 <= item < len(categories) else item for item in positions]
    return _parts(name, kind, x, {label: [_cell(row, key, names) for row in rows]
                                  for label, key in zip(labels, keys, strict=False)})


def _one(value: Any) -> Any:
    return value[0] if isinstance(value, (list, tuple)) and value else value


def _cell(row: Any, key: Any, names: list[Any]) -> Any:
    """One value of a row, by the name or the position of its column. ECharts writes a missing value as "-"."""
    if isinstance(row, dict):
        value = row.get(names[key] if isinstance(key, int) and key < len(names) else key)
    else:
        position = names.index(key) if isinstance(key, str) and key in names else key
        found = isinstance(row, (list, tuple)) and isinstance(position, int) and 0 <= position < len(row)
        value = row[position] if found else None
    return None if value == '-' else value


def _dataset_rows(dataset: dict) -> tuple[list[Any], list[Any]]:
    """The column names and the rows of an ECharts dataset: rows of objects, or of arrays with or without a header."""
    source = _plain(dataset.get('source'))
    names = [item.get('name') if isinstance(item, dict) else item for item in dataset.get('dimensions') or []]
    if not isinstance(source, list) or not source:
        return names, []
    first = _plain(source[0])
    if isinstance(first, dict):
        return names or list(first), source
    if not isinstance(first, list):
        return names, []
    header = dataset.get('sourceHeader')
    if not isinstance(header, (bool, int)):
        # As ECharts decides it: a first row with a number in it is data.
        header = all(isinstance(item, str) or item is None for item in first)
    return names or (first if header else []), [_plain(row) for row in source[int(header):]]


_ECHART_POSITIONED = frozenset({'line', 'bar', 'pictorialBar', 'scatter', 'effectScatter', 'heatmap'})
"""Series types whose rows start with a position. In others, such as a pie, a point's name says what it is."""


def _echart_series(
    options: dict, index: int, chart: dict, categories: list | None, dataset: dict | None, horizontal: bool, column: int,
) -> list[Series]:
    """Read a series with one value per point, and what a scatter chart shows beside it: names, sizes and colours."""
    name = str(options.get('name') or f'Series {index + 1}')
    kind = str(options.get('type') or '')
    if options.get('data') is None and dataset:
        return _echart_dataset_series(name, kind, options, index, chart, column, dataset)
    points = _plain(options.get('data')) or []
    rows = [_plain(point.get('value') if isinstance(point, dict) else point) for point in points]
    names = [item.get('name') if isinstance(item, dict) else item for item in options.get('dimensions') or []]
    encode = options.get('encode') or {}
    keys = _one(encode.get('x', 0)), _one(encode.get('y', 1))
    x_key, y_key = reversed(keys) if horizontal else keys
    value_categories = _first(chart.get('xAxis' if horizontal else 'yAxis')).get('data')
    x: list[Any] = []
    y: list[Any] = []
    has_own_x = False
    for position, (point, row) in enumerate(zip(points, rows, strict=True)):
        label = point.get('name') if isinstance(point, dict) else None
        is_row = isinstance(row, (list, tuple))
        if is_row and len(row) >= 2 and kind in _ECHART_POSITIONED:
            x.append(_category(_cell(row, x_key, names), categories))
            y.append(_category(_cell(row, y_key, names), value_categories))
            has_own_x = True
            continue
        if label is not None:
            x.append(label)
            has_own_x = True
        else:
            x.append(categories[position] if categories and position < len(categories) else position)
        y.append(row[0] if is_row and row else row)
    known_x = has_own_x or bool(categories)
    main = Series(name=name, kind=kind, x=x if known_x else None, y=y)
    extras: dict[str, list[Any]] = {}
    if kind in _ECHART_BUBBLES and any(isinstance(row, (list, tuple)) for row in rows):
        labels = [point.get('name') if isinstance(point, dict) else None for point in points]
        if any(label is not None for label in labels):
            extras['name'] = labels
        extras |= _bubble_values(options, index, chart, names, rows, keys)
    return [main, *_parts_beside(main, extras)]


def _category(value: Any, categories: Any) -> Any:
    """The name of a category that a row gives by its position."""
    if isinstance(categories, list) and isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(categories):
        category = categories[value]
        return category.get('value') if isinstance(category, dict) else category
    return value


_ECHART_BUBBLES = frozenset({'scatter', 'effectScatter'})


def _bubble_values(options: dict, index: int, chart: dict, names: list[Any], rows: list[Any],
                   keys: tuple[Any, Any]) -> dict[str, list[Any]]:
    """The columns that give points their size or colour. Any other column is not on screen, so it is left out."""
    width = max((len(row) for row in rows if isinstance(row, (list, tuple))), default=len(names))
    used = {_position(key, names) for key in keys}
    found: dict[int, str] = {}
    size = options.get(':symbolSize')
    if isinstance(size, str):
        # The size is a JavaScript function of the row, such as "v => v[2]" or "v => v.population".
        columns = [int(number) for number in re.findall(r'\[\s*(\d+)\s*\]', size)]
        words = re.findall(r'\.(\w+)', size) + re.findall(r'\[\s*["\'](.+?)["\']\s*\]', size)
        columns += [names.index(word) for word in words if word in names]
        for column in columns or [2]:
            found.setdefault(column, 'size')
    visual_maps = chart.get('visualMap')
    for visual in visual_maps if isinstance(visual_maps, list) else [visual_maps]:
        if not isinstance(visual, dict):
            continue
        targets = visual.get('seriesIndex')
        if targets not in (None, 'all') and index not in (targets if isinstance(targets, list) else [targets]):
            continue
        # As ECharts decides it: without a dimension, the last column.
        column = _position(visual.get('dimension', width - 1), names)
        if isinstance(column, int):
            found.setdefault(column, 'value')
    values: dict[str, list[Any]] = {}
    for column, label in found.items():
        if column in used or not 0 <= column < width:
            continue
        label = str(names[column]) if column < len(names) and names[column] else label
        values[label if label not in values else f'{label} {column + 1}'] = [_cell(row, column, names) for row in rows]
    return values


def _position(key: Any, names: list[Any]) -> Any:
    return names.index(key) if isinstance(key, str) and key in names else key


def _parts_beside(main: Series, parts: dict[str, list[Any]]) -> list[Series]:
    """More values of the same points, such as the sizes of bubbles, each as a series of its own."""
    series = _parts(main.name, main.kind, main.x, parts)
    for item in series:
        item.hidden = main.hidden
    return series


def _echart_dataset_series(
    name: str, kind: str, options: dict, index: int, chart: dict, column: int, dataset: dict,
) -> list[Series]:
    """Read a series from ECharts' dataset.source."""
    names, rows = _dataset_rows(dataset)
    encode = options.get('encode') or {}
    x_key, y_key = _one(encode.get('x', 0)), _one(encode.get('y', column))
    if rows and isinstance(rows[0], dict) and isinstance(y_key, int):
        y_key = min(y_key, len(names) - 1)
    y_name = names[y_key] if isinstance(y_key, int) and 0 <= y_key < len(names) else y_key
    known = y_name in (rows[0] if rows and isinstance(rows[0], dict) else names)
    if not rows or not (known or (isinstance(y_key, int) and isinstance(rows[0], list) and y_key < len(rows[0]))):
        return [Series(name=name, kind=kind, y=[])]
    main = Series(name=str(y_name) if known and not options.get('name') else name, kind=kind,
                  x=[_cell(row, x_key, names) for row in rows], y=[_cell(row, y_key, names) for row in rows])
    extras = _bubble_values(options, index, chart, names, rows, (x_key, y_key)) if kind in _ECHART_BUBBLES else {}
    return [main, *_parts_beside(main, extras)]


def plotly(element: Element, walker: Any) -> ElementSnapshot | None:
    figure = element.figure
    figure = figure if isinstance(figure, dict) else figure.to_plotly_json()
    layout = figure.get('layout') or {}
    title = layout.get('title')
    title = title.get('text') if isinstance(title, dict) else title
    traces = [_plotly_trace(trace, index) for index, trace in enumerate(figure.get('data') or [])]
    series = [item for trace in traces for item in trace]
    state: dict[str, Any] = {}
    for axis, name in (('xaxis', 'x_axis'), ('yaxis', 'y_axis')):
        axis_title = (layout.get(axis) or {}).get('title')
        axis_title = axis_title.get('text') if isinstance(axis_title, dict) else axis_title
        if axis_title:
            state[name] = axis_title
    snapshot = _snapshot(element, walker, 'chart', label=str(title or nearby_label(element)), series=series, state=state,
                         readable=_any_readable(series))
    walker.probe_plotly(element, snapshot, traces)
    return snapshot


_PLOTLY_PARTS = MappingProxyType({
    'candlestick': {'open': 'open', 'close': 'close', 'low': 'low', 'high': 'high'},
    'ohlc': {'open': 'open', 'close': 'close', 'low': 'low', 'high': 'high'},
    'box': {'lower fence': 'lowerfence', 'Q1': 'q1', 'median': 'median', 'Q3': 'q3', 'upper fence': 'upperfence'},
})
"""Traces that hold several values per point, each in its own attribute."""


_PLOTLY_DRAWN_ONLY = frozenset({
    'contour', 'contourcarpet', 'carpet', 'scattercarpet', 'surface', 'mesh3d', 'cone', 'streamtube', 'volume',
    'isosurface', 'scatter3d', 'choropleth', 'choroplethmap', 'choroplethmapbox', 'densitymap', 'densitymapbox',
    'scattergeo', 'scattermap', 'scattermapbox', 'scatterpolar', 'scatterpolargl', 'barpolar', 'scatterternary',
    'scattersmith', 'sankey', 'parcoords', 'parcats', 'splom', 'table', 'indicator', 'image'})
"""Trace types whose data is lost as a list of points, so an image tells more."""


def _plotly_trace(trace: dict, index: int) -> list[Series]:
    """The series of one trace: usually one, and one for each value of a candlestick or a precomputed box."""
    kind = str(trace.get('type') or 'scatter')
    name = str(trace.get('name') or f'Trace {index + 1}')
    hidden = trace.get('visible') in (False, 'legendonly')
    if kind == 'heatmap':
        return _plotly_heatmap(name, trace, hidden)
    if kind in _PLOTLY_DRAWN_ONLY:
        return [_drawn_only(name, kind, hidden)]
    parts = {label: list(values) for label, attribute in _PLOTLY_PARTS.get(kind, {}).items()
             if (values := _plain(trace.get(attribute))) is not None}
    if parts:
        x = _plain(trace.get('y' if trace.get('orientation') == 'h' else 'x'))
        series = _parts(name, kind, x if isinstance(x, list) else None, parts)
        for item in series:
            item.hidden = hidden
        return series
    if 'values' in trace:
        x, y = _plain(trace.get('labels')), _plain(trace.get('values'))
    else:
        x, y = _plain(trace.get('x')), _plain(trace.get('y'))
        if y is None:
            x, y = None, x
    main = Series(
        name=name,
        kind=kind,
        x=list(x) if x is not None else None,
        y=list(y) if y is not None else [],
        hidden=hidden,
    )
    sizes = _plain((trace.get('marker') or {}).get('size')) if kind in ('scatter', 'scattergl') else None
    # One size for every point is only a style.
    return [main, *_parts_beside(main, {'size': list(sizes)} if isinstance(sizes, list) else {})]


def pyplot(element: Element, walker: Any) -> ElementSnapshot | None:
    """Optional support for ui.pyplot: reads line data and titles from the figure's axes."""
    figure = getattr(element, 'fig', None)
    series: list[Series] = []
    titles = []
    for axes in getattr(figure, 'axes', ()):
        if axes.get_title():
            titles.append(axes.get_title())
        for index, line in enumerate(axes.get_lines()):
            name = line.get_label()
            series.append(Series(name=name if not str(name).startswith('_') else f'Line {index + 1}', kind='line',
                                 x=list(map(_scalar, line.get_xdata())), y=list(map(_scalar, line.get_ydata()))))
    return _snapshot(element, walker, 'chart', label=', '.join(titles) or nearby_label(element), series=series,
                     readable=bool(series))


def _scalar(value: Any) -> Any:
    return value.item() if hasattr(value, 'item') else value


# Extractors keyed by class name, so that optional dependencies are never imported.
REGISTRY: dict[str, Extractor] = {
    'AgGrid': Extractor(aggrid),
    'Table': Extractor(table),
    'EChart': Extractor(echart),
    'Plotly': Extractor(plotly),
    'Pyplot': Extractor(pyplot),
    'Mermaid': Extractor(mermaid),
    'Tabs': Extractor(tabs),
    'ChoiceElement': Extractor(choice_input),
    # These inherit from TextElement ahead of ValueElement, but what matters is their state.
    'Checkbox': Extractor(value_input),
    'Switch': Extractor(value_input),
    'Chip': Extractor(text_element, descend=True),
    'ValueElement': Extractor(value_input),
    'Markdown': Extractor(markdown),
    'Html': Extractor(html_element),
    'PadText': Extractor(pad_text),
    'Code': Extractor(code),
    'ChatMessage': Extractor(chat_message),
    'Tree': Extractor(tree),
    'Button': Extractor(button, descend=True),
    'Link': Extractor(link),
    'Image': Extractor(image),
    'InteractiveImage': Extractor(image),
    'Leaflet': Extractor(leaflet_map),
    'Scene': Extractor(unreadable('3d scene')),
    'Video': Extractor(unreadable('video')),
    'Audio': Extractor(unreadable('audio')),
    'Highchart': Extractor(unreadable('chart')),
    'Altair': Extractor(unreadable('chart')),
    'AnyWidget': Extractor(unreadable('widget')),
    'Xterm': Extractor(unreadable('terminal')),
    'TextElement': Extractor(text_element, descend=True),
}

SKIPPED = frozenset({
    'Tooltip', 'Timer', 'Keyboard', 'Query', 'Colors', 'DarkMode', 'Fullscreen', 'Icon', 'Spinner', 'Space',
    'Separator', 'Skeleton', 'Notification', 'ContextMenu', 'Teleport', 'Avatar', 'SkipLink', 'PageScroller',
    'Joystick', 'Upload', 'LinearProgress', 'CircularProgress', 'AskButton', 'PadChrome',
})


def register_extractor(element_class: type | str, function: Callable[[Element, Any], ElementSnapshot | None],
                       *, descend: bool = False) -> None:
    """Teach Glimpse to read a widget, for example a custom component of your own."""
    name = element_class if isinstance(element_class, str) else element_class.__name__
    REGISTRY[name] = Extractor(function, descend)
