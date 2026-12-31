"""attach(): one call that gives a page, or a whole app, its assistant (DEV-1, DEV-3)."""

from __future__ import annotations

import fnmatch
import logging
import os
from collections.abc import Callable, Collection, Mapping
from typing import Any

from nicegui import app, ui
from nicegui.client import Client
from nicegui.element import Element

from ...actions import Action, ActionRecord
from ...builder import check_budget, resolve_budget
from ...config import GlimpseConfig, Pricing
from ...engines import resolve_engine
from ...events import Usage
from ...feedback import Feedback
from ...followups import DEFAULT_FOLLOW_UPS
from ...history import FileHistory, HistoryStore, SavedHistory
from ...labels import Labels
from ...page import PageContext
from ...serialize import Serializer, text_serializer
from ...telemetry import resolve_telemetry
from ...tokens import estimate_tokens
from . import _compat
from .panel import GlimpsePanel
from .scratch_pad import scratch_pad as mark_scratch_pad

log = logging.getLogger('glimpse')

DEFAULT_KEPT_TURNS = 20
"""Questions keep_history=True keeps across a reload."""


def attach(
    *,
    engine: Any = 'auto',
    model: str | None = None,
    project: str | None = None,
    location: str | None = None,
    context: str | Callable[[], str] = '',
    system_prompt: Any = None,
    budget: int | str | None = 16000,
    visibility: str = 'visible',
    read_inactive_sections: bool = True,
    exclude_fields: Collection[Any] = (),
    redact: Callable[[str], str] | None = None,
    serializer: Serializer = text_serializer,
    count_tokens: Callable[[str], int] = estimate_tokens,
    on_usage: Callable[[Usage], Any] | None = None,
    on_feedback: Callable[[Feedback], Any] | None = None,
    pricing: Pricing | dict[str, float] | None = None,
    max_session_tokens: int | None = None,
    max_session_cost: float | None = None,
    allowed_link_hosts: Collection[str] = (),
    probe: bool = True,
    probe_timeout: float = 1.0,
    request_timeout: float = 300.0,
    keep_history: bool | int = False,
    history: str | os.PathLike[str] | HistoryStore | None = None,
    user: str | Callable[[], str | int | None] | None = None,
    keep_days: float | None = None,
    telemetry: Any = None,
    title: str = 'Assistant',
    labels: Mapping[str, str] | Callable[[], Mapping[str, str]] | None = None,
    suggestions: Collection[str] = (),
    follow_ups: bool | int = True,
    width: int = 400,
    resizable: bool = True,
    push: bool = True,
    open: bool = False,
    inspector: bool | str = True,
    skip_paths: Collection[str] = (),
    actions: Collection[Action] = (),
    view_actions: bool | Collection[str] = False,
    max_actions_per_answer: int = 5,
    approval_timeout: float = 300.0,
    on_action: Callable[[ActionRecord], Any] | None = None,
    scratch_pad: Any = None,
    screenshots: bool | str = False,
    max_screenshots: int = 2,
    screenshot_size: int = 1024,
    redact_image: Callable[..., Any] | None = None,
    vision: bool | None = None,
    mcp: bool | str = False,
    mcp_path: str = '/_glimpse/mcp',
    mcp_allow_remote: bool = False,
) -> GlimpsePanel | None:
    """Add the assistant panel to this page, or to every page.

    Inside a page function it applies to that page. At module level it applies to every
    page of the app. All arguments are optional, and all data stays on the server unless
    the chosen engine sends it to its model.

    :param engine: "auto" (a model if credentials are found, otherwise the offline demo), "direct", "council"
        (an actor, a critic and a mediator), "adk" or "langgraph" (a Google ADK or LangGraph agent built from model),
        "offline", your own ADK or LangGraph agent, an object with respond(messages, page), or a function
        (messages, page) yielding text.
        None, with mcp=, has no assistant of its own: the panel only connects outside agents and shows their work
    :param model: "provider:model", for example "anthropic:claude-opus-5-5", "vertex:claude-opus-5-5",
        "vertex:gemini-flash-latest", "gemini:gemini-flash-latest", "openai:gpt-5" or "ollama:llama3.2"
    :param project: the Google Cloud project for vertex: models. Default: GOOGLE_CLOUD_PROJECT
    :param location: the Vertex AI location for vertex: models. Default: GOOGLE_CLOUD_LOCATION, then "global"
    :param context: extra facts for the assistant, or a function returning them. End users can extract this text
    :param system_prompt: replaces the built-in system prompt exactly (a string, or a function of the page)
    :param budget: the most input tokens one request may use, estimated unless count_tokens is exact. "model"
        uses the model's context window, less its output tokens. None sends the whole page and conversation
    :param visibility: "visible" reads what is on screen, and inactive tabs, slides and expansions. "reachable"
        also reads other steps, and closed dialogs, menus and drawers
    :param read_inactive_sections: read the content of inactive tabs, carousel slides and collapsed expansions, with
        any filters the user left on them, marked as not on screen. False sends only a summary of each. "reachable"
        always reads them
    :param exclude_fields: column or input names to withhold, as strings or compiled regular expressions
    :param redact: runs on every string before it can leave the process
    :param serializer: turns a snapshot into model input
    :param count_tokens: a token counter to use instead of the built-in estimate
    :param on_usage: called with a Usage after each answer
    :param on_feedback: show thumbs up and down under each answer, and call this with a glimpse.Feedback when the user
        presses one or adds a comment. It can be async. Without it, there are no thumbs
    :param pricing: USD per million tokens, {"input": ..., "output": ...}, to compute cost. Add "cache_read" and
        "cache_write" for the model's own prompt caching prices
    :param max_session_tokens: stop answering once a session has used this many tokens
    :param max_session_cost: stop answering once a session has cost this much, which needs pricing
    :param allowed_link_hosts: hosts that may appear as clickable links in answers
    :param probe: read browser-only state such as grid filters and chart zoom
    :param probe_timeout: seconds to wait for the browser
    :param request_timeout: seconds of silence before an answer is given up on
    :param keep_history: keep the conversation when the user reloads the page or comes back to it in the same
        browser tab. True keeps the last 20 questions, or pass a number. Kept in server memory for that tab only
        (app.storage.tab), and never when NiceGUI keeps tab storage in Redis. Sources from before a reload are
        shown but no longer open
    :param history: save conversations, so that users can reopen them after a restart and from any device. A folder,
        a bucket such as "gs://my-bucket/glimpse" (needs pip install "glimpse-ai[gcs]"), a glimpse.FileHistory, or
        your own store. Adds a History button to the panel. Off by default, as answers hold page data. Needs user=
    :param user: with history=, a function returning the id of the signed-in user, read when the page is built, such
        as lambda: app.storage.user.get("username"). None or "" saves nothing. Users see only their own conversations
    :param keep_days: delete saved conversations this many days after their last answer. Default: keep them
    :param telemetry: True traces each question with OpenTelemetry, recording no page text, prompts or answers.
        Pass glimpse.Telemetry(content="redacted") to record what the model saw. Default: GLIMPSE_TELEMETRY.
        Needs pip install "glimpse-ai[otel]", and a TracerProvider that your app configures
    :param title: panel title
    :param labels: other words for the panel's own texts, such as {'new_chat': 'Nuevo chat'}, or a function returning
        them for the current user, read when the page is built. Any you leave out stay in English. The names are in
        docs/labels.md. It does not change the language of the answers
    :param suggestions: starter questions for an empty conversation
    :param follow_ups: show up to 3 questions the user might ask next under the latest answer, as buttons that ask
        them. The model writes them at the end of its answer, so they cost no extra request. Pass a number for more
        or fewer, or False for none. With your own system_prompt, add glimpse.follow_up_rules() to it to get them
    :param width: starting panel width in pixels
    :param resizable: let the user drag the panel's left edge to change its width. The browser remembers the width,
        and a double-click on the edge goes back to width
    :param push: make room for the panel instead of covering the page
    :param open: start with the panel open
    :param inspector: show "What the assistant saw". "full" also shows the system prompt and developer context
    :param skip_paths: glob patterns of pages to leave out when attached at module level
    :param actions: functions decorated with @glimpse.action that the assistant may call to change the page.
        None by default, which keeps the assistant read-only. See docs/actions.md
    :param view_actions: let the assistant filter and sort tables, zoom charts, show or hide series and open
        sections when the user asks. These only change what the user sees, so they run without asking and offer
        Undo. It can also change dropdowns, switches, sliders and dates, which asks the user first unless you mark
        the control with glimpse.describe(element, control="allow"). True offers all of them, or name some, such as
        ["filter_table", "zoom_chart"]
    :param max_actions_per_answer: the most actions one answer may call
    :param approval_timeout: seconds an approval card waits for the user. No answer counts as no
    :param on_action: called with an ActionRecord after each action the assistant calls, for an audit log
    :param scratch_pad: an empty element, such as a card, where the assistant puts charts, tables and text when the
        user asks for one. The values are computed from the page, not by the model. For an attach() at module level,
        mark the area on each page with glimpse.scratch_pad(element) instead. See docs/scratch-pad.md
    :param screenshots: let the assistant look at an image of an element when its data cannot be read as text.
        Off by default. "unreadable" (or True) covers maps, 3D scenes, pictures and other widgets with no readable
        data, and charts that make no sense as text, such as Sankey diagrams. "all" also covers charts it can read.
        Images go to the same provider as the text. See docs/screenshots.md
    :param max_screenshots: the most images one answer may look at
    :param screenshot_size: the longest edge of an image in pixels, from 256 to 2048
    :param redact_image: runs on each image before it is sent, (bytes, ElementSnapshot) -> bytes, or None to withhold
        it. Use it to blur faces, for example
    :param vision: whether the model takes images. Default: known for Claude, Gemini and OpenAI's GPT-4o and later.
        Set True for a local vision model, or False to never offer images
    :param mcp: let an outside agent, such as Claude Code, use the page through MCP. True needs the user to press
        "Connect an agent" in the panel, which pairs their browser with a token. "dev" needs no token and serves the
        tab used most recently, on this computer only. Needs pip install "glimpse-ai[mcp]". See docs/mcp.md
    :param mcp_path: where the MCP endpoint is served, on the app's own server
    :param mcp_allow_remote: serve agents on other computers too. Put your own authentication in front of the app
    :return: the panel, or None when attached at module level
    """
    if isinstance(pricing, dict):
        pricing = Pricing(**pricing)
    mcp_mode = {False: None, True: 'token', 'dev': 'dev'}.get(mcp, 'invalid') if isinstance(mcp, (bool, str)) else 'invalid'
    if mcp_mode == 'invalid':
        raise ValueError(f'mcp must be False, True or "dev", got {mcp!r}.')
    chat = engine is not None
    if isinstance(follow_ups, bool):
        follow_up_count = DEFAULT_FOLLOW_UPS if follow_ups else 0
    elif isinstance(follow_ups, int) and 0 <= follow_ups <= 10:
        follow_up_count = follow_ups
    else:
        raise ValueError(f'follow_ups must be True, False or a number from 0 to 10, got {follow_ups!r}.')
    if not chat and mcp_mode is None:
        raise ValueError('engine=None leaves the panel with no assistant. Pass mcp=True to connect outside agents, '
                         'or choose an engine.')
    config = GlimpseConfig(
        context=context, budget=budget, visibility=visibility, read_inactive_sections=read_inactive_sections,
        exclude_fields=tuple(exclude_fields), redact=redact,
        serializer=serializer, count_tokens=count_tokens, on_usage=on_usage, on_feedback=on_feedback, pricing=pricing,
        max_session_tokens=max_session_tokens, max_session_cost=max_session_cost,
        allowed_link_hosts=tuple(allowed_link_hosts), probe=probe, probe_timeout=probe_timeout,
        request_timeout=request_timeout, telemetry=resolve_telemetry(telemetry), actions=tuple(actions),
        view_actions=view_actions if isinstance(view_actions, bool) else tuple(view_actions),
        max_actions_per_answer=max_actions_per_answer,
        approval_timeout=approval_timeout, on_action=on_action,
        screenshots='unreadable' if screenshots is True else (screenshots or None),
        max_screenshots=max_screenshots, screenshot_size=screenshot_size, redact_image=redact_image, vision=vision,
        mcp=mcp_mode, follow_ups=follow_up_count,
    )
    resolved = resolve_engine(engine if chat else 'offline', model=model, system_prompt=system_prompt, project=project,
                              location=location)
    if (actions or view_actions or scratch_pad is not None) and type(resolved).__name__ == 'CouncilEngine':
        log.warning('Glimpse: the council engine only reads in this version, so the actions and the scratch pad '
                    'are not offered to it.')
    config = resolve_budget(config, resolved)
    overhead = getattr(resolved, 'overhead_text', None)
    if overhead is not None:
        check_budget(config.budget, overhead(PageContext()), count_tokens, getattr(resolved, 'reserved_tokens', 0))
    if isinstance(keep_history, bool):
        kept = DEFAULT_KEPT_TURNS if keep_history else 0
    elif isinstance(keep_history, int) and keep_history >= 0:
        kept = keep_history
    else:
        raise ValueError(f'keep_history must be True, False or a number of questions, got {keep_history!r}.')
    saved_history = _saved_history(history, user, keep_days, chat)
    if labels is not None and not callable(labels):
        Labels(labels)  # Raises here, not on a user's visit, when a name is unknown.
    if scratch_pad is not None:
        if not isinstance(scratch_pad, Element):
            raise TypeError('scratch_pad= takes an element of this page, such as a ui.card(). At module level, mark the area '
                            'on each page with glimpse.scratch_pad(element).')
        mark_scratch_pad(scratch_pad)
    # Last, because it changes the app: an attach() refused above must not leave a server behind.
    agents = None
    if mcp_mode is not None:
        from .mcp import setup

        agents = setup(mcp_mode, mcp_path, mcp_allow_remote)
    options = {'title': title, 'labels': labels, 'suggestions': tuple(suggestions),
               'width': width, 'resizable': resizable, 'push': push,
               'open': open,
               'inspector': inspector, 'agents': agents, 'chat': chat,
               'keep_history': kept, 'history': saved_history, 'user': user}

    def add_panel(client: Client) -> GlimpsePanel:
        with client.layout:
            return GlimpsePanel(client, resolved, config, **options)

    if _compat.has_slot_context():
        client = ui.context.client
        _remove_existing(client)
        return add_panel(client)

    def on_connect(client: Client) -> None:
        if any(fnmatch.fnmatch(client.page.path, pattern) for pattern in skip_paths):
            return
        # This also runs on a reconnect, and a page may already have called attach() itself.
        if any(isinstance(element, GlimpsePanel) for element in client.elements.values()):
            return
        add_panel(client)

    app.on_connect(on_connect)
    return None


def _saved_history(history: Any, user: Any, keep_days: float | None, chat: bool) -> SavedHistory | None:
    if history is None:
        if user is not None or keep_days is not None:
            raise ValueError('user= and keep_days= only work with history=, which says where to save conversations.')
        return None
    if user is None:
        raise ValueError('history= needs user=, a function returning the id of the signed-in user, so that nobody sees '
                         "another user's conversations. For an app with one user, pass a fixed text such as user='me'.")
    if not chat:
        raise ValueError('history= saves conversations with the assistant, and engine=None has none.')
    if keep_days is not None and keep_days <= 0:
        raise ValueError(f'keep_days must be more than 0, got {keep_days!r}.')
    store = FileHistory(history) if isinstance(history, (str, os.PathLike)) else history
    missing = [name for name in ('list', 'load', 'save', 'delete', *(['delete_older'] if keep_days else []))
               if not callable(getattr(store, name, None))]
    if missing:
        raise TypeError(f'history= has no {", ".join(missing)}. See glimpse.HistoryStore.')
    return SavedHistory(store, keep_days)


def _remove_existing(client: Client) -> None:
    for element in list(client.elements.values()):
        if isinstance(element, GlimpsePanel):
            element.delete()
