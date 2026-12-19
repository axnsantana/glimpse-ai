"""The assistant panel. Its browser side lives in panel.js, inside a Shadow DOM (UI-3)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from nicegui.client import Client
from nicegui.element import Element

from ...config import GlimpseConfig
from ...engine import Engine
from ...images import Image
from ...page import ElementSnapshot
from ...session import ChatSession, Turn
from .capture import capture_page
from .screenshot import capture_element
from .view_actions import view_actions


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
        push: bool = True,
        open: bool = False,
        inspector: bool | str = True,
        agents: Any = None,
        chat: bool = True,
    ) -> None:
        super().__init__()
        self.props['config'] = {
            'title': title,
            'suggestions': list(suggestions),
            'width': width,
            'push': push,
            'open': open,
            'inspector': bool(inspector),
            'banner': str(getattr(engine, 'banner', '') or '') if chat else '',
            'mcp': agents is not None,
            'paired': agents is not None and agents.paired(client),
            'chat': chat,
        }
        self.inspector = inspector
        self.session = ChatSession(engine, config, lambda: capture_page(client, self.session.config), self._send_turn,
                                   run_in_page=self._run_in_page, page_actions=self._view_actions,
                                   screenshot=self._screenshot)
        self.on('glimpse_send', lambda event: self.ask(str(event.args.get('text', ''))))
        self.on('glimpse_cancel', lambda _: self.session.cancel())
        self.on('glimpse_clear', lambda _: self._clear())
        self.on('glimpse_inspect', lambda event: self._inspect(event.args.get('id')))
        self.on('glimpse_reveal', lambda event: self.reveal(event.args.get('turn'), event.args.get('id')))
        self.on('glimpse_undo', self._undo)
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

    def agent_status(self, connected: bool) -> None:
        """Show in the header whether an agent is paired with this browser."""
        if not self.is_deleted:
            self.run_method('setAgentStatus', connected)

    def ask(self, question: str) -> Any:
        """Ask a question, as if the user had typed it. Returns the task answering it."""
        if not self.props['config']['chat']:
            return None
        return self.session.ask(question)

    def _view_actions(self, page: Any) -> list[Any]:
        allowed = self.session.config.view_actions
        return view_actions(self.client, page, allowed) if allowed else []

    async def _screenshot(self, snapshot: ElementSnapshot, longest: int) -> Image:
        return await capture_element(self.client, snapshot, longest, self.session.config.exclude_fields)

    async def _undo(self, event: Any) -> None:
        await self.session.undo(event.args.get('turn'), event.args.get('index'))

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

    def _clear(self) -> None:
        self.session.reset()
        self.run_method('clear')

    def _inspect(self, turn_id: Any) -> None:
        if not self.inspector:
            return
        turn = next((turn for turn in self.session.turns if turn.id == turn_id), None)
        if turn is None:
            return
        engine = self.session.engine
        full = self.inspector == 'full'
        system = getattr(engine, '_system', None)
        system_prompt = system(turn.page) if full and system and turn.page else ''
        self.run_method('showInspection', turn.inspection(full=full, system_prompt=system_prompt))
