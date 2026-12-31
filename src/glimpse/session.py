"""One conversation with the assistant, on one page, for one client.

This object owns all state of a conversation. The adapter keeps it on the client
connection and nothing is module-level, so sessions cannot see each other (SEC-1).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import copy
import functools
import inspect
import json
import logging
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any

from . import telemetry
from .actions import (
    BUILTIN_VIEW_ACTIONS,
    SCRATCH_PAD_ACTIONS,
    Action,
    ActionError,
    ActionRecord,
    Undoable,
    _show,
    actions_note,
    convert_arguments,
    strip_actions_note,
)
from .builder import _redact_page, prepare_request, resolve_budget
from .config import GlimpseConfig
from .engine import Engine, EngineError, Message, system_prompt_of
from .events import (
    USAGE_EVENT,
    Custom,
    RunError,
    StepFinished,
    StepStarted,
    TextMessageContent,
    ToolCallResult,
    ToolCallStart,
    Usage,
)
from .feedback import MAX_COMMENT_CHARS, RATINGS, Feedback
from .followups import DEFAULT_FOLLOW_UPS, FOLLOW_UPS_EVENT, clean_follow_ups, split_follow_ups
from .images import Image, ImageError
from .labels import ENGLISH, Labels
from .page import ElementSnapshot, PageContext
from .sanitize import check_blocks, hide_open_citation, render_safe
from .serialize import changes_text
from .telemetry import SessionTelemetry, TurnTrace
from .tools import READ_TOOL_NAMES, Tool, ToolInputError, look_at_tool

log = logging.getLogger('glimpse')

RENDER_INTERVAL = 0.05
MAX_RESULT_CHARS = 2000
"""An action's return value as the model sees it. The tool loop's budget can cut it further."""
_END = object()
AGENT_QUESTION = 'An agent is working on this page'
AGENT_NOTES = 50
"""The most lines the panel keeps of what an agent did, newest last."""
NOT_VISUAL_KINDS = frozenset({'audio'})
SAVED_STATE_VERSION = 1
"""The shape of ChatSession.saved(). restore() ignores any other version."""
"""Unreadable widgets that an image would not help with."""


FINAL_STATUSES = ('done', 'stopped', 'error')
MAX_ABOUT = 20
"""Element ids named in one question about a card or a row."""


def _about_note(ids: list[str]) -> str:
    """Tells the model which element an ask_button() question means. Only ids: a label is text from the page."""
    if not ids:
        return ('(The user pressed a button on one element of the page, but that element is not in the page state. '
                'Say that you cannot read it, and do not answer about another one.)')
    named = ', '.join(ids[:MAX_ABOUT])
    return (f'(The user pressed a button on this part of the page: {named}. Answer about it, and not about similar '
            'ones. Do not mention the id.)')


@dataclass
class Turn:
    """One question and its answer, as the panel shows it."""

    id: int
    question: str
    status: str = 'reading'
    """reading, thinking, streaming, done, stopped or error."""
    progress: str = 'Reading the page'
    text: str = ''
    blocks: list[dict[str, Any]] = field(default_factory=list)
    citations: list[str] = field(default_factory=list)
    gone_ids: set[str] = field(default_factory=set)
    """IDs from readings of the page before an action in this answer. Codes for elements that are gone are left out."""
    notices: list[str] = field(default_factory=list)
    engine_notices: list[str] = field(default_factory=list)
    """Remarks from the engine, such as an answer that was cut off."""
    error: str = ''
    page: PageContext | None = None
    tool_calls: list[dict[str, str]] = field(default_factory=list)
    usage: Usage | None = None
    question_sent: str = ''
    """The question after redaction and budgeting, which is what the engine and history get."""
    trace_context: Any = None
    """The OpenTelemetry span context of this answer, so a later rating joins its trace."""
    removed_images: int = 0
    blocked_links: int = 0
    actions: list[ActionRecord] = field(default_factory=list)
    """Actions the assistant called in this answer, in order (ACT-5)."""
    approval: dict[str, Any] | None = None
    """The action waiting for the user's approval, as the panel shows it."""
    undo: dict[int, Callable[[], Any]] = field(default_factory=dict, repr=False)
    """Undo functions for actions in this answer, by their index in actions."""
    images: list[dict[str, Any]] = field(default_factory=list, repr=False)
    """Images the assistant looked at in this answer, exactly as sent, for the inspector (CAP-8)."""
    before_tools: list[str] = field(default_factory=list)
    """Text the model wrote before it called a tool, such as "Let me look at chart-13." It is not
    part of the answer: shown run together with the answer, it reads as noise and names raw ids."""
    agent: bool = False
    """An outside agent's work through glimpse[mcp], not a question typed in the panel. Its text lists what the
    agent did, written by Glimpse, never by the agent."""
    asked_at: float = 0.0
    """When the user asked. A restored answer shows it, as its numbers may be old."""
    restored: bool = False
    """Shown again after a page reload. The page it read is gone, so its sources only name what it used."""
    restored_sources: list[dict[str, Any]] = field(default_factory=list)
    restored_actions: list[dict[str, Any]] = field(default_factory=list)
    follow_ups: list[str] = field(default_factory=list)
    """Questions the user might ask next, shown as chips under the latest answer. Never part of the history."""
    follow_ups_sent: bool = False
    """The engine sent its follow-ups as an event, so a block in the text does not replace them."""

    feedback: Feedback | None = None
    """What the user said about this answer, once on_feedback has it."""
    feedback_failed: bool = False
    about: Callable[[PageContext], list[str]] | None = field(default=None, repr=False)
    """Finds the ids of the elements the question is about, for one asked with ask_button()."""
    labels: Labels = field(default=ENGLISH, repr=False)
    """The panel's texts. Everything else in a turn stays in English, and view() swaps what Glimpse wrote."""

    def sources(self) -> list[dict[str, str]]:
        """Elements this answer used: those it cited, then those its tools read (UI-7)."""
        if self.page is None:
            return self.restored_sources
        wanted = [*self.citations, *(call['element_id'] for call in self.tool_calls if call.get('element_id'))]
        sources = []
        for element_id in dict.fromkeys(wanted):
            element = self.page.element(element_id)
            if element is not None:
                sources.append({'id': element.id, 'label': _source_label(element), 'kind': element.kind,
                                'dom': element.dom_id, 'reveal': element.reveal is not None})
        return sources

    @property
    def rateable(self) -> bool:
        """Whether the user can rate this answer. One from before a reload is shown, but its text is gone."""
        return self.status == 'done' and bool(self.text) and not self.agent and not self.restored

    def view(self) -> dict[str, Any]:
        """Everything the browser needs to draw this turn. Holds no raw model output."""
        return {
            'id': self.id,
            'question': self.labels.say(self.question) if self.agent else self.question,
            'status': self.status,
            'progress': self.labels.say(self.progress),
            'blocks': self.labels.blocks(self.blocks),
            'sources': self.sources(),
            'notices': [self.labels.say(notice) for notice in self.notices],
            'error': self.labels.say(self.error),
            'tokens': self.page.report.used if self.page else None,
            'budget': self.page.report.budget if self.page else None,
            'approval': self.approval and self._shown_approval(self.approval),
            'agent': self.agent,
            'restored': self.restored,
            'asked_at': self.asked_at,
            'follow_ups': self.follow_ups if self.status == 'done' else [],
            'rateable': self.rateable,
            'feedback': {'rating': self.feedback.rating if self.feedback else '',
                         'comment': self.feedback.comment if self.feedback else '', 'failed': self.feedback_failed},
            'actions': self.restored_actions or [
                {'label': self._action_label(record.name, record.label), 'status': record.status, 'level': record.level,
                 'arguments': [[name, value] for name, value in _shown_arguments(record, self.labels)],
                 'undoable': record.undoable}
                for record in self.actions],
        }

    def _action_label(self, name: str, label: str) -> str:
        return self.labels.action(label) if name in (*BUILTIN_VIEW_ACTIONS, *SCRATCH_PAD_ACTIONS) else label

    def _shown_approval(self, approval: dict[str, Any]) -> dict[str, Any]:
        shown = {key: value for key, value in approval.items() if key != 'name'}
        shown['label'] = self._action_label(approval['name'], approval['label'])
        return shown

    def inspection(self, *, full: bool = False, system_prompt: str = '') -> dict[str, Any]:
        """What the assistant saw for this answer (UI-6)."""
        if self.page is None:
            return {'id': self.id, 'available': False}
        report = self.page.report
        data: dict[str, Any] = {
            'id': self.id,
            'available': True,
            'page': self.page.rendered,
            'notes': self.page.notes,
            'parts': [
                [self.labels.get('part_page'), report.page_tokens],
                [self.labels.get('part_history'), report.history_tokens],
                [self.labels.get('part_question'), report.question_tokens],
                [self.labels.get('part_context'), report.context_tokens],
                [self.labels.get('part_system'), report.system_tokens],
            ],
            'tokens': report.used,
            'budget': report.budget,
            'detail_level': report.detail_level,
            'dropped_messages': report.dropped_messages,
            'tool_calls': self.tool_calls,
            'actions': [{'name': record.name, 'arguments': json.dumps(record.arguments, default=str),
                         'status': record.status, 'confirmed': record.confirmed, 'result': record.result}
                        for record in self.actions],
            'images': self.images,
            'usage': _usage_dict(self.usage),
        }
        if full:
            data['developer_context'] = self.page.developer_context
            data['system_prompt'] = system_prompt
        return data


def _source_label(element: ElementSnapshot) -> str:
    """A name a user can recognize, so that a source is not just called "text"."""
    if element.label:
        return element.label
    text = (element.text or '').strip()
    if text:
        return text if len(text) <= 32 else text[:31].rstrip() + '…'
    return element.kind


def _result_text(result: Any) -> str:
    if result is None:
        return 'Done.'
    text = result if isinstance(result, str) else json.dumps(result, default=str)
    return text[:MAX_RESULT_CHARS] or 'Done.'


def _target_name(action: Action, arguments: dict[str, Any], page: PageContext | None) -> str:
    """What the user calls the element a built-in action is for. Its id means nothing to them."""
    if page is None or action.name not in (*BUILTIN_VIEW_ACTIONS, *SCRATCH_PAD_ACTIONS):
        return ''
    element = page.element(arguments.get('item_id') or arguments.get('element_id') or '')
    return _source_label(element) if element is not None else ''


def _builtin_arguments(name: str, arguments: dict[str, Any], labels: Labels, target: str) -> list[tuple[str, str]]:
    """A built-in action's arguments, with the element's name in place of its id."""
    if name in SCRATCH_PAD_ACTIONS:
        # The item on the pad says the rest.
        arguments = {key: arguments[key] for key in ('title', 'item_id') if key in arguments}
    shown = []
    for key, value in arguments.items():
        if key in ('element_id', 'item_id'):
            # The label of set_control already names the control.
            if target and name != 'set_control':
                shown.append((labels.argument(key), target))
        else:
            shown.append((labels.argument(key), _shown_value(value, labels)))
    return shown


def _shown_arguments(record: ActionRecord, labels: Labels) -> list[tuple[str, str]]:
    if record.name in (*BUILTIN_VIEW_ACTIONS, *SCRATCH_PAD_ACTIONS):
        return _builtin_arguments(record.name, record.arguments, labels, record.target)
    return [(name.replace('_', ' '), _shown_value(value, labels)) for name, value in record.arguments.items()]


def _approval_arguments(action: Action, arguments: dict[str, Any], labels: Labels, target: str) -> list[tuple[str, str]]:
    properties = action.parameters.get('properties', {})
    arguments = {name: value for name, value in arguments.items() if name in properties}
    if action.name in BUILTIN_VIEW_ACTIONS:
        return _builtin_arguments(action.name, arguments, labels, target)
    return [(properties[name].get('title', name), _shown_value(value, labels)) for name, value in arguments.items()]


def _shown_value(value: Any, labels: Labels) -> str:
    return labels.get('yes' if value else 'no') if isinstance(value, bool) else _show(value)


def _usage_dict(usage: Usage | None) -> dict[str, Any] | None:
    if usage is None:
        return None
    return {'input': usage.input_tokens, 'output': usage.output_tokens, 'model': usage.model, 'cost': usage.cost,
            'cached': usage.cache_read_tokens, 'estimated': usage.estimated}


class ChatSession:
    def __init__(
        self,
        engine: Engine,
        config: GlimpseConfig,
        capture: Callable[[], Awaitable[PageContext]],
        on_turn: Callable[[Turn], None],
        run_in_page: Callable[[Callable[[], Awaitable[Any]]], Awaitable[Any]] | None = None,
        page_actions: Callable[[PageContext], list[Action]] | None = None,
        screenshot: Callable[[ElementSnapshot, int], Awaitable[Image]] | None = None,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self.engine = engine
        self.config = resolve_budget(config, engine)
        self.capture = capture
        self.on_turn = on_turn
        self.run_in_page = run_in_page
        """Runs an action where the adapter needs it, such as inside the page's UI context."""
        self.page_actions = page_actions
        """Built-in actions the adapter offers for one captured page, such as view actions."""
        self.screenshot = screenshot
        """Captures one element as an image of at most a given longest edge. Supplied by the adapter (CAP-8)."""
        self.on_change = on_change
        """Called when the conversation changed: an answer finished, an action was undone, or it was cleared."""
        self._approval: tuple[str, asyncio.Future] | None = None
        self._approval_lock = asyncio.Lock()
        self.turns: list[Turn] = []
        self.history: list[Message] = []
        self.total_tokens = 0
        self.total_cost = 0.0
        self._task: asyncio.Task | None = None
        self._stopping: set[asyncio.Task] = set()
        """Answers of a conversation that was left, still closing their engine. Referenced so that they can finish."""
        self._last_render = 0.0
        self._feedback_key = secrets.token_hex(8)
        self._telemetry: SessionTelemetry | None = None
        if config.telemetry is not None:
            try:
                self._telemetry = SessionTelemetry(config.telemetry, engine=engine)
            except Exception:
                log.exception('Glimpse telemetry could not start, so this session is not traced')

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def ask(self, question: str, *, about: Callable[[PageContext], list[str]] | None = None) -> asyncio.Task | None:
        """Start answering. Returns None if an answer is already running or the question is empty.

        :param about: finds the ids of the elements the question is about, once the page is read
        """
        question = question.strip()
        if not question or self.running:
            return None
        turn = Turn(id=self._next_id(), question=question, about=about, asked_at=time.time(), labels=self.config.labels)
        self.turns.append(turn)
        limit = self._limit_reached()
        if limit:
            turn.status, turn.error, turn.progress = 'error', limit, ''
            if self._telemetry is not None:
                self._telemetry.limit_reached()
            self.on_turn(turn)
            return None
        self.on_turn(turn)
        self._task = asyncio.create_task(self._run(turn))
        return self._task

    def _next_id(self) -> int:
        return max((turn.id for turn in self.turns), default=0) + 1

    def cancel(self) -> None:
        """Stop the answer in progress. The engine's iterator is closed."""
        if self.running:
            self._task.cancel()

    def _leave(self) -> None:
        """Stop the answer in progress and do not wait for it. An engine can take seconds to close, and a question
        asked in the new conversation meanwhile was dropped as if an answer were still running (#70)."""
        if self.running:
            self._task.cancel()
            self._stopping.add(self._task)
            self._task.add_done_callback(self._stopping.discard)
            self._task = None

    def reset(self) -> None:
        """Start a new conversation. Session totals stay, as they guard spending."""
        self._leave()
        self.turns.clear()
        self.history.clear()
        self._changed()

    def _changed(self) -> None:
        if self.on_change is not None:
            try:
                self.on_change()
            except Exception:
                log.exception('Glimpse could not save the conversation')

    def saved(self, max_turns: int | None = None, *, for_storage: bool = False) -> dict[str, Any]:
        """The finished conversation as plain JSON values, to show again after a page reload (#15).

        Holds what the panel showed and the history as text, never the page snapshot, images or Undo functions.
        Session totals are kept too, so a reload does not reset max_session_tokens or max_session_cost.

        :param for_storage: for a copy that leaves memory. The question and the texts beside the answer go through
            redact=, as the model's own words and the history already did, and the session totals stay out
        """
        redact = self.config.redact if for_storage and self.config.redact else lambda text: text
        turns = [turn for turn in self.turns if turn.status in FINAL_STATUSES]
        history = self.history
        if max_turns is not None:
            turns = turns[-max_turns:] if max_turns else []
            history = history[-2 * max_turns:] if max_turns else []
        shown = []
        for turn in turns:
            view = turn.view()
            shown.append({
                'id': turn.id, 'question': redact(turn.question), 'status': turn.status, 'at': turn.asked_at,
                'blocks': view['blocks'],
                'notices': view['notices'], 'error': turn.error, 'agent': turn.agent,
                'sources': [{'id': source['id'], 'label': redact(source['label']), 'kind': source['kind']}
                            for source in view['sources']],
                'actions': [{**action, 'label': redact(action['label']), 'undoable': False,
                             'arguments': [[name, redact(value)] for name, value in action['arguments']]}
                            for action in view['actions']],
                'follow_ups': view['follow_ups'],
            })
        state = {'version': SAVED_STATE_VERSION, 'turns': shown,
                 'history': [[message.role, message.content] for message in history]}
        if not for_storage:
            state |= {'total_tokens': self.total_tokens, 'total_cost': self.total_cost}
        return state

    def open(self, state: Any, saved_at: str) -> list[Turn]:
        """Show a saved conversation in place of this one, and go on from it. Returns the turns to show.

        :param saved_at: when it was last saved, for the model: its earlier answers describe the page as it was then
        """
        self._leave()
        self.turns = []
        self.history = []
        turns = self.restore(state)
        if self.history and self.history[-1].role == 'assistant':
            last = self.history[-1]
            note = (f'[The conversation up to here is from {saved_at}. Its answers describe the page as it was then, so '
                    'take current values from the page state.]')
            self.history[-1] = Message('assistant', f'{last.content}\n{note}')
        return turns

    def restore(self, state: Any) -> list[Turn]:
        """Take back a conversation from saved(). Anything malformed is skipped. Returns the turns to show."""
        if self.turns or not isinstance(state, dict) or state.get('version') != SAVED_STATE_VERSION:
            return []
        turns = []
        for item in state.get('turns') or []:
            try:
                turn = Turn(id=int(item['id']), question=str(item['question']), status=str(item['status']),
                            progress='', blocks=check_blocks(item['blocks'], self.config.allowed_link_hosts),
                            notices=[str(n) for n in item['notices']],
                            error=str(item['error']), agent=bool(item['agent']), restored=True,
                            asked_at=float(item.get('at') or 0),
                            labels=self.config.labels,
                            restored_sources=[{'id': str(s['id']), 'label': str(s['label']), 'kind': str(s['kind']),
                                               'dom': '', 'reveal': False} for s in item['sources']])
                turn.restored_actions = [
                    {'label': str(a['label']), 'status': str(a['status']), 'level': str(a['level']),
                     'arguments': [[str(name), str(value)] for name, value in a['arguments']], 'undoable': False}
                    for a in item['actions']]
                turn.follow_ups = clean_follow_ups(item.get('follow_ups') or [], max(self.config.follow_ups, 0))
            except (KeyError, TypeError, ValueError):
                continue
            turns.append(turn)
        history = []
        for entry in state.get('history') or []:
            if isinstance(entry, list) and len(entry) == 2 and entry[0] in ('user', 'assistant'):
                history.append(Message(entry[0], str(entry[1])))
        self.turns = turns
        self.history = history
        try:
            self.total_tokens = max(self.total_tokens, int(state.get('total_tokens', 0)))
            self.total_cost = max(self.total_cost, float(state.get('total_cost', 0.0)))
        except (TypeError, ValueError):
            pass
        return turns

    def _limit_reached(self) -> str:
        config = self.config
        if config.max_session_tokens is not None and self.total_tokens >= config.max_session_tokens:
            return 'This session has reached its usage limit, so the assistant cannot answer more questions.'
        if config.max_session_cost is not None and self.total_cost >= config.max_session_cost:
            return 'This session has reached its spending limit, so the assistant cannot answer more questions.'
        return ''

    async def _run(self, turn: Turn) -> None:
        with self._telemetry.turn() if self._telemetry is not None else contextlib.nullcontext() as trace:
            error_type = ''
            try:
                await self._answer(turn, trace)
                if turn.status != 'error':
                    turn.status = 'done'
                else:
                    error_type = 'run_error'
            except asyncio.CancelledError:
                turn.status = 'stopped'
            except EngineError as error:
                turn.status, turn.error = 'error', error.user_message
                error_type = 'engine_error'
            except TimeoutError:
                turn.status, turn.error = 'error', 'The assistant took too long to answer.'
                error_type = 'timeout'
            except Exception as error:
                log.exception('Glimpse engine failed')
                turn.status, turn.error = 'error', 'The assistant could not answer. The details are in the server log.'
                error_type = type(error).__qualname__
            turn.progress = ''
            # After "New chat" or another conversation was opened, this answer belongs to neither.
            if any(shown is turn for shown in self.turns):
                self._render(turn, force=True)
                self._remember(turn)
                self._changed()
            if trace is not None:
                trace.error_type = error_type
                trace.finish(turn)

    async def _capture(self, trace: TurnTrace | None) -> PageContext:
        if trace is None:
            return await self.capture()
        span = trace.capture_span()
        page: PageContext | None = None
        try:
            page = await self.capture()
            return page
        finally:
            trace.capture_done(span, page, '' if page is not None else 'capture_failed')

    async def _answer(self, turn: Turn, trace: TurnTrace | None = None) -> None:
        page = await self._capture(trace)
        turn.page = page
        # Set before the request is shaped, so the system prompt and the budget know about them.
        page.actions = self._action_tools(turn, page)
        page.follow_ups = max(self.config.follow_ups, 0)
        self._offer_screenshots(turn, page)
        question = turn.question
        if turn.about is not None:
            page.about = turn.about(page)
            question = f'{question}\n\n{_about_note(page.about)}'
        overhead = getattr(self.engine, 'overhead_text', None)
        messages, page = await asyncio.to_thread(
            prepare_request, page, list(self.history), question, self.config,
            overhead_text=overhead(page) if overhead else '',
            reserved_tokens=getattr(self.engine, 'reserved_tokens', 0),
        )
        turn.question_sent = messages[-1].content
        if trace is not None:
            system = system_prompt_of(self.engine, page) if trace.content == 'full' else ''
            trace.request_built(messages, page, system)
        turn.status, turn.progress = 'thinking', 'Thinking'
        self._render(turn, force=True)

        usage: Usage | None = None
        async for event in self._stream(turn, messages, page):
            if isinstance(event, str):
                event = TextMessageContent(event)
            if isinstance(event, TextMessageContent):
                turn.text += event.delta
                turn.status, turn.progress = 'streaming', ''
                self._render(turn)
            elif isinstance(event, StepStarted):
                turn.progress = event.step_name
                self._render(turn, force=True)
            elif isinstance(event, StepFinished):
                turn.progress = 'Thinking' if turn.status == 'thinking' else ''
                self._render(turn, force=True)
            elif isinstance(event, ToolCallStart):
                if turn.text.strip():
                    turn.before_tools.append(split_follow_ups(turn.text)[0].strip())
                turn.text, turn.status = '', 'thinking'
                name = event.tool_call_name
                turn.progress = f'Reading more of the page ({name})' if name in READ_TOOL_NAMES else f'Working ({name})'
                self._render(turn, force=True)
            elif isinstance(event, ToolCallResult):
                pass
            elif isinstance(event, RunError):
                turn.status, turn.error = 'error', event.message or 'The assistant could not answer.'
            elif isinstance(event, Custom) and event.name == USAGE_EVENT:
                usage = event.value
            elif isinstance(event, Custom) and event.name == 'glimpse.notice':
                turn.engine_notices.append(str(event.value))
            elif isinstance(event, Custom) and event.name == FOLLOW_UPS_EVENT:
                turn.follow_ups = clean_follow_ups(event.value, page.follow_ups)
                turn.follow_ups_sent = True
            elif isinstance(event, Custom) and event.name == 'glimpse.tool_call':
                turn.tool_calls.append(event.value)
                self._render(turn, force=True)
        if not turn.text.strip() and turn.before_tools:
            # The model stopped after a tool without a final answer: what it wrote is all there is.
            turn.text = turn.before_tools.pop()
        turn.text, written = split_follow_ups(turn.text, page.follow_ups or DEFAULT_FOLLOW_UPS)
        turn.text = strip_actions_note(turn.text)
        if not turn.follow_ups_sent:
            turn.follow_ups = written if page.follow_ups else []
        if turn.status != 'error' and not turn.text.strip():
            log.warning('Glimpse: the engine finished without writing an answer.')
            if turn.actions:
                # Not an error, and no advice to try again: that could run the actions a second time.
                turn.engine_notices.append('The assistant finished without writing an answer.')
            else:
                turn.status, turn.error = 'error', 'The assistant finished without writing an answer. Please try again.'
        self._report_usage(turn, usage)

    async def _stream(self, turn: Turn, messages: list[Message], page: PageContext) -> AsyncIterator[Any]:
        """Iterate the engine, with heartbeats during silence, a timeout, and a clean close on cancel (NFR-2)."""
        stream = self.engine.respond(messages, page).__aiter__()
        # Each event is read in its own task, so that a silence can time out. All of them share one
        # context, so an engine can keep a context variable, or an OpenTelemetry span, across a yield.
        context = contextvars.copy_context()
        loop = asyncio.get_running_loop()

        async def read_next() -> Any:
            try:
                return await stream.__anext__()
            except StopAsyncIteration:
                return _END

        started = time.monotonic()
        pending: asyncio.Task | None = None
        try:
            while True:
                waiting_since = time.monotonic()
                pending = loop.create_task(read_next(), context=context)
                while True:
                    done, _ = await asyncio.wait({pending}, timeout=self.config.heartbeat)
                    if done:
                        break
                    now = time.monotonic()
                    if self._approval is not None:
                        # The user is reading an approval card. That is not the engine being silent.
                        waiting_since = now
                        continue
                    if now - waiting_since > self.config.request_timeout:
                        raise TimeoutError
                    if not turn.text:
                        turn.progress = f'Still working, {int(now - started)}s so far'
                        self._render(turn, force=True)
                item = pending.result()
                pending = None
                if item is _END:
                    return
                yield item
        finally:
            if pending is not None and not pending.done():
                pending.cancel()
                try:
                    await pending
                except (asyncio.CancelledError, Exception):
                    pass
            close = getattr(stream, 'aclose', None)
            if close is not None:
                await loop.create_task(close(), context=context)

    def _render(self, turn: Turn, *, force: bool = False) -> None:
        """Sanitize on the server for every update the browser receives (SEC-3)."""
        now = time.monotonic()
        if not force and now - self._last_render < RENDER_INTERVAL:
            return
        self._last_render = now
        known = {element.id for element in turn.page.elements} if turn.page else set()
        streaming = turn.status in ('reading', 'thinking', 'streaming')
        shown = strip_actions_note(split_follow_ups(turn.text, streaming=streaming)[0], streaming=streaming)
        if turn.status != 'done':
            shown = hide_open_citation(shown, known | turn.gone_ids)
        document = render_safe(shown, known_ids=known, gone_ids=turn.gone_ids,
                               allowed_link_hosts=self.config.allowed_link_hosts)
        turn.blocks = document.blocks
        turn.removed_images, turn.blocked_links = document.removed_images, document.blocked_links
        turn.citations = document.citations
        notices = list(turn.engine_notices)
        if turn.status == 'stopped':
            notices.append('Stopped.')
        if document.removed_images:
            notices.append(f'{document.removed_images} image(s) in this answer were removed for safety.')
        if document.blocked_links:
            notices.append(f'{document.blocked_links} link(s) in this answer were disabled for safety.')
        turn.notices = notices
        # An answer that is still stopping after "New chat", such as one with an approval card open, is not shown again.
        if any(shown_turn is turn for shown_turn in self.turns):
            self.on_turn(turn)

    def _remember(self, turn: Turn) -> None:
        question = turn.question_sent or turn.question
        turn.text = strip_actions_note(split_follow_ups(turn.text)[0])
        # What the assistant did stays in the history even when the answer failed, so the next answer knows.
        done = actions_note(turn.actions)
        if turn.status == 'done' and turn.text:
            self.history += [Message('user', question), Message('assistant', turn.text + done)]
        elif turn.status == 'stopped' and turn.text:
            self.history += [Message('user', question),
                             Message('assistant', turn.text + '\n[stopped by the user]' + done)]
        elif done:
            self.history += [Message('user', question), Message('assistant', f'[No answer: {turn.status}]{done}')]

    async def rate(self, turn_id: Any, rating: Any, comment: Any = '') -> bool:
        """The user rated an answer, or added a comment to a rating. Passes it to on_feedback."""
        hook = self.config.on_feedback
        turn = next((turn for turn in self.turns if turn.id == turn_id), None)
        if hook is None or turn is None or not turn.rateable or rating not in RATINGS or not isinstance(comment, str):
            return False
        redact = self.config.redact or (lambda text: text)
        feedback = Feedback(
            id=f'{self._feedback_key}-{turn.id}', rating=rating, question=turn.question_sent or redact(turn.question),
            answer=turn.text, comment=redact(comment.strip()[:MAX_COMMENT_CHARS]), path=turn.page.url if turn.page else '')
        try:
            result = hook(feedback)
            if inspect.isawaitable(result):
                await result
            turn.feedback_failed = False
        except Exception:
            log.exception('Glimpse on_feedback hook failed')
            turn.feedback_failed = True
        if self._telemetry is not None:
            self._telemetry.feedback(turn, feedback, ok=not turn.feedback_failed)
        if not turn.feedback_failed:
            turn.feedback = feedback
        self.on_turn(turn)
        return not turn.feedback_failed

    # Screenshots (CAP-8). The checks live here, in the function behind both look_at and page.capture(),
    # so neither the model nor a custom engine can get an image of an element the developer did not allow.

    def _screenshots_wanted(self, page: PageContext) -> bool:
        if self.screenshot is None:
            return False
        return self.config.screenshots is not None or any(element.screenshot for element in page.elements)

    def _lookable(self, element: ElementSnapshot) -> bool:
        """Whether an element may be captured, if it is on screen."""
        if element.screenshot is not None:
            return element.screenshot
        mode = self.config.screenshots
        if mode is None or element.kind in NOT_VISUAL_KINDS:
            return False
        if element.needs_image:
            return True
        return mode == 'all' and (element.series is not None or element.kind in ('chart', 'image'))

    def _mark_lookable(self, page: PageContext) -> None:
        for element in page.elements:
            element.can_look = page.screenshot is not None and not element.hidden_reason and self._lookable(element)

    def _accepts_images(self) -> bool:
        if self.config.vision is not None:
            return self.config.vision
        return bool(getattr(self.engine, 'accepts_images', False))

    def _offer_screenshots(self, turn: Turn, page: PageContext) -> None:
        if not self._screenshots_wanted(page):
            return
        page.screenshot = functools.partial(self._capture_image, turn, page)
        self._mark_lookable(page)
        # An outside agent's model is not known here. MCP clients take images, and the agent decides.
        accepts = self._accepts_images() if not turn.agent else self.config.vision is not False
        if accepts and any(element.can_look for element in page.elements):
            page.read_tools = [look_at_tool(page)]

    async def _capture_image(self, turn: Turn, page: PageContext, element_id: str) -> Image:
        element = page.element(element_id)
        if element is None:
            raise ImageError(f'{element_id} is not on this page.')
        if not self._lookable(element):
            raise ImageError(f'{element.id} cannot be shown as an image. The developer has not allowed images of it.')
        if element.hidden_reason:
            hint = (' Open it first with the open_section action, then look again.'
                    if any(tool.name == 'open_section' for tool in page.actions) else
                    ' Tell the user where it is, so they can open it.')
            raise ImageError(f'{element.id} is not on screen ({element.hidden_reason}), so it cannot be captured.{hint}')
        if not turn.agent and len(turn.images) >= self.config.max_screenshots:
            raise ImageError(f'This answer has already looked at {self.config.max_screenshots} image(s), the most '
                             'allowed. Answer from what you have.')
        try:
            image = await self.screenshot(element, self.config.screenshot_size)
        except ImageError:
            raise
        except Exception:
            log.exception('Glimpse could not capture an image of %s', element.id)
            raise ImageError(f'An image of {element.id} could not be captured.') from None
        if self.config.redact_image is not None:
            image = await self._redact_image(image, element)
        turn.images.append({'element_id': element.id, 'label': _source_label(element), 'data_url': image.data_url,
                            'width': image.width, 'height': image.height, 'mime': image.mime,
                            'bytes': len(image.data)})
        if turn.agent:
            # An agent's turn has no end, so keep only its latest images for the inspector.
            del turn.images[:-self.config.max_screenshots]
        self._render(turn, force=True)
        return image

    async def _redact_image(self, image: Image, element: ElementSnapshot) -> Image:
        hook = self.config.redact_image
        try:
            result = await asyncio.to_thread(hook, image.data, element)
            if inspect.isawaitable(result):
                result = await result
        except Exception:
            log.exception('Glimpse redact_image hook failed, so the image is withheld')
            raise ImageError('The image is withheld by the app.') from None
        if result is None:
            raise ImageError('The image is withheld by the app.')
        try:
            return replace(Image.from_bytes(result), note=image.note)
        except ImageError:
            log.exception('Glimpse redact_image returned something that is not a PNG, JPEG or WebP image')
            raise ImageError('The image is withheld by the app.') from None

    # Actions (ACT-2 to ACT-6). The approval step lives here, inside the tool each engine receives,
    # so no engine can call an action without it.

    def resolve_approval(self, approval_id: Any, approved: Any) -> bool:
        """The user's answer on an approval card. Anything but the open card's id is ignored."""
        pending = self._approval
        if pending is None or not isinstance(approval_id, str) or approval_id != pending[0] or pending[1].done():
            return False
        pending[1].set_result(approved is True)
        return True

    def _action_tools(self, turn: Turn, page: PageContext) -> list[Tool]:
        tools = []
        builtins: list[Action] = []
        if self.page_actions is not None:
            try:
                builtins = self.page_actions(page)
            except Exception:
                log.exception('Glimpse could not build the view actions for this page')
        for action in [*self.config.actions, *builtins]:
            try:
                available = action.is_available()
            except Exception:
                log.exception('Glimpse action %s: available() failed, so the action is hidden', action.name)
                available = False
            if available:
                tools.append(Tool(action.name, action.description, action.parameters,
                                  functools.partial(self._run_action, turn, action), level=action.level))
        return tools

    async def _run_action(self, turn: Turn, action: Action, arguments: dict[str, Any]) -> str:
        # The model's arguments are already checked against the schema. A copy is what the user approves
        # and what runs, so nothing can change them in between.
        arguments = copy.deepcopy(arguments)
        action = action.for_call(arguments)
        # Named now, because the action may take the element off the page.
        target = _target_name(action, arguments, turn.page)
        record = functools.partial(self._record, turn, action, arguments, target=target)
        if not turn.agent and len(turn.actions) >= self.config.max_actions_per_answer:
            record('limit', result='Too many actions in one answer.')
            raise ToolInputError(f'This answer has already used its {self.config.max_actions_per_answer} actions. '
                                 'Stop, and tell the user what is left to do.')
        confirmed = False
        if action.confirm:
            outcome = await self._ask_approval(turn, action, arguments, target)
            if outcome != 'approved':
                record(outcome)
                if outcome == 'expired':
                    return 'The user did not approve this action in time, so it did not run.'
                return 'The user declined this action, so it did not run. Do not try it again unless they ask.'
            confirmed = True
        # The page may have changed while the card was open.
        if not self._still_available(action):
            record('unavailable', confirmed)
            raise ToolInputError(f'{action.name} is not available any more, so it did not run.')
        try:
            result = await self._call(action, convert_arguments(action, arguments))
        except ActionError as error:
            record('failed', confirmed, str(error))
            raise ToolInputError(f'The action failed: {error}') from None
        except Exception:
            log.exception('Glimpse action %s failed', action.name)
            record('failed', confirmed, 'An error, logged on the server.')
            raise ToolInputError('The action failed with an error. Tell the user it did not work.') from None
        undo = None
        if isinstance(result, Undoable):
            result, undo = result.result, result.undo
        text = _result_text(result)
        if undo is not None:
            turn.undo[len(turn.actions)] = undo
        record('done', confirmed, text, undoable=undo is not None)
        reread = await self._reread_page(turn)
        # Without this, a model that was told the card comes first can report a finished action as still pending.
        approved = '\n\nThe user approved this action, and it ran.' if confirmed else ''
        return f'{text}{approved}\n\n{reread}'

    def _still_available(self, action: Action) -> bool:
        try:
            return action.is_available()
        except Exception:
            log.exception('Glimpse action %s: available() failed', action.name)
            return False

    async def _ask_approval(self, turn: Turn, action: Action, arguments: dict[str, Any], target: str) -> str:
        """Show the card and wait. Returns approved, declined or expired. Stopping the answer cancels the wait."""
        async with self._approval_lock:
            approval_id = secrets.token_urlsafe(12)
            future: asyncio.Future = asyncio.get_running_loop().create_future()
            self._approval = (approval_id, future)
            labels = self.config.labels
            # A built-in action's own description is written for the model.
            details = labels.get('action_set_control_details') if action.name == 'set_control' else action.description
            shown = _approval_arguments(action, arguments, labels, target)
            turn.approval = {'id': approval_id, 'name': action.name, 'label': action.label, 'description': details,
                             'level': action.level, 'arguments': [list(argument) for argument in shown]}
            previous = turn.progress
            turn.progress = 'Waiting for your approval'
            self._render(turn, force=True)
            trace = telemetry.current()
            span = trace.approval_span() if trace is not None else None
            outcome = 'cancelled'
            try:
                approved = await asyncio.wait_for(future, self.config.approval_timeout)
                outcome = 'approved' if approved else 'declined'
                return outcome
            except TimeoutError:
                outcome = 'expired'
                return outcome
            finally:
                if trace is not None:
                    trace.approval_done(span, outcome)
                self._approval = None
                turn.approval = None
                turn.progress = previous
                self._render(turn, force=True)

    async def _call(self, action: Action, arguments: dict[str, Any]) -> Any:
        async def call() -> Any:
            result = action.function(**arguments)
            if inspect.isawaitable(result):
                result = await result
            return result

        if self.run_in_page is not None:
            return await self.run_in_page(call)
        return await call()

    async def _reread_page(self, turn: Turn) -> str:
        """Read the page again after an action, so the read tools and sources see what the user sees now."""
        page = turn.page
        if page is None:
            return ''
        trace = telemetry.current()
        span = trace.recapture_span() if trace is not None else None
        try:
            fresh = await self.capture()
            if self.config.redact:
                await asyncio.to_thread(_redact_page, fresh, self.config.redact)
        except Exception:
            if trace is not None:
                trace.capture_done(span, None, 'capture_failed')
            log.exception('Glimpse could not read the page again after an action')
            return 'The page could not be read again after this action, so the read tools still show it as before.'
        if trace is not None:
            trace.capture_done(span, fresh)
        changes = changes_text(page.elements, fresh.elements)
        turn.gone_ids |= {element.id for element in page.elements}
        page.elements, page.notes, page.captured_at = fresh.elements, fresh.notes, fresh.captured_at
        self._mark_lookable(page)
        return ('The page was read again after this action. The page state in the question is from before it, '
                'and the read tools now return the page as it is.'
                + (f' Comparing both readings, this is different now and replaces what the page state says:\n{changes}'
                   if changes else ''))

    async def undo(self, turn_id: Any, index: Any, *, by: str = 'user') -> bool:
        """Undo one action, when the user clicks its Undo button. Each action can be undone once.

        :param by: who undid it, "user" or "agent", for the conversation history
        """
        turn = next((turn for turn in self.turns if turn.id == turn_id), None)
        if turn is None or not isinstance(index, int) or index not in turn.undo:
            return False
        undo = turn.undo.pop(index)
        record = turn.actions[index]
        span = self._telemetry.undo_span(turn.id, index, record) if self._telemetry is not None else None

        async def call() -> Any:
            result = undo()
            if inspect.isawaitable(result):
                await result

        try:
            if self.run_in_page is not None:
                await self.run_in_page(call)
            else:
                await call()
        except Exception:
            log.exception('Glimpse could not undo action %s', record.name)
            turn.actions[index] = replace(record, undoable=False)
            turn.engine_notices.append(f'Could not undo: {record.label}.')
            if span is not None:
                self._telemetry.undo_done(span, record, ok=False)
        else:
            if span is not None:
                self._telemetry.undo_done(span, record, ok=True)
            turn.actions[index] = replace(record, status='undone', undoable=False)
            if by == 'user':
                self.history.append(Message('user', f'[The user undid: {record.describe()}]'))
                self.history.append(Message('assistant', '[Noted.]'))
            if self.config.on_action is not None:
                try:
                    self.config.on_action(turn.actions[index])
                except Exception:
                    log.exception('Glimpse on_action hook failed')
        self._render(turn, force=True)
        self._changed()
        return True

    # Outside agents (glimpse[mcp]). An agent works through the same capture, tools, approval cards and Undo
    # as the panel's own assistant. Its work shows in the panel as a turn of its own, so the user sees it.

    def agent_turn(self) -> Turn:
        """The turn that shows the agent's work, started anew once the user has asked something since."""
        if self.turns and self.turns[-1].agent:
            return self.turns[-1]
        turn = Turn(id=self._next_id(), question=AGENT_QUESTION, status='done', progress='', agent=True,
                    labels=self.config.labels)
        self.turns.append(turn)
        self._render(turn, force=True)
        return turn

    async def agent_page(self, *, max_age: float | None = None) -> tuple[Turn, PageContext]:
        """A snapshot for the agent, with its tools, read again unless the last one is under max_age seconds old.

        The page text is fitted to budget=, as for a question, and redact= has run on it.
        """
        turn = self.agent_turn()
        page = turn.page
        if page is not None and max_age is not None and time.time() - page.captured_at <= max_age:
            return turn, page
        page = await self.capture()
        page.actions = self._action_tools(turn, page)
        page.follow_ups = max(self.config.follow_ups, 0)
        self._offer_screenshots(turn, page)
        _, page = await asyncio.to_thread(prepare_request, page, [], '', self.config)
        turn.page = page
        return turn, page

    def agent_span(self, name: str) -> contextlib.AbstractContextManager[None]:
        """Trace one agent tool call, when telemetry is on."""
        return self._telemetry.agent_tool(name) if self._telemetry is not None else contextlib.nullcontext()

    def agent_note(self, turn: Turn, text: str) -> None:
        """Add a line to what the panel shows the agent did. The text comes from Glimpse, never from the agent."""
        lines = [*turn.text.splitlines(), f'- {self.config.labels.say(text)}']
        turn.text = '\n'.join(lines[-AGENT_NOTES:]) + '\n'
        self._render(turn, force=True)
        self._changed()

    async def agent_undo(self) -> str:
        """Undo the agent's latest action that can still be undone."""
        for turn in reversed(self.turns):
            if not turn.agent or not turn.undo:
                continue
            index = max(turn.undo)
            label = turn.actions[index].label
            if await self.undo(turn.id, index, by='agent'):
                return f'Undone: {label}.'
        raise ToolInputError('There is no action of yours left to undo.')

    def _record(self, turn: Turn, action: Action, arguments: dict[str, Any], status: str, confirmed: bool = False,
                result: str = '', *, undoable: bool = False, target: str = '') -> None:
        record = ActionRecord(name=action.name, label=action.label, level=action.level, arguments=arguments,
                              status=status, confirmed=confirmed, result=result[:MAX_RESULT_CHARS], undoable=undoable,
                              target=target)
        turn.actions.append(record)
        trace = telemetry.current()
        if trace is not None:
            trace.action_recorded(turn.id, len(turn.actions) - 1, record)
        self._render(turn, force=True)
        if self.config.on_action is not None:
            try:
                self.config.on_action(record)
            except Exception:
                log.exception('Glimpse on_action hook failed')

    def _report_usage(self, turn: Turn, usage: Usage | None) -> None:
        count = self.config.count_tokens
        if usage is None:
            report = turn.page.report if turn.page else None
            usage = Usage(input_tokens=report.used if report else 0, output_tokens=count(turn.text), estimated=True)
        if self.config.pricing is not None and usage.cost is None:
            usage = replace(usage, cost=self.config.pricing.cost(usage))
        turn.usage = usage
        self.total_tokens += usage.total_tokens
        self.total_cost += usage.cost or 0.0
        if self.config.on_usage is not None:
            try:
                self.config.on_usage(usage)
            except Exception:
                log.exception('Glimpse on_usage hook failed')
