"""Settings for one attach() call."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from .actions import BUILTIN_VIEW_ACTIONS, Action, ActionRecord
from .events import Usage
from .serialize import Serializer, text_serializer
from .tokens import estimate_tokens

MIN_BUDGET = 1000
VISIBILITY_POLICIES = ('visible', 'reachable')


@dataclass(frozen=True)
class Pricing:
    """USD per million tokens. Supplied by the developer, because prices change."""

    input: float = 0.0
    output: float = 0.0

    def cost(self, usage: Usage) -> float:
        return (usage.input_tokens * self.input + usage.output_tokens * self.output) / 1_000_000


@dataclass(frozen=True)
class GlimpseConfig:
    context: str | Callable[[], str] = ''
    budget: int = 16000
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
    """A resolved glimpse.Telemetry, or None when telemetry is off."""

    def __post_init__(self) -> None:
        if self.budget < MIN_BUDGET:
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
        reserved = set(READ_TOOL_NAMES) | (set(BUILTIN_VIEW_ACTIONS) if self.view_actions else set())
        clashes = sorted({name for name in names if names.count(name) > 1 or name in reserved})
        if clashes:
            raise ValueError(f'Action names must be unique and differ from the read tools and the view actions: '
                             f'{", ".join(clashes)}.')
        if self.max_actions_per_answer < 1:
            raise ValueError('max_actions_per_answer must be at least 1.')

