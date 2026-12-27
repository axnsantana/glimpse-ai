"""ask_button(): a small button that asks the assistant about one element (#63)."""

from __future__ import annotations

import logging

from nicegui import ui
from nicegui.client import Client
from nicegui.element import Element

from .panel import GlimpsePanel

log = logging.getLogger('glimpse')


class AskButton(ui.button):
    """Capture skips this class: a button for the assistant is not part of what the page says."""

    def __init__(self, about: Element, question: str) -> None:
        super().__init__(icon='auto_awesome', on_click=self._ask)
        self.about = about
        self.question = question
        self.waiting = False
        self.props('flat round dense size=sm').props['aria-label'] = question
        self.tooltip(question)
        panel = _panel_of(self.client)
        self.wait(panel is not None and panel.answering)

    def wait(self, answering: bool) -> None:
        """Turn the button off while an answer runs. One that the app disabled itself stays disabled."""
        if answering and self.enabled:
            self.waiting = True
            self.disable()
        elif not answering and self.waiting:
            self.waiting = False
            self.enable()

    def _ask(self) -> None:
        panel = _panel_of(self.client)
        if panel is None or not panel.props['config']['chat']:
            log.warning('Glimpse: ask_button() was pressed on a page without an assistant. Call glimpse.attach() too.')
            return
        panel.show()
        panel.ask(self.question, about=self.about)


def _panel_of(client: Client) -> GlimpsePanel | None:
    return next((element for element in client.elements.values() if isinstance(element, GlimpsePanel)), None)


def update_ask_buttons(panel: GlimpsePanel) -> None:
    for element in list(panel.client.elements.values()):
        if isinstance(element, AskButton):
            element.wait(panel.answering)


def ask_button(element: Element, question: str = 'Explain this') -> ui.button:
    """Add a small button that opens the assistant and asks about one element.

    It goes where you call it, like any NiceGUI element. The assistant is told which element is meant, so a page can
    have several similar charts. It is off while an answer runs.

    :param element: the chart, table or other element to ask about. A card or a row means everything inside it
    :param question: what to ask, as the user sees it in the chat and as the button's tooltip
    :return: the button, a ui.button to style as you like
    """
    if not question.strip():
        raise ValueError('ask_button() needs a question.')
    return AskButton(element, question.strip())
