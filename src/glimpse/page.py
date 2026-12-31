"""PageContext: the framework-neutral snapshot of one page at one moment."""

from __future__ import annotations

import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .images import Image
    from .tools import Tool

WITHHELD_VALUE = '[withheld]'
"""Stands in for the value of a password or other sensitive input."""
UNLIMITED_TOKENS = 1_000_000_000
"""What a request with no budget has left for tool results. The model's own limit applies."""


@dataclass
class Series:
    """One series of a chart, after any zoom in the browser is applied."""

    name: str
    y: list[Any]
    x: list[Any] | None = None
    kind: str = ''
    hidden: bool = False
    total_points: int | None = None
    """Points before zoom, when the zoom shows only some of them."""
    part_of: str = ''
    """The name on the chart, when this is one part of a series that draws several numbers per point.

    A candlestick named "ACME" is read as "ACME open", "ACME close", "ACME low" and "ACME high"."""
    readable: bool = True
    """False for a series whose data makes no sense as a list of points, such as a Sankey diagram. It has no points then."""
    visual: bool = False
    """True when an image adds to the points, such as for a heatmap, whose rows are read as one series each."""

    @property
    def chart_name(self) -> str:
        """The name of the series on the chart, which the legend uses."""
        return self.part_of or self.name


@dataclass
class TableData:
    """A table as the user sees it. Call apply_view() once to filter and sort rows."""

    columns: list[str]
    rows: list[dict[str, Any]]
    labels: dict[str, str] = field(default_factory=dict)
    source_rows: int | None = None
    """Rows before any filter. Defaults to len(rows)."""
    filter_text: str = ''
    sort_by: str = ''
    descending: bool = False
    dotted_fields: bool = False
    """Whether a column such as "a.b" reads a nested value, as AG Grid does."""
    view_applied: bool = False

    def apply_view(self) -> None:
        """Keep only the columns on screen, then apply filter_text and sort_by as the browser does.

        Rows are often dicts with more keys than the table displays. Projecting them here
        means that fields the user cannot see, or that were excluded, never reach an engine.
        This can be slow on large tables, so it runs outside the event loop.
        """
        if self.view_applied:
            return
        self.view_applied = True
        if self.source_rows is None:
            self.source_rows = len(self.rows)
        self.rows = [
            {column: _read_field(row, column, self.dotted_fields) for column in self.columns}
            for row in self.rows
        ]
        if self.filter_text:
            needle = self.filter_text.lower()
            self.rows = [
                row for row in self.rows
                if any(needle in str(row.get(column, '')).lower() for column in self.columns)
            ]
        if self.sort_by:
            self.rows = sorted(self.rows, key=lambda row: _sort_key(row.get(self.sort_by)), reverse=self.descending)

    def label(self, column: str) -> str:
        return self.labels.get(column) or column


def _read_field(row: Any, column: str, dotted: bool) -> Any:
    if not isinstance(row, dict):
        return None
    if column in row or not dotted:
        return row.get(column)
    value: Any = row
    for part in column.split('.'):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _sort_key(value: Any) -> tuple[int, float, str]:
    if isinstance(value, bool) or value is None:
        return (2, 0, str(value))
    if isinstance(value, (int, float)) and not math.isnan(value):
        return (0, float(value), '')
    return (1, 0, str(value).lower())


@dataclass
class ElementSnapshot:
    """One element on the page. The id is stable for the element's lifetime and is what answers cite."""

    id: str
    kind: str
    label: str = ''
    description: str = ''
    text: str | None = None
    value: Any = None
    has_value: bool = False
    options: list[Any] | None = None
    state: dict[str, Any] = field(default_factory=dict)
    table: TableData | None = None
    series: list[Series] | None = None
    extra: Any = None
    """Data added with glimpse.describe(value=...)."""
    section: str = ''
    """Where the element sits, for example "Tab: Orders"."""
    readable: bool = True
    """False for widgets whose data cannot be read, such as a 3D scene."""
    hidden_reason: str = ''
    """Why the user cannot see this now, such as "inactive tab". Empty for what is on screen."""
    dom_id: str = ''
    """The browser element to scroll to when an answer cites this element."""
    reveal: Callable[[], Any] | None = field(default=None, repr=False, compare=False)
    """Brings the element on screen, for example by opening its tab. Set by the adapter when it can."""
    handle: Any = field(default=None, repr=False, compare=False)
    """The adapter's own reference to the element, such as its NiceGUI ID, for view actions. Never sent to a model."""
    screenshot: bool | None = None
    """The developer's choice for this element: True allows images of it, False never. None follows screenshots=."""
    control: str | bool | None = None
    """The developer's choice for a control: "allow" lets the assistant change it without asking, False never lets it.
    None and "ask" ask the user first."""
    choices: list[Any] | None = field(default=None, repr=False, compare=False)
    """The raw values behind options, in the same order, for set_control. Never sent to a model."""
    can_look: bool = False
    """Whether the look_at tool can show this element now. Set for each request, never by an adapter."""

    @property
    def points(self) -> list[Series]:
        """The series of a chart that the user sees and that can be read as points."""
        return [series for series in self.series or () if series.readable and not series.hidden]

    @property
    def has_unreadable_part(self) -> bool:
        """Whether some of what the user sees here cannot be read, such as a 3D shape beside a line."""
        return not self.readable or any(not series.readable and not series.hidden for series in self.series or ())

    @property
    def needs_image(self) -> bool:
        """Whether an image tells more than the text, because a part cannot be read or its pattern matters."""
        return self.has_unreadable_part or any(series.visual for series in self.points)


@dataclass
class ContextReport:
    """What went into a request. The panel's inspector shows it."""

    budget: int | None = 0
    """None when the request had no budget (budget=None)."""
    usable: int = 0
    """The budget, less the safety margin kept when tokens are only estimated."""
    system_tokens: int = 0
    page_tokens: int = 0
    history_tokens: int = 0
    question_tokens: int = 0
    context_tokens: int = 0
    detail_level: int = 0
    off_screen_detail_level: int = 0
    """The detail level of entries the user cannot see now, which give way first."""
    dropped_messages: int = 0
    truncated_page: bool = False

    @property
    def used(self) -> int:
        return (self.system_tokens + self.page_tokens + self.history_tokens + self.question_tokens
                + self.context_tokens)

    @property
    def remaining(self) -> int:
        if self.budget is None:
            return UNLIMITED_TOKENS
        return max((self.usable or self.budget) - self.used, 0)


@dataclass
class PageContext:
    """The snapshot handed to an engine, together with its budgeted text form."""

    url: str = ''
    title: str = ''
    elements: list[ElementSnapshot] = field(default_factory=list)
    developer_context: str = ''
    notes: list[str] = field(default_factory=list)
    """Limits of this capture, such as a browser probe that timed out. Always sent to the model."""
    visibility: str = 'visible'
    captured_at: float = field(default_factory=time.time)
    rendered: str = ''
    """The page as text, already fitted to the budget. Filled in before the engine runs."""
    report: ContextReport = field(default_factory=ContextReport)
    actions: list[Tool] = field(default_factory=list, repr=False, compare=False)
    """Actions the assistant may call on this page, if the developer declared any (ACT-1)."""
    read_tools: list[Tool] = field(default_factory=list, repr=False, compare=False)
    """Read-only tools the session adds for this request, such as look_at when screenshots are on."""
    screenshot: Callable[[str], Awaitable[Image]] | None = field(default=None, repr=False, compare=False)
    """Captures one element as an image, with the developer's screenshot settings applied. None when they are off."""
    follow_ups: int = 0
    """How many follow-up questions to ask the model for at the end of its answer. 0 asks for none."""
    about: list[str] = field(default_factory=list)
    """The ids of the elements an ask_button() question is about. The question names them too."""

    def element(self, element_id: str) -> ElementSnapshot | None:
        for element in self.elements:
            if element.id == element_id:
                return element
        return None

    def manifest(self) -> list[dict[str, Any]]:
        """A compact list of what is on the page."""
        return [
            {'id': element.id, 'kind': element.kind, 'label': element.label, 'section': element.section,
             'hidden_reason': element.hidden_reason}
            for element in self.elements
        ]

    def to_prompt(self) -> str:
        """The developer context and page state, fenced for use in a model prompt."""
        from .prompt import page_block

        return page_block(self)

    async def capture(self, element_id: str) -> Image:
        """An image of one element as the user sees it now, for engines of your own (CAP-8).

        Follows the same rules as the look_at tool: screenshots must be on, and the element must be
        on screen and allowed. Raises ImageError with a reason otherwise.
        """
        from .images import ImageError

        if self.screenshot is None:
            raise ImageError('Screenshots are off for this page. Pass screenshots= to glimpse.attach().')
        return await self.screenshot(element_id)

    @property
    def tools(self) -> list[Tool]:
        """Read-only tools that fetch more of this snapshot on demand, then any actions."""
        from .tools import page_tools

        return [*page_tools(self), *self.read_tools, *self.actions]

    def read_only(self) -> PageContext:
        """The same snapshot without actions, for an engine that must only read, such as the council."""
        return replace(self, actions=[])
