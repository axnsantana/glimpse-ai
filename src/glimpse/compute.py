"""Values for the scratch pad, computed from the page snapshot (#62).

The model says which columns, which calculation and which order. The numbers come from here, so a chart cannot show
one the model made up or added up wrong.
"""

from __future__ import annotations

import datetime
import math
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .page import ElementSnapshot, Series, TableData
from .summarize import as_number
from .tools import ToolInputError, filter_rows, find_column

OPERATIONS = ('none', 'sum', 'mean', 'median', 'min', 'max', 'count', 'distinct')
PERIODS = ('day', 'month', 'quarter', 'year')
ORDERS = ('as_is', 'high_to_low', 'low_to_high')
MAX_VALUE_COLUMNS = 8
MAX_SPLIT = 12
X_COLUMN = 'x'
"""The horizontal values of a chart, when a chart is the source."""


@dataclass
class Computed:
    """A small table of results: the first columns are the groups, and the rest are values."""

    columns: list[str]
    rows: list[list[Any]] = field(default_factory=list)
    group_columns: int = 0
    total: int = 0
    """Rows before the limit."""
    measure: str = ''
    """What the values are, when split_by names their columns."""


def table_of(element: ElementSnapshot) -> TableData:
    """The rows of a table, or the visible points of a chart as rows with a column for each series."""
    if element.table is not None:
        element.table.apply_view()
        return element.table
    visible = [series for series in element.series or () if not series.hidden]
    if not visible:
        raise ToolInputError(f'{element.id} has no rows or points to use.')
    return _series_table(visible)


def _series_table(visible: list[Series]) -> TableData:
    names: list[str] = []
    for series in visible:
        name, number = series.name, 2
        while name in names or name == X_COLUMN:
            name, number = f'{series.name} ({number})', number + 1
        names.append(name)
    horizontal = [series.x if series.x is not None else list(range(1, len(series.y) + 1)) for series in visible]
    if all(x == horizontal[0] for x in horizontal):
        # Point by point, so that an x value that appears twice stays two rows.
        rows = [{X_COLUMN: x} for x in horizontal[0]]
        for name, series in zip(names, visible, strict=True):
            for row, y in zip(rows, series.y, strict=False):
                row[name] = y
    else:
        by_x: dict[str, dict[str, Any]] = {}
        for name, series, xs in zip(names, visible, horizontal, strict=True):
            for x, y in zip(xs, series.y, strict=False):
                by_x.setdefault(str(x), {X_COLUMN: x})[name] = y
        rows = list(by_x.values())
    return TableData(columns=[X_COLUMN, *names], rows=[{**dict.fromkeys(names), **row} for row in rows], view_applied=True,
                     source_rows=len(rows))


def compute(
    table: TableData,
    *,
    group_by: list[str],
    values: list[str],
    operation: str = 'none',
    filters: Any = (),
    split_by: str | None = None,
    period: str | None = None,
    order: str = 'as_is',
    order_by: str | None = None,
    limit: int | None = None,
    header: Callable[[str, str], str] = lambda column, operation: f'{column} ({operation})',
) -> Computed:
    """Group, calculate, sort and cut. Raises ToolInputError with a reason the model can act on.

    :param group_by: columns that make the groups, or with operation "none" the first columns of each row
    :param split_by: one column of results for each value of this column
    :param period: put the dates of the first group column together by day, month, quarter or year
    :param order_by: the column of results to sort by. Default: the first one with numbers
    :param header: names a column of results, from the source column's name and the operation
    """
    groups = [find_column(table, name) for name in group_by]
    wanted = list(dict.fromkeys(find_column(table, name) for name in values))
    if len(wanted) > MAX_VALUE_COLUMNS:
        raise ToolInputError(f'At most {MAX_VALUE_COLUMNS} value columns fit.')
    if limit is not None and limit < 1:
        raise ToolInputError('limit must be at least 1.')
    rows = filter_rows(table, filters)
    if not rows:
        raise ToolInputError('No rows are left after the filters.')
    if period is not None:
        if not groups:
            raise ToolInputError('period needs a date column to group by.')
        rows = [{**row, groups[0]: _period(row.get(groups[0]), period, table.label(groups[0]))} for row in rows]

    if operation == 'none':
        if split_by is not None:
            raise ToolInputError('split_by needs an operation, such as sum.')
        if period is not None:
            raise ToolInputError('period needs an operation, such as sum.')
        columns = [*groups, *(column for column in wanted if column not in groups)]
        if not columns:
            raise ToolInputError('Name at least one column.')
        result = Computed([table.label(column) for column in columns], [[row.get(column) for column in columns] for row in rows],
                          group_columns=len(groups))
    else:
        result = _grouped(table, rows, groups, wanted, operation, split_by, header)

    result.total = len(result.rows)
    first = result.group_columns
    if order != 'as_is' or order_by is not None:
        index = _order_index(table, result, order_by)
        total = split_by is not None and order_by is None

        def size(row: list[Any]) -> tuple[bool, float, str]:
            numbers = [number for number in map(as_number, row[first:] if total else [row[index]]) if number is not None]
            if numbers:
                return False, sum(numbers), ''
            return row[index] in (None, ''), math.inf, str(row[index]).lower()

        result.rows.sort(key=size, reverse=order == 'high_to_low')
        if order == 'high_to_low':  # What has no value stays last either way.
            result.rows.sort(key=lambda row: size(row)[1] == math.inf)
    elif period is not None:
        result.rows.sort(key=lambda row: [str(value) for value in row[:first]])
    if limit is not None:
        result.rows = result.rows[:limit]
    return result


def _order_index(table: TableData, result: Computed, name: str | None) -> int:
    if name is None:
        numeric = [index for index in range(len(result.columns)) if any(as_number(row[index]) is not None for row in result.rows)]
        index = next((index for index in numeric if index >= result.group_columns), None)
        if index is None:
            raise ToolInputError('There is no column of numbers to sort by. Name one with order_by.')
        return index
    labels = {name.lower(), *(table.label(column).lower() for column in table.columns if column.lower() == name.lower())}
    # "Amount" also finds "Amount (sum)".
    for index, column in enumerate(result.columns):
        if column.lower() in labels or any(column.lower().startswith(f'{label} (') for label in labels):
            return index
    raise ToolInputError(f'The result has no column {name} to sort by. It has: {", ".join(result.columns)}')


def _grouped(table: TableData, rows: list[dict[str, Any]], groups: list[str], values: list[str], operation: str,
             split_by: str | None, header: Callable[[str, str], str]) -> Computed:
    if not values:
        if operation != 'count':
            raise ToolInputError(f'{operation} needs at least one value column.')
        values = ['']  # Counts rows.
    found: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    shown: dict[tuple[str, ...], list[Any]] = {}
    for row in rows:
        key = tuple(str(row.get(column)) for column in groups)
        found.setdefault(key, []).append(row)
        shown.setdefault(key, [row.get(column) for column in groups])

    def calculate(part: list[dict[str, Any]], column: str) -> Any:
        return _calculate([row.get(column) for row in part] if column else part, operation, table.label(column))

    measure = ''
    names = [header(table.label(column) if column else '', operation) for column in values]
    if split_by is None:
        results = [[*shown[key], *(calculate(part, column) for column in values)] for key, part in found.items()]
    else:
        if len(values) != 1:
            raise ToolInputError('split_by works with one value column.')
        split = find_column(table, split_by)
        parts = list(dict.fromkeys(str(row.get(split)) for row in rows))
        if len(parts) > MAX_SPLIT:
            raise ToolInputError(f'{table.label(split)} has {len(parts)} values, and split_by takes at most {MAX_SPLIT}. '
                                 'Filter it first, or split by another column.')
        measure, names = names[0], parts
        results = []
        for key, part in found.items():
            cells = [[row for row in part if str(row.get(split)) == name] for name in parts]
            results.append([*shown[key], *(calculate(cell, values[0]) if cell else None for cell in cells)])
    return Computed([*(table.label(column) for column in groups), *names], results, group_columns=len(groups),
                    measure=measure)


def _calculate(values: list[Any], operation: str, column: str) -> Any:
    present = [value for value in values if value is not None and value != '']
    if operation == 'count':
        return len(present)
    if operation == 'distinct':
        return len({str(value) for value in present})
    numbers = [number for number in map(as_number, present) if number is not None]
    if not numbers:
        if present:
            raise ToolInputError(f'Column {column} is not numeric.')
        return None
    if len(numbers) < len(present) / 2:
        raise ToolInputError(f'Column {column} is not numeric.')
    result = {'sum': sum, 'mean': statistics.fmean, 'median': statistics.median, 'min': min, 'max': max}[operation](numbers)
    return tidy(result)


def tidy(number: float) -> int | float:
    """Without the last digits that adding decimals leaves, such as 0.30000000000000004."""
    rounded = float(f'{number:.12g}')
    return int(rounded) if rounded == int(rounded) and abs(rounded) < 1e15 else rounded


def _period(value: Any, period: str, column: str) -> str:
    if isinstance(value, str):
        try:
            value = datetime.datetime.fromisoformat(value.strip())
        except ValueError:
            pass
    if not isinstance(value, datetime.date):  # A datetime is one too.
        if value in (None, ''):
            return ''
        raise ToolInputError(f'{column} holds {str(value)[:40]!r}, which is not a date such as 2026-12-27. Leave out period.')
    return {'day': f'{value:%Y-%m-%d}', 'month': f'{value:%Y-%m}', 'year': f'{value:%Y}',
            'quarter': f'{value:%Y}-Q{(value.month - 1) // 3 + 1}'}[period]
