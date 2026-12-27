"""The assistant panel. Its browser side lives in panel.js, inside a Shadow DOM (UI-3)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from nicegui import background_tasks
from nicegui.client import Client
from nicegui.element import Element

from ...config import GlimpseConfig
from ...engine import Engine, system_prompt_of
from ...images import Image
from ...labels import Labels
from ...page import ElementSnapshot, PageContext
from ...session import FINAL_STATUSES, ChatSession, Turn
from . import _compat
from .capture import capture_page
from .controls import control_actions
from .screenshot import capture_element
from .view_actions import view_actions

log = logging.getLogger('glimpse')

STORAGE_KEY = 'glimpse'
"""Where conversations live in app.storage.tab, by page path."""



def _entries_of(element: Element, page: PageContext) -> list[str]:
    """The ids of what the assistant can read in this element: its own, or those of the elements inside it."""
    own = [entry.id for entry in page.elements if entry.handle == element.id]
    inside = {child.id for child in element.descendants()}
    return own or [entry.id for entry in page.elements if entry.handle in inside]


class GlimpsePanel(Element, component='panel.js'):
    def __init__(
        self,
        client: Client,
        engine: Engine,
        config: GlimpseConfig,
        *,
        title: str = 'Assistant',
        suggestions: list[str] | tuple[str, ...] = (),
        width: int = 400,
        resizable: bool = True,
        push: bool = True,
        open: bool = False,
        inspector: bool | str = True,
        agents: Any = None,
        chat: bool = True,
        keep_history: int = 0,
        labels: Any = None,
    ) -> None:
        super().__init__()
        if labels is not None:
            config = replace(config, labels=Labels(labels() if callable(labels) else labels))
        self.labels = config.labels
        self.props['config'] = {
            'title': title,
            'suggestions': list(suggestions),
            'width': width,
            'resizable': resizable,
            'push': push,
            'open': open,
            'inspector': bool(inspector),
            'banner': self.labels.say(str(getattr(engine, 'banner', '') or '')) if chat else '',
            'labels': self.labels.for_browser(),
            'mcp': agents is not None,
            'paired': agents is not None and agents.paired(client),
            'chat': chat,
            'feedback': config.on_feedback is not None,
        }
        self.inspector = inspector
        self.session = ChatSession(engine, config, lambda: capture_page(client, self.session.config), self._send_turn,
                                   run_in_page=self._run_in_page, page_actions=self._view_actions,
                                   screenshot=self._screenshot, on_change=self._save if keep_history else None)
        self.keep_history = keep_history
        self._tab: Any = None
        self._path = _compat.page_url(client)
        self.answering = False
        """Whether an answer to a question in this panel is running."""
        if keep_history and chat:
            background_tasks.create(self._restore(), name='glimpse restore conversation')
        self.on('glimpse_send', lambda event: self.ask(str(event.args.get('text', ''))))
        self.on('glimpse_cancel', lambda _: self.session.cancel())
        self.on('glimpse_clear', lambda _: self._clear())
        self.on('glimpse_inspect', lambda event: self._inspect(event.args.get('id')))
        self.on('glimpse_reveal', lambda event: self.reveal(event.args.get('turn'), event.args.get('id')))
        self.on('glimpse_undo', self._undo)
        self.on('glimpse_feedback', self._rate)
        self.on('glimpse_approve', lambda event: self.session.resolve_approval(event.args.get('id'),
                                                                              event.args.get('approved')))
        # The stream stops when the client is gone for good, not on a brief reconnect (NFR-2).
        client.on_delete(self.session.cancel)
        self.agents = agents
        if agents is not None:
            agents.add_tab(self)
            client.on_delete(lambda: agents.remove_tab(self))
            self.on('glimpse_focus', lambda _: agents.touch(self))
            self.on('glimpse_mcp_open', lambda _: agents.show_connect(self))
            self.on('glimpse_mcp_disconnect', lambda _: agents.disconnect(self))

    async def _restore(self) -> None:
        """Show the conversation this tab had on this page before a reload (#15)."""
        try:
            await self.client.connected()
        except TimeoutError:
            return
        if self.is_deleted:
            return
        tab = _compat.tab_storage(self)
        if tab is None:
            log.warning('Glimpse: keep_history is ignored because NiceGUI keeps tab storage in Redis '
                        '(NICEGUI_REDIS_URL), where the conversation would be shared and kept for days.')
            return
        self._tab = tab
        saved = (tab.get(STORAGE_KEY) or {}).get(self._path)
        for turn in self.session.restore(saved):
            self._send_turn(turn)

    def _save(self) -> None:
        if self._tab is None:
            return
        conversations = dict(self._tab.get(STORAGE_KEY) or {})
        if self.session.turns:
            conversations[self._path] = self.session.saved(self.keep_history)
        else:
            conversations.pop(self._path, None)
        self._tab[STORAGE_KEY] = conversations

    def agent_status(self, connected: bool) -> None:
        """Show in the header whether an agent is paired with this browser."""
        if not self.is_deleted:
            self.run_method('setAgentStatus', connected)

    def ask(self, question: str, *, about: Element | None = None) -> Any:
        """Ask a question, as if the user had typed it. Returns the task answering it.

        :param about: the element the question is about. The assistant is told which one, and the user is not shown it
        """
        if not self.props['config']['chat']:
            return None
        return self.session.ask(question, about=None if about is None else lambda page: _entries_of(about, page))

    def show(self) -> None:
        """Open the panel."""
        self.run_method('setOpen', True)

    def _view_actions(self, page: Any) -> list[Any]:
        allowed = self.session.config.view_actions
        return [*view_actions(self.client, page, allowed), *control_actions(self.client, page, allowed)] if allowed else []

    async def _screenshot(self, snapshot: ElementSnapshot, longest: int) -> Image:
        return await capture_element(self.client, snapshot, longest, self.session.config.exclude_fields)

    async def _undo(self, event: Any) -> None:
        await self.session.undo(event.args.get('turn'), event.args.get('index'))

    async def _rate(self, event: Any) -> None:
        await self.session.rate(event.args.get('turn'), event.args.get('rating'), event.args.get('comment', ''))

    async def _run_in_page(self, call: Callable[[], Awaitable[Any]]) -> Any:
        """Run an action inside this page's layout, so that elements it creates, such as a notification, land here."""
        with self.client.layout:
            return await call()

    def reveal(self, turn_id: Any, element_id: Any) -> None:
        """Bring a source the user clicked on screen, for example by opening its tab. The browser then scrolls to it."""
        turn = next((turn for turn in self.session.turns if turn.id == turn_id), None)
        element = turn.page.element(str(element_id)) if turn and turn.page else None
        if element is not None and element.reveal is not None:
            element.reveal()

    def _send_turn(self, turn: Turn) -> None:
        if not self.is_deleted:
            self.run_method('upsert', turn.view())
        answering = turn.status not in FINAL_STATUSES
        if not turn.agent and answering != self.answering:
            from .ask_button import update_ask_buttons

            self.answering = answering
            update_ask_buttons(self)

    def _clear(self) -> None:
        self.session.reset()
        self.run_method('clear')

    def _inspect(self, turn_id: Any) -> None:
        if not self.inspector:
            return
        turn = next((turn for turn in self.session.turns if turn.id == turn_id), None)
        if turn is None:
            return
        full = self.inspector == 'full'
        system_prompt = system_prompt_of(self.session.engine, turn.page) if full and turn.page else ''
        self.run_method('showInspection', turn.inspection(full=full, system_prompt=system_prompt))
