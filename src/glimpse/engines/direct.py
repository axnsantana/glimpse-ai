"""The direct engine: one model, no agent framework (ENG-3).

Provider SDKs are optional extras, imported only when used (NFR-1). The engine owns the
read-only tool loop and the budget for tool results. Each provider module owns its wire
format and transcript.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .. import telemetry
from ..engine import EngineError, Message
from ..events import (
    Custom,
    EngineEvent,
    StepStarted,
    TextMessageContent,
    ToolCallEnd,
    ToolCallResult,
    ToolCallStart,
    Usage,
    usage_event,
)
from ..images import Image, ToolResult, image_tokens
from ..page import PageContext
from ..prompt import default_system_prompt, tool_result_block, user_turn
from ..tokens import estimate_tokens, truncate_to_tokens
from ..tools import Tool, ToolInputError

log = logging.getLogger('glimpse')

DEFAULT_ANTHROPIC_MODEL = 'claude-opus-5-5'
DEFAULT_OPENAI_MODEL = 'gpt-5'
DEFAULT_GEMINI_MODEL = 'gemini-flash-latest'
DEFAULT_VERTEX_LOCATION = 'global'
OLLAMA_BASE_URL = 'http://localhost:11434/v1'

PROMPT_CACHES = ('instructions', 'conversation', None)
PROVIDERS = ('anthropic', 'openai', 'ollama', 'gemini', 'vertex')
NO_MODEL_MESSAGE = ('No model is configured. Set ANTHROPIC_API_KEY or OPENAI_API_KEY on the server, '
                    'or pass model= to glimpse.attach().')

MAX_TOOL_RESULT_TOKENS = 4000
MIN_TOKENS_FOR_TOOLS = 200
TOOLS_OFF_NOTE = ('\n\n[No more tool calls are possible for this question. Answer the user now, in text, from what you have. '
                  'If something is missing, say what.]')


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Any
    """Parsed arguments, or None if the model sent JSON that could not be parsed."""
    raw: str = ''


@dataclass
class RoundResult:
    """The end of one model call."""

    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = ''
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    notice: str = ''


class Conversation(Protocol):
    """One question's exchange with a provider, across tool rounds."""

    def next_round(self, *, use_tools: bool) -> AsyncIterator[EngineEvent | RoundResult]: ...

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None: ...

    # Optional. A conversation that can send images to its model has this too, and is called right after
    # add_tool_results with the images each tool call returned, by call ID, in call order:
    # def add_tool_images(self, images: dict[str, tuple[Image, ...]]) -> None: ...


class Provider(Protocol):
    def conversation(self, system: str, messages: list[Message], tools: list[Tool]) -> Conversation: ...

    async def aclose(self) -> None: ...


OPENAI_VISION_PREFIXES = ('gpt-4o', 'chatgpt-4o', 'gpt-4.1', 'gpt-5', 'gpt-6', 'o3', 'o4')


def image_family(model: str | None, base_url: str | None = None) -> str:
    """Which image token rule a model follows, "claude", "gemini" or "openai", or "" if it may not take images.

    Local and other OpenAI-compatible models are unknown, so they say "" and the developer turns images on with
    vision=True on attach().
    """
    if not model:
        return ''
    name, model_name = parse_model(model)
    if name == 'anthropic' or (name == 'vertex' and model_name.startswith('claude')):
        return '' if model_name.startswith(('claude-2', 'claude-instant')) else 'claude'
    if name in ('gemini', 'vertex'):
        return 'gemini'
    if name == 'ollama' or base_url:
        return ''
    return 'openai' if model_name.startswith(OPENAI_VISION_PREFIXES) else ''


def parse_model(model: str) -> tuple[str, str]:
    """Split "provider:model". Without a prefix, the provider is inferred from the name."""
    if ':' in model:
        provider, name = model.split(':', 1)
        if provider in PROVIDERS:
            return provider, name
    if model.startswith('claude'):
        return 'anthropic', model
    if model.startswith('gemini'):
        return 'gemini', model
    return 'openai', model


CONTEXT_WINDOWS: tuple[tuple[str, int], ...] = (
    # Checked 2026-12-19 against each provider's model pages. The first matching pattern wins.
    (r'claude-(opus|sonnet)-4(-[0-5])?(-\d{8})?$', 200_000),
    (r'claude-(haiku-4|3)', 200_000),
    (r'claude-', 1_000_000),
    (r'gemini-(1\.5|[2-9])|gemini-.*latest', 1_048_576),
    (r'gpt-(6|4\.1)', 1_000_000),
    (r'gpt-5', 400_000),
    (r'gpt-4o|o[1-4]', 128_000),
)
"""Patterns over the model name, without its provider prefix, and their context windows in tokens.
Claude Opus and Sonnet 4.6 and later, and the Claude 5 family, have 1M; earlier Claude 4 models and
Haiku 4.5 have 200K."""


def context_window(model: str | None) -> int | None:
    """The context window of a known model, in tokens, or None when Glimpse does not know it."""
    if not model:
        return None
    _provider, name = parse_model(model)
    for pattern, size in CONTEXT_WINDOWS:
        if re.match(pattern, name):
            return size
    return None


@dataclass(frozen=True)
class GoogleCloud:
    """Where Vertex AI calls go. Credentials come from Application Default Credentials, not a key."""

    project: str
    location: str


def google_cloud(project: str | None = None, location: str | None = None) -> GoogleCloud:
    """Resolve the Vertex AI project and location from arguments, then from the environment."""
    project = (project or os.environ.get('GOOGLE_CLOUD_PROJECT') or os.environ.get('ANTHROPIC_VERTEX_PROJECT_ID')
               or os.environ.get('GCLOUD_PROJECT'))
    if not project:
        raise EngineError('No Google Cloud project is configured on the server. '
                          'Set GOOGLE_CLOUD_PROJECT, or pass project= to glimpse.attach().')
    location = (location or os.environ.get('GOOGLE_CLOUD_LOCATION') or os.environ.get('CLOUD_ML_REGION')
                or DEFAULT_VERTEX_LOCATION)
    return GoogleCloud(project, location)


GOOGLE_CREDENTIALS_MESSAGE = ('The server has no usable Google Cloud credentials. Run '
                              '"gcloud auth application-default login", or set GOOGLE_APPLICATION_CREDENTIALS.')


def google_auth_error(error: BaseException) -> EngineError | None:
    """A safe message for a missing or broken Google credential, wherever in the chain it was raised."""
    current: BaseException | None = error
    while current is not None:
        module = type(current).__module__
        if module.startswith('google.auth') or 'Could not resolve API token' in str(current):
            return EngineError(GOOGLE_CREDENTIALS_MESSAGE)
        current = current.__cause__ or current.__context__
    return None


RATE_LIMIT_MESSAGE = 'The model provider is rate limiting this app. Please try again shortly.'
USAGE_LIMIT_MESSAGE = "The model's usage limit has been reached. Please try again later."
BUSY_MESSAGE = 'The model is busy right now. Please try again in a moment.'
PROVIDER_PROBLEM_MESSAGE = 'The model provider had a temporary problem. Please try again in a moment.'
# 503 and Anthropic's 529 mean overloaded; 500, 502 and 504 are usually just as passing.
BUSY_STATUSES = frozenset({503, 529})
TEMPORARY_STATUSES = frozenset({500, 502, 504})
# Words a provider uses when a 429 is a quota that will not come back in a minute: Gemini names
# the quota (GenerateRequestsPerDay...), OpenAI says insufficient_quota when credit has run out.
USAGE_LIMIT_MARKERS = ('perday', 'per day', 'daily', 'insufficient_quota')


def status_error_message(code: int | None, detail: str = '') -> str:
    """The message the panel shows for a provider's HTTP status, the same for every provider.

    The status code and the provider's own words stay in the server log. ``detail`` is only read,
    to tell a daily quota from a short rate limit, and never shown.
    """
    if code == 429:
        lowered = detail.lower()
        if any(marker in lowered for marker in USAGE_LIMIT_MARKERS):
            return USAGE_LIMIT_MESSAGE
        return RATE_LIMIT_MESSAGE
    if code in BUSY_STATUSES:
        return BUSY_MESSAGE
    if code in TEMPORARY_STATUSES:
        return PROVIDER_PROBLEM_MESSAGE
    return f'The model provider returned an error ({code}).'


def make_provider(
    model: str | None,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    project: str | None = None,
    location: str | None = None,
    max_output_tokens: int = 16000,
    effort: str = 'medium',
    prompt_cache: str | None = 'instructions',
) -> Provider:
    """Build the provider client for one answer. Raises EngineError with a message for the end user."""
    if not model:
        raise EngineError(NO_MODEL_MESSAGE)
    name, model_name = parse_model(model)
    if name == 'anthropic' or (name == 'vertex' and model_name.startswith('claude')):
        from ._anthropic import AnthropicProvider

        cloud = google_cloud(project, location) if name == 'vertex' else None
        return AnthropicProvider(model_name, api_key=api_key, base_url=base_url, max_output_tokens=max_output_tokens,
                                 effort=effort, vertex=cloud, prompt_cache=prompt_cache)
    if name in ('gemini', 'vertex'):
        from ._google import GeminiProvider

        cloud = google_cloud(project, location) if name == 'vertex' else None
        return GeminiProvider(model_name, api_key=api_key, base_url=base_url, max_output_tokens=max_output_tokens,
                              effort=effort, vertex=cloud)
    from ._openai import OpenAIProvider

    base_url = base_url or (OLLAMA_BASE_URL if name == 'ollama' else None)
    api_key = api_key or ('ollama' if name == 'ollama' else None)
    return OpenAIProvider(model_name, api_key=api_key, base_url=base_url, max_output_tokens=max_output_tokens)


def tool_schemas_text(page: PageContext) -> str:
    schemas = [{'name': tool.name, 'description': tool.description, 'parameters': tool.parameters}
               for tool in page.tools]
    return json.dumps(schemas)


class DirectEngine:
    """Answers with a single model, reading more of the page through tools when it needs to.

    :param model: "provider:model", for example "anthropic:claude-opus-5-5", "vertex:claude-opus-5-5",
        "vertex:gemini-flash-latest", "gemini:gemini-flash-latest", "openai:gpt-5" or "ollama:llama3.2"
    :param api_key: a key for the provider, instead of its environment variable. Not used by vertex:
    :param project: the Google Cloud project for vertex: models, instead of GOOGLE_CLOUD_PROJECT
    :param location: the Vertex AI location, instead of GOOGLE_CLOUD_LOCATION. Default "global"
    :param context_window: the model's context window in tokens, for budget="model", when Glimpse does not know
        the model, such as a local one
    :param prompt_cache: what Claude keeps for 5 minutes, to read again at a lower price. "instructions" (the default)
        is the system prompt and the tools. "conversation" adds the page and the conversation, which costs less when
        questions need tool rounds and more when they do not. None turns it off. Other providers ignore it
    """

    def __init__(
        self,
        model: str | None = None,
        *,
        system_prompt: str | Callable[[PageContext], str] | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        project: str | None = None,
        location: str | None = None,
        max_output_tokens: int = 16000,
        max_tool_rounds: int = 4,
        effort: str = 'medium',
        provider: Provider | None = None,
        context_window: int | None = None,
        prompt_cache: str | None = 'instructions',
    ) -> None:
        if prompt_cache not in PROMPT_CACHES:
            raise ValueError(f'prompt_cache must be one of {PROMPT_CACHES}, got {prompt_cache!r}.')
        self.prompt_cache = prompt_cache
        self.model = model
        self._context_window = context_window
        self.system_prompt = system_prompt
        self.api_key = api_key
        self.base_url = base_url
        self.project = project
        self.location = location
        self.max_output_tokens = max_output_tokens
        self.max_tool_rounds = max_tool_rounds
        self.effort = effort
        self._provider = provider

    @property
    def image_family(self) -> str:
        """The image token rule of this engine's model, or "" if it may not take images."""
        return image_family(self.model, self.base_url)

    @property
    def accepts_images(self) -> bool:
        """Whether the look_at tool can be offered. attach(vision=...) overrides it."""
        return bool(self.image_family)

    @property
    def context_window(self) -> int | None:
        """The model's context window in tokens, for budget="model". None when Glimpse does not know the model."""
        if self._context_window is not None:
            return self._context_window
        if self._provider is not None:
            return None
        from . import detect_model

        return context_window(self.model or detect_model())

    def system_for(self, page: PageContext) -> str:
        """The system prompt this engine sends for a page."""
        if callable(self.system_prompt):
            return self.system_prompt(page)
        return default_system_prompt(page) if self.system_prompt is None else self.system_prompt

    def overhead_text(self, page: PageContext) -> str:
        """What this engine adds to each request, so the budget can count it."""
        return self.system_for(page) + tool_schemas_text(page)

    def _make_provider(self) -> Provider:
        return make_provider(self.model, api_key=self.api_key, base_url=self.base_url, project=self.project,
                             location=self.location, max_output_tokens=self.max_output_tokens, effort=self.effort,
                             prompt_cache=self.prompt_cache)

    async def respond(self, messages: list[Message], page: PageContext) -> AsyncIterator[EngineEvent]:
        # The page goes in the final user message only, so history stays small and the
        # system prompt holds no untrusted text.
        sent = [*messages[:-1], Message('user', user_turn(page, messages[-1].content))]
        async for event in self.run(self.system_for(page), sent, page):
            yield event

    async def run(self, system: str, sent: list[Message], page: PageContext, *,
                  trace_parent: Any = None) -> AsyncIterator[EngineEvent]:
        """Answer messages that are already shaped, with the page's tools. The council engine uses this for each role.

        :param trace_parent: the telemetry span to nest model and tool spans under. Default: the question's root span
        """
        # One engine serves every session, so each answer gets its own client and closes it.
        provider = self._provider or self._make_provider()
        try:
            async for event in tool_loop(provider, system, sent, page, max_tool_rounds=self.max_tool_rounds,
                                         model=self.model or '', trace_parent=trace_parent,
                                         max_output_tokens=self.max_output_tokens, effort=self.effort,
                                         image_family=self.image_family or 'claude'):
                yield event
        finally:
            if self._provider is None:
                await provider.aclose()


async def tool_loop(provider: Provider, system: str, sent: list[Message], page: PageContext, *,
                    max_tool_rounds: int, model: str, trace_parent: Any = None, max_output_tokens: int = 0,
                    effort: str = '', image_family: str = 'claude') -> AsyncIterator[EngineEvent]:
    """Call the model, run the tools it asks for, and repeat, within the round limit and the budget.

    Actions among the tools ask the user themselves when their level requires it. Images that a tool
    returns go to the model only if the provider's conversation can send them, and count toward the budget.
    """
    tools = page.tools
    by_name = {tool.name: tool for tool in tools}
    conversation = provider.conversation(system, sent, tools)
    send_images = getattr(conversation, 'add_tool_images', None)
    trace = telemetry.current()

    remaining = page.report.remaining or 0
    input_tokens = output_tokens = cache_read = cache_write = 0
    for round_number in range(max_tool_rounds + 1):
        use_tools = round_number < max_tool_rounds and remaining > MIN_TOKENS_FOR_TOOLS
        result = RoundResult()
        wrote = False
        if trace is None:
            async for event in conversation.next_round(use_tools=use_tools):
                if isinstance(event, RoundResult):
                    result = event
                else:
                    wrote = wrote or isinstance(event, TextMessageContent | str)
                    yield event
        else:
            call = trace.model_span(model, parent=trace_parent, max_tokens=max_output_tokens, effort=effort)
            first_chunk: float | None = None
            text: list[str] = []
            error_type = 'cancelled'
            try:
                async for event in conversation.next_round(use_tools=use_tools):
                    if isinstance(event, RoundResult):
                        result = event
                        continue
                    if isinstance(event, TextMessageContent | str):
                        first_chunk = first_chunk or time.monotonic()
                        text.append(event if isinstance(event, str) else event.delta)
                        wrote = True
                    yield event
                error_type = ''
            except Exception as error:
                error_type = type(error).__qualname__
                raise
            finally:
                trace.model_done(call, input_tokens=result.input_tokens, output_tokens=result.output_tokens,
                                 cache_read=result.cache_read_tokens, cache_write=result.cache_write_tokens,
                                 stop_reason=result.stop_reason, first_chunk=first_chunk, text=''.join(text),
                                 error_type=error_type)
        input_tokens += result.input_tokens
        output_tokens += result.output_tokens
        cache_read += result.cache_read_tokens
        cache_write += result.cache_write_tokens
        if result.notice:
            yield Custom('glimpse.notice', result.notice)
        # Some local models ignore tool_choice. A round without tools is the last round regardless.
        if not result.tool_calls or not use_tools:
            if not wrote and round_number and not use_tools:
                setting = 'max_tool_rounds=' if round_number == max_tool_rounds else 'budget='
                log.warning('Glimpse: the model wrote no answer after its tools were turned off by %s. A higher value '
                            'gives it more room.', setting)
            break

        outcomes: list[tuple[str, str, bool]] = []
        images: dict[str, tuple[Image, ...]] = {}
        for call in result.tool_calls:
            yield ToolCallStart(call.id, call.name)
            if trace is None:
                output, is_error = await run_tool(by_name, call)
            else:
                tool = by_name.get(call.name)
                span = trace.tool_span(call.name, call.id, tool.description if tool else '', parent=trace_parent)
                with trace.active(span):
                    output, is_error = await run_tool(by_name, call)
            content, returned = (output.text, output.images) if isinstance(output, ToolResult) else (output, ())
            untruncated = content
            content = truncate_to_tokens(content, min(MAX_TOOL_RESULT_TOKENS, max(remaining, 0)), estimate_tokens,
                                         '\n[result truncated to fit the budget]')
            remaining -= estimate_tokens(content)
            if returned:
                cost = sum(image_tokens(image.width, image.height, image_family) for image in returned)
                if send_images is None:
                    content += '\n[The image could not be sent, because this model connection does not take images.]'
                elif cost > remaining:
                    content += '\n[The image was left out, because it did not fit in the remaining budget.]'
                else:
                    images[call.id] = returned
                    remaining -= cost
            if trace is not None:
                trace.tool_done(span, arguments=call.arguments, result=content, is_error=is_error,
                                truncated=content != untruncated, images=len(images.get(call.id, ())))
            outcomes.append((call.id, tool_result_block(content), is_error))
            yield ToolCallEnd(call.id)
            yield ToolCallResult(call.id, content)
            yield tool_call_record(call.name, call.arguments, is_error)
        yield StepStarted('Thinking')
        if round_number + 1 == max_tool_rounds or remaining <= MIN_TOKENS_FOR_TOOLS:
            # Some models end the round with no text when they still want a tool, so tell them it is their last.
            call_id, content, is_error = outcomes[-1]
            outcomes[-1] = (call_id, content + TOOLS_OFF_NOTE, is_error)
        conversation.add_tool_results(outcomes)
        if images and send_images is not None:
            send_images(images)
    yield usage_event(Usage(input_tokens=input_tokens, output_tokens=output_tokens, model=model,
                            cache_read_tokens=cache_read, cache_write_tokens=cache_write))


def tool_call_record(name: str, arguments: Any, is_error: bool) -> Custom:
    """What the inspector and the source chips show for one tool call (UI-7)."""
    element_id = arguments.get('element_id', '') if isinstance(arguments, dict) else ''
    return Custom('glimpse.tool_call', {'name': name, 'element_id': element_id,
                                        'arguments': json.dumps(arguments, default=str),
                                        'error': 'yes' if is_error else ''})


async def run_tool(tools: dict[str, Tool], call: ToolCall) -> tuple[str | ToolResult, bool]:
    tool = tools.get(call.name)
    if tool is None:
        return f'Unknown tool: {call.name}', True
    if call.arguments is None:
        return json.dumps({'INVALID_JSON': call.raw}), True
    try:
        # Read tools run in a worker thread, as tables can be large. Actions run on the event loop.
        return await tool.run(call.arguments), False
    except ToolInputError as error:
        return str(error), True
