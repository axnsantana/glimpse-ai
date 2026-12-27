"""Claude, through the official anthropic SDK. Needs the anthropic package, an optional extra.

Claude on Vertex AI uses the same SDK's Vertex client, with a Google Cloud project and region
instead of an API key. That needs Google auth: pip install "anthropic[vertex]".
"""

from __future__ import annotations

import importlib.util
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from ..engine import EngineError, Message
from ..events import EngineEvent, StepStarted, TextMessageContent
from ..images import Image
from ..tools import Tool
from .direct import GoogleCloud, RoundResult, ToolCall, google_auth_error, status_error_message

log = logging.getLogger('glimpse')

ADAPTIVE_THINKING_PREFIXES = (
    'claude-fable-5', 'claude-mythos-5', 'claude-opus-5', 'claude-sonnet-5', 'claude-haiku-5',
    'claude-opus-4-6', 'claude-opus-4-7', 'claude-opus-4-8', 'claude-sonnet-4-6',
)
SERVER_FALLBACK_MODELS = ('claude-fable-5-1', 'claude-opus-5-5', 'claude-opus-5', 'claude-sonnet-5-5')
FALLBACK_BETA = 'server-side-fallback-2026-07-01'
MAX_JSON_RETRIES = 2


class AnthropicProvider:
    def __init__(self, model: str, *, api_key: str | None, base_url: str | None, max_output_tokens: int,
                 effort: str, vertex: GoogleCloud | None = None, prompt_cache: str | None = 'instructions') -> None:
        try:
            import anthropic
        except ImportError as error:
            raise EngineError('The Anthropic SDK is not installed on the server. '
                              'Run: pip install anthropic') from error
        self.anthropic = anthropic
        self.model = model
        self.platform = 'vertex' if vertex else 'anthropic'
        # Server-side fallback is a first-party API feature. Vertex AI rejects it, and a proxy may.
        self.fallbacks = vertex is None and base_url is None
        # Vertex AI supports eager tool input streaming. A proxy may reject the field.
        self.eager_tools = base_url is None
        # A proxy may reject cache_control too.
        self.prompt_cache = prompt_cache if base_url is None else None
        self.max_output_tokens = max_output_tokens
        self.effort = effort
        arguments: dict[str, Any] = {}
        if base_url:
            arguments['base_url'] = base_url
        if vertex is not None:
            if importlib.util.find_spec('google.auth') is None:
                raise EngineError('Claude on Vertex AI needs Google auth on the server. '
                                  'Run: pip install "anthropic[vertex]"')
            self.client = anthropic.AsyncAnthropicVertex(project_id=vertex.project, region=vertex.location, **arguments)
            return
        if api_key:
            arguments['api_key'] = api_key
        self.client = anthropic.AsyncAnthropic(**arguments)

    def conversation(self, system: str, messages: list[Message], tools: list[Tool]) -> _AnthropicConversation:
        return _AnthropicConversation(self, system, messages, tools)

    async def aclose(self) -> None:
        await self.client.close()


class _AnthropicConversation:
    def __init__(self, provider: AnthropicProvider, system: str, messages: list[Message], tools: list[Tool]) -> None:
        self.provider = provider
        self.system = system
        # Earlier answers go back as text only. Thinking blocks are replayed only inside the
        # tool loop of one question, where the prefix they are bound to does not change. So
        # trimming old history and moving the page state between turns stay legal.
        self.messages: list[dict[str, Any]] = [{'role': m.role, 'content': m.content} for m in messages]
        self.tools = tools
        self._assistant_content: list[Any] = []

    def _parameters(self, use_tools: bool) -> dict[str, Any]:
        provider = self.provider
        parameters: dict[str, Any] = {
            'model': provider.model,
            'max_tokens': provider.max_output_tokens,
            'system': self.system,
            'messages': self.messages,
        }
        if provider.prompt_cache and self.system:
            # The tools come before the system prompt in the request, so this one mark stores both. Claude ignores
            # the mark when they are shorter than the model's minimum, and then charges nothing extra.
            parameters['system'] = [{'type': 'text', 'text': self.system, **_cache_mark()}]
        if provider.prompt_cache == 'conversation':
            # Marks the last block, so each tool round reads what the one before it stored.
            parameters['messages'] = _marked(self.messages)
        if self.tools:
            parameters['tools'] = [self._tool(tool) for tool in self.tools]
            # Once the transcript holds tool calls the tools must stay listed, so the last
            # round switches them off with tool_choice rather than removing them.
            parameters['tool_choice'] = {'type': 'auto' if use_tools else 'none'}
        if provider.model.startswith(ADAPTIVE_THINKING_PREFIXES):
            parameters['thinking'] = {'type': 'adaptive'}
            parameters['output_config'] = {'effort': provider.effort}
        if provider.fallbacks and provider.model in SERVER_FALLBACK_MODELS:
            parameters['betas'] = [FALLBACK_BETA]
            parameters['fallbacks'] = 'default'
        return parameters

    def _tool(self, tool: Tool) -> dict[str, Any]:
        definition = {'name': tool.name, 'description': tool.description, 'input_schema': tool.parameters}
        # A proxy may reject this field, so only send it to Anthropic's API and Vertex AI.
        if self.provider.eager_tools:
            definition['eager_input_streaming'] = True
        return definition

    async def next_round(self, *, use_tools: bool) -> AsyncIterator[EngineEvent | RoundResult]:
        provider = self.provider
        anthropic = provider.anthropic
        parameters = self._parameters(use_tools)
        json_retries = 0
        pause_input = pause_output = cache_read = cache_write = 0
        while True:
            try:
                messages_api = provider.client.beta.messages if 'betas' in parameters else provider.client.messages
                async with messages_api.stream(**parameters) as stream:
                    async for event in stream:
                        if event.type == 'text':
                            yield TextMessageContent(event.text)
                        elif event.type == 'content_block_start' and event.content_block.type == 'thinking':
                            yield StepStarted('Thinking')
                    message = await stream.get_final_message()
            except ValueError:
                # JSON the SDK could not parse at all, so there is no tool_use block to answer.
                json_retries += 1
                if json_retries > MAX_JSON_RETRIES:
                    raise EngineError('The model sent an invalid tool call. Please try again.') from None
                continue
            except anthropic.AuthenticationError as error:
                what = 'Google Cloud credentials' if provider.platform == 'vertex' else 'API key'
                raise EngineError(f'The model provider rejected the {what} configured on the server.') from error
            except anthropic.PermissionDeniedError as error:
                log.error('%s refused access to model %r: %s', provider.platform, provider.model, error)
                raise EngineError('The model provider refused access with the credentials configured on the '
                                  'server.') from error
            except anthropic.RateLimitError as error:
                log.warning('Anthropic rate limit (429): %s', error)
                raise EngineError(status_error_message(429, f'{error} {getattr(error, "body", "")}')) from error
            except anthropic.NotFoundError as error:
                log.error('Anthropic rejected model %r: %s', provider.model, error)
                raise EngineError('The model configured on the server was not found.') from error
            except anthropic.APIStatusError as error:
                log.error('Anthropic API error %s: %s', error.status_code, error)
                raise EngineError(status_error_message(error.status_code, str(error))) from error
            except anthropic.APIConnectionError as error:
                log.error('Could not reach Anthropic: %s', error)
                raise EngineError('The server could not reach the model provider.') from error
            except TypeError as error:
                if 'authentication' in str(error).lower() or 'api_key' in str(error).lower():
                    raise EngineError('No API key is configured on the server. Set ANTHROPIC_API_KEY.') from error
                raise
            except Exception as error:
                # The Vertex client loads Google credentials on the first request.
                if (safe := google_auth_error(error)) is not None:
                    raise safe from error
                raise

            attempts = _attempts(message.usage)
            cache_read += _sum(attempts, 'cache_read_input_tokens')
            cache_write += _sum(attempts, 'cache_creation_input_tokens')
            pause_input += sum(_sum(attempts, name) for name in INPUT_FIELDS)
            pause_output += message.usage.output_tokens or 0
            if message.stop_reason != 'pause_turn':
                break
            self.messages.append({'role': 'assistant', 'content': _echoable(message.content)})
            parameters = self._parameters(use_tools)

        result = RoundResult(stop_reason=message.stop_reason or '', input_tokens=pause_input,
                             output_tokens=pause_output, cache_read_tokens=cache_read, cache_write_tokens=cache_write)
        calls = [block for block in message.content if block.type == 'tool_use']
        if message.stop_reason == 'refusal':
            result.notice = 'The model declined to answer this question.'
            yield result
            return
        if message.stop_reason == 'max_tokens':
            # A cut-off tool input can parse as a valid partial object, so it must not run.
            result.notice = 'This answer was cut off because it reached the output limit.'
            yield result
            return
        if calls:
            self._assistant_content = _echoable(message.content)
            result.tool_calls = [ToolCall(block.id, block.name, block.input, json.dumps(block.input, default=str))
                                 for block in calls]
        yield result

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None:
        # All results go back in one user message, together with the unchanged assistant turn.
        self.messages.append({'role': 'assistant', 'content': self._assistant_content})
        self.messages.append({'role': 'user', 'content': [
            {'type': 'tool_result', 'tool_use_id': call_id, 'content': content, **({'is_error': True} if error else {})}
            for call_id, content, error in results
        ]})

    def add_tool_images(self, images: dict[str, tuple[Image, ...]]) -> None:
        """Images go inside the tool result that returned them, after its text, as Claude reads screenshots."""
        for block in self.messages[-1]['content']:
            if block.get('type') == 'tool_result' and block['tool_use_id'] in images:
                block['content'] = [{'type': 'text', 'text': block['content']}, *(
                    {'type': 'image', 'source': {'type': 'base64', 'media_type': image.mime, 'data': image.base64}}
                    for image in images[block['tool_use_id']])]


def _echoable(content: list[Any]) -> list[Any]:
    """Drop what the API says not to echo after a mid-output fallback.

    Before the last fallback block only text goes back. Everything after it echoes as is.
    """
    boundary = max((index for index, block in enumerate(content) if block.type == 'fallback'), default=-1)
    return [block for index, block in enumerate(content) if index > boundary or block.type == 'text']


INPUT_FIELDS = ('input_tokens', 'cache_read_input_tokens', 'cache_creation_input_tokens')
"""Claude reports the three apart: input_tokens leaves out what was read from or stored in the cache."""


def _cache_mark() -> dict[str, Any]:
    """Claude keeps the text up to this block for 5 minutes, counted again from each use."""
    return {'cache_control': {'type': 'ephemeral'}}


def _marked(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same messages, with a cache mark on the last block. The originals stay unmarked for the next round."""
    *before, last = messages
    content = last['content']
    if isinstance(content, str):
        blocks = [{'type': 'text', 'text': content, **_cache_mark()}]
    elif isinstance(content[-1], dict):
        blocks = [*content[:-1], {**content[-1], **_cache_mark()}]
    else:
        return messages  # A paused answer of the model's own, which goes back unchanged.
    return [*before, {**last, 'content': blocks}]


def _attempts(usage: Any) -> list[Any]:
    """The usage of every attempt. With a fallback, top-level usage covers only the attempt that finished."""
    return list(getattr(usage, 'iterations', None) or [usage])


def _sum(attempts: list[Any], name: str) -> int:
    return sum(getattr(attempt, name, 0) or 0 for attempt in attempts)
