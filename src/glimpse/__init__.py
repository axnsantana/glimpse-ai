"""Glimpse adds an AI assistant that can see the page to your NiceGUI app, in one line.

    import glimpse

    @ui.page('/')
    def dashboard():
        ui.echart(...)
        glimpse.attach()
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal

from .actions import Action, ActionError, ActionRecord, Undoable, action
from .config import GlimpseConfig, Pricing
from .engine import Engine, EngineError, Message
from .engines import AdkEngine, CouncilEngine, DirectEngine, LangGraphEngine, OfflineEngine
from .events import Usage
from .feedback import Feedback
from .followups import FOLLOW_UPS_EVENT, follow_up_rules
from .history import FileHistory, HistoryStore, SavedConversation
from .images import Image, ImageError, ToolResult
from .labels import LABELS
from .page import ElementSnapshot, PageContext, Series, TableData
from .prompt import DEFAULT_SYSTEM_PROMPT
from .serialize import Detail, json_serializer, text_serializer
from .session import ChatSession, Turn
from .telemetry import Telemetry
from .tools import Tool

__version__ = '0.9.2'

__all__ = [
    'DEFAULT_SYSTEM_PROMPT',
    'FOLLOW_UPS_EVENT',
    'LABELS',
    'Action',
    'ActionError',
    'ActionRecord',
    'AdkEngine',
    'ChatSession',
    'CouncilEngine',
    'Detail',
    'DirectEngine',
    'ElementSnapshot',
    'Engine',
    'EngineError',
    'Feedback',
    'FileHistory',
    'GlimpseConfig',
    'HistoryStore',
    'Image',
    'ImageError',
    'LangGraphEngine',
    'Message',
    'OfflineEngine',
    'PageContext',
    'Pricing',
    'SavedConversation',
    'Series',
    'TableData',
    'Telemetry',
    'Tool',
    'ToolResult',
    'Turn',
    'Undoable',
    'Usage',
    'action',
    'ask_button',
    'attach',
    'describe',
    'exclude',
    'follow_up_rules',
    'json_serializer',
    'register_extractor',
    'scratch_pad',
    'text_serializer',
]


if TYPE_CHECKING:
    # Editors see the real signatures. At runtime NiceGUI loads on first use, so the core stays framework-neutral.
    from .adapters.nicegui import ask_button, attach, register_extractor, scratch_pad
    from .engines._langchain import LangGraphPage as LangGraphPage
else:

    def __getattr__(name: str) -> Any:
        # A LangChain middleware is a subclass of LangChain's, so it can only load when it is used.
        # It is not in __all__, so that a star import works without LangChain.
        if name == 'LangGraphPage':
            from .engines._langchain import LangGraphPage

            return LangGraphPage
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')

    def attach(**options: Any) -> Any:
        """Add the assistant to this page, or at module level to every page.

        See glimpse.adapters.nicegui.attach for all options.
        """
        from .adapters.nicegui import attach as nicegui_attach

        return nicegui_attach(**options)

    def ask_button(element: Any, question: str = 'Explain this') -> Any:
        """Add a small button that opens the assistant and asks about one element."""
        from .adapters.nicegui import ask_button as nicegui_ask_button

        return nicegui_ask_button(element, question)

    def scratch_pad(element: Any) -> Any:
        """Mark an empty element as the area where the assistant puts charts, tables and text."""
        from .adapters.nicegui import scratch_pad as nicegui_scratch_pad

        return nicegui_scratch_pad(element)

    def register_extractor(element_class: Any, function: Callable[..., Any], *, descend: bool = False) -> None:
        """Teach Glimpse to read a widget it does not know."""
        from .adapters.nicegui import register_extractor as nicegui_register

        nicegui_register(element_class, function, descend=descend)


def describe(
    element: Any,
    *,
    id: str | None = None,
    label: str | None = None,
    description: str | Callable[[], str] | None = None,
    value: Any = None,
    available: bool | Callable[[], bool] = True,
    screenshot: bool | None = None,
    control: Literal['allow', 'ask', False] | None = None,
) -> Any:
    """Add what the screen cannot show to one element. All of this is extractable by end users (SEC-6).

    :param id: a stable name for answers to cite
    :param label: overrides the name Glimpse found
    :param description: explains the element, as text or a function returning text
    :param value: extra data, or a function read at ask time
    :param available: False withholds the element. A function lets it come and go
    :param screenshot: True lets the assistant see an image of this element, even with screenshots off on attach().
        False never sends an image of it. None follows attach(screenshots=...)
    :param control: for an input such as ui.select, with attach(view_actions=...). "allow" says that changing it only
        changes what the user sees, so the assistant may do it without asking. "ask", the default, asks the user first.
        False never lets the assistant change it. Changing a control runs your on_change code
    :return: the element
    """
    if control is not None and control is not False and control not in ('allow', 'ask'):
        raise ValueError(f'control must be "allow", "ask" or False, got {control!r}.')
    meta = dict(getattr(element, '_glimpse_meta', {}))
    meta.update({'id': id, 'label': label, 'description': description, 'value': value, 'available': available,
                 'screenshot': screenshot, 'control': control})
    element._glimpse_meta = meta
    return element


def exclude(element: Any) -> Any:
    """Withhold an element and everything inside it from the assistant (SEC-5)."""
    meta = dict(getattr(element, '_glimpse_meta', {}))
    meta['excluded'] = True
    element._glimpse_meta = meta
    return element
