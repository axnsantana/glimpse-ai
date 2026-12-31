"""The assistant panel. Its browser side lives in panel.js, inside a Shadow DOM (UI-3)."""

from __future__ import annotations

import hashlib
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from nicegui import background_tasks
from nicegui.client import Client
from nicegui.element import Element

from ...config import GlimpseConfig
from ...engine import Engine, system_prompt_of
from ...history import MAX_SAVED_TURNS, ConversationKeeper, SavedHistory
from ...images import Image
from ...labels import Labels
from ...page import ElementSnapshot, PageContext
from ...session import FINAL_STATUSES, ChatSession, Turn
from . import _compat
from .capture import capture_page
from .controls import control_actions
from .scratch_pad import ScratchPad, find_pad, pad_actions
from .screenshot import capture_element
from .view_actions import view_actions

log = logging.getLogger('glimpse')

STORAGE_KEY = 'glimpse'
"""Where conversations live in app.storage.tab, by page path."""



def _user_id(user: Any) -> str:
    """The id attach(user=...) gives for whoever opened this page, or '' to save nothing."""
    try:
        value = user() if callable(user) else user
    except Exception:
        log.exception('Glimpse: user= failed, so conversations on this page are not saved')
        return ''
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        if value is not None:
            log.warning('Glimpse: user= must return a text or a number, so conversations on this page are not saved.')
        return ''
    return str(value).strip()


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
        history: SavedHistory | None = None,
        user: Any = None,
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
            'history': False,
        }
        self.inspector = inspector
        self.session = ChatSession(engine, config, lambda: capture_page(client, self.session.config), self._send_turn,
                                   run_in_page=self._run_in_page, page_actions=self._view_actions,
                                   screenshot=self._screenshot, on_change=self._save)
        self.keep_history = keep_history
        self._tab: Any = None
        self.keeper: ConversationKeeper | None = None
        name = _user_id(user) if history is not None else ''
        if history is not None and name:
            self.keeper = ConversationKeeper(history, name, self._history_page, self._save_status)
            self.props['config']['history'] = True
            background_tasks.create(history.sweep(), name='glimpse delete expired conversations')
        self._tab_key = _compat.page_key(client)
        self._pad: ScratchPad | None = None
        self.scratch_pad()  # So that an empty one says what it is for.
        self.answering = False
        """Whether an answer to a question in this panel is running."""
        if keep_history and chat:
            background_tasks.create(self._restore(), name='glimpse restore conversation')
        self._received: deque[str] = deque(maxlen=20)
        """Ids of the latest questions from the browser, which can send one twice after a lost connection."""
        self.on('glimpse_send', self._question_sent)
        self.on('glimpse_cancel', lambda _: self.session.cancel())
        self.on('glimpse_clear', lambda _: self._clear())
        self.on('glimpse_inspect', lambda event: self._inspect(event.args.get('id')))
        self.on('glimpse_reveal', lambda event: self.reveal(event.args.get('turn'), event.args.get('id')))
        self.on('glimpse_undo', self._undo)
        self.on('glimpse_history', self._show_history)
        self.on('glimpse_history_open', lambda event: self._open_saved(event.args.get('id')))
        self.on('glimpse_history_delete', lambda event: self._delete_saved(event.args.get('id')))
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
        saved = (tab.get(STORAGE_KEY) or {}).get(self._tab_key)
        if not isinstance(saved, dict) or saved.get('user', '') != (self.keeper.user if self.keeper else ''):
            return  # Someone else signed in in this tab since, and history= tells them apart.
        if self.keeper is not None:
            self.keeper.resume(saved.get('saved_as'))
        for turn in self.session.restore(saved):
            self._send_turn(turn)

    def _save(self) -> None:
        if self.keeper is not None:
            if self.session.turns:
                self.keeper.save(self.session.saved(MAX_SAVED_TURNS, for_storage=True))
            else:
                self.keeper.new()
        self._save_in_tab()

    def _history_page(self) -> str:
        """The page whose conversations the user sees here. Another page has other data, and maybe another assistant."""
        path = _compat.page_url(self.client)
        redact = self.session.config.redact
        name = redact(path) if redact else path
        # redact= can turn the paths of two customers into the same text, and their conversations must stay apart.
        return name if name == path else f'{name}#{hashlib.sha256(path.encode()).hexdigest()[:16]}'

    def _save_in_tab(self) -> None:
        if self._tab is None:
            return
        conversations = dict(self._tab.get(STORAGE_KEY) or {})
        if self.session.turns:
            state = self.session.saved(self.keep_history)
            if self.keeper is not None:
                state |= {'saved_as': self.keeper.mark(), 'user': self.keeper.user}
            conversations[self._tab_key] = state
        else:
            conversations.pop(self._tab_key, None)
        self._tab[STORAGE_KEY] = conversations

    def _save_status(self, status: str) -> None:
        self._save_in_tab()
        if not self.is_deleted:
            text = {'failed': 'not_saved', 'deleted': 'no_longer_saved'}.get(status)
            self.run_method('setSaveStatus', self.labels.get(text) if text else '')

    async def _show_history(self, _: Any = None, *, problem: str = '') -> None:
        if self.keeper is None:
            return
        shown: list[dict[str, Any]] = []
        try:
            shown = [{'id': item.id, 'title': item.title, 'updated': item.updated}
                     for item in await self.keeper.list()]
        except Exception:
            log.exception('Glimpse could not list the saved conversations')
            problem = 'history_failed'
        if not self.is_deleted:
            self.run_method('showHistory', shown, self.labels.get(problem) if problem else '')

    async def _open_saved(self, conversation_id: Any) -> None:
        if self.keeper is None:
            return
        try:
            saved = await self.keeper.load(conversation_id)
        except Exception:
            log.exception('Glimpse could not open a saved conversation')
            saved = None
        if self.is_deleted:
            return
        if saved is None:
            await self._show_history(problem='history_failed')
            return
        when = time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(float(saved['updated'])))
        turns = self.session.open(saved['state'], when)
        self.keeper.opened(saved)
        self._set_answering(False)
        self.run_method('hideHistory')
        self.run_method('clear')
        for turn in turns:
            self._send_turn(turn)
        self._save_in_tab()

    async def _delete_saved(self, conversation_id: Any) -> None:
        if self.keeper is None:
            return
        problem = ''
        try:
            if await self.keeper.delete(conversation_id):
                self._clear()
        except Exception:
            log.exception('Glimpse could not delete a saved conversation')
            problem = 'history_delete_failed'
        await self._show_history(problem=problem)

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

    def _question_sent(self, event: Any) -> None:
        """Take a question from the browser, and tell it so. Until then the browser keeps the question (#70)."""
        question_id = str(event.args.get('id') or '')
        accepted = bool(question_id) and question_id in self._received
        if not accepted and not self.session.running:
            accepted = True
            self._received.append(question_id)
            self.ask(str(event.args.get('text', '')))
        self.run_method('received', question_id, accepted)

    def show(self) -> None:
        """Open the panel."""
        self.run_method('setOpen', True)

    def _view_actions(self, page: Any) -> list[Any]:
        allowed = self.session.config.view_actions
        actions = [*view_actions(self.client, page, allowed), *control_actions(self.client, page, allowed)] if allowed else []
        pad = self.scratch_pad()
        return [*actions, *pad_actions(pad, page)] if pad is not None else actions

    def scratch_pad(self) -> ScratchPad | None:
        """The page's scratch pad, if the app marked an area for one. It may have been added after the panel."""
        area = find_pad(self.client)
        if area is None:
            self._pad = None
        elif self._pad is None or self._pad.area is not area:
            self._pad = ScratchPad(self.client, area, self.labels, self.session.config.allowed_link_hosts)
        return self._pad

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
        if not turn.agent:
            self._set_answering(turn.status not in FINAL_STATUSES)

    def _set_answering(self, answering: bool) -> None:
        if answering != self.answering:
            from .ask_button import update_ask_buttons

            self.answering = answering
            update_ask_buttons(self)

    def _clear(self) -> None:
        self.session.reset()
        self._set_answering(False)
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
