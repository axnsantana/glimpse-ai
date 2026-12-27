"""Settings for one attach() call."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from .actions import BUILTIN_VIEW_ACTIONS, SCRATCH_PAD_ACTIONS, Action, ActionRecord
from .events import Usage
from .feedback import Feedback
from .labels import ENGLISH, Labels
from .serialize import Serializer, text_serializer
from .tokens import estimate_tokens

MIN_BUDGET = 1000
MODEL_BUDGET = 'model'
"""budget= value that uses the model's whole context window."""
VISIBILITY_POLICIES = ('visible', 'reachable')


@dataclass(frozen=True)
class Pricing:
    """USD per million tokens. Supplied by the developer, because prices change.

    cache_read and cache_write are for prompt caching with Claude and Gemini. Without them, storing counts as 1.25
    times the input price and reading as 0.1 times. Reading costs less than that on some models, so pass their own price.
    """

    input: float = 0.0
    output: float = 0.0
    cache_read: float | None = None
    cache_write: float | None = None

    def cost(self, usage: Usage) -> float:
        read = self.input * 0.1 if self.cache_read is None else self.cache_read
        write = self.input * 1.25 if self.cache_write is None else self.cache_write
        plain = usage.input_tokens - usage.cache_read_tokens - usage.cache_write_tokens
        return (plain * self.input + usage.cache_read_tokens * read + usage.cache_write_tokens * write
                + usage.output_tokens * self.output) / 1_000_000


@dataclass(frozen=True)
class GlimpseConfig:
    context: str | Callable[[], str] = ''
    budget: int | str | None = 16000
    """The most input tokens one request may use. None sends everything, with no limit. "model" uses the
    model's context window, less its output tokens, and is resolved to a number by resolve_budget()."""
    visibility: str = 'visible'
    read_inactive_sections: bool = True
    exclude_fields: Collection[Any] = ()
    redact: Callable[[str], str] | None = None
    serializer: Serializer = text_serializer
    count_tokens: Callable[[str], int] = estimate_tokens
    on_usage: Callable[[Usage], Any] | None = None
    pricing: Pricing | None = None
    max_session_tokens: int | None = None
    max_session_cost: float | None = None
    allowed_link_hosts: Collection[str] = ()
    probe: bool = True
    probe_timeout: float = 1.0
    request_timeout: float = 300.0
    heartbeat: float = 5.0
    actions: tuple[Action, ...] = ()
    view_actions: bool | tuple[str, ...] = False
    """True offers every built-in view action, a tuple only those named. See BUILTIN_VIEW_ACTIONS."""
    max_actions_per_answer: int = 5
    approval_timeout: float = 300.0
    """Seconds an approval card waits for the user. No answer counts as no."""
    on_action: Callable[[ActionRecord], Any] | None = None
    telemetry: Any = None
    follow_ups: int = 0
    """How many follow-up questions to suggest under each answer. 0 suggests none."""
    """A resolved glimpse.Telemetry, or None when telemetry is off."""
    screenshots: str | None = None
    """None (off), "unreadable" for widgets with no readable data, or "all" for readable charts and images too."""
    max_screenshots: int = 2
    """The most images one answer may look at."""
    screenshot_size: int = 1024
    """The longest edge of an image, in pixels. Larger crops are scaled down before they leave the browser."""
    redact_image: Callable[..., Any] | None = None
    """Runs on each image before it is sent: (bytes, ElementSnapshot) -> bytes, or None to withhold it."""
    vision: bool | None = None
    """Whether the model takes images. None asks the engine, which knows the common cloud models."""
    on_feedback: Callable[[Feedback], Any] | None = None
    """Called when the user rates an answer. None shows no thumbs."""
    labels: Labels = ENGLISH
    """The panel's texts for this user."""
    mcp: str | None = None
    """None (off), "token" or "dev": outside agents may use the page through glimpse[mcp]."""

    def __post_init__(self) -> None:
        if isinstance(self.budget, str):
            if self.budget != MODEL_BUDGET:
                raise ValueError(f'budget must be a number of tokens, "{MODEL_BUDGET}" or None, got {self.budget!r}.')
        elif self.budget is not None and (isinstance(self.budget, bool) or self.budget < MIN_BUDGET):
            raise ValueError(f'budget must be at least {MIN_BUDGET} tokens, got {self.budget}.')
        if self.visibility not in VISIBILITY_POLICIES:
            raise ValueError(f'visibility must be one of {VISIBILITY_POLICIES}, got {self.visibility!r}.')
        names = [getattr(action, 'name', None) for action in self.actions]
        if not all(isinstance(action, Action) for action in self.actions):
            raise TypeError('actions= takes functions decorated with @glimpse.action.')
        from .tools import READ_TOOL_NAMES

        if not isinstance(self.view_actions, bool):
            unknown = sorted(set(self.view_actions) - set(BUILTIN_VIEW_ACTIONS))
            if unknown:
                raise ValueError(f'Unknown view actions: {", ".join(unknown)}. Choose from {", ".join(BUILTIN_VIEW_ACTIONS)}.')
        reserved = set(READ_TOOL_NAMES) | set(SCRATCH_PAD_ACTIONS) | (set(BUILTIN_VIEW_ACTIONS) if self.view_actions else set())
        if self.mcp is not None:
            reserved |= {'get_page', 'undo_last_action', 'look_at'}
        clashes = sorted({name for name in names if names.count(name) > 1 or name in reserved})
        if clashes:
            raise ValueError(f'Action names must be unique and differ from the built-in tools and actions: '
                             f'{", ".join(clashes)}.')
        from .images import MAX_SCREENSHOT_SIZE, MIN_SCREENSHOT_SIZE, SCREENSHOT_MODES

        if self.screenshots is not None and self.screenshots not in SCREENSHOT_MODES:
            raise ValueError(f'screenshots must be False, True, "unreadable" or "all", got {self.screenshots!r}.')
        if self.max_screenshots < 1:
            raise ValueError('max_screenshots must be at least 1.')
        if not MIN_SCREENSHOT_SIZE <= self.screenshot_size <= MAX_SCREENSHOT_SIZE:
            raise ValueError(f'screenshot_size must be between {MIN_SCREENSHOT_SIZE} and {MAX_SCREENSHOT_SIZE} pixels.')
        if self.max_actions_per_answer < 1:
            raise ValueError('max_actions_per_answer must be at least 1.')

