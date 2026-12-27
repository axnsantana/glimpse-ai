"""Opt-in OpenTelemetry traces and metrics for each question (OBS-1).

Turned on with ``attach(telemetry=True)``, a ``Telemetry`` object, or ``GLIMPSE_TELEMETRY=1``.
Glimpse only uses the OpenTelemetry API. The app configures providers and exporters, so the
same spans reach any backend: Jaeger, Grafana Tempo, Cloud Trace, Langfuse, Logfire, Datadog.

One question is one trace, rooted at an ``invoke_agent`` span. Names follow the OpenTelemetry
GenAI semantic conventions, which are still at Development status, and every name lives in the
``_semconv`` block below, so a rename upstream is a change in one place.

Privacy: by default spans hold counts, sizes, names, ids, statuses and timings, never page text,
questions, prompts, tool results or answers. ``content='redacted'`` adds what the model saw, after
``redact=`` and ``exclude_fields=``, except the system prompt and developer context, which only
``content='full'`` adds.

Telemetry never fails an answer. Every failure inside it is logged and ignored.

Engines run as async generators, and Glimpse reads each event in its own task. A span made current
inside a generator would leak into the next event's task, so spans below are started with an
explicit parent and made current only around awaits that never yield, such as a tool call.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import sys
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .engine import Message
    from .feedback import Feedback
    from .page import PageContext
    from .session import Turn

log = logging.getLogger('glimpse')

CONTENT_LEVELS = ('none', 'redacted', 'full')
INSTALL_MESSAGE = 'telemetry= needs OpenTelemetry. Install it with: pip install "glimpse-ai[otel]"'
TRUNCATED = '…[truncated]'

# _semconv: OpenTelemetry GenAI semantic conventions, Development status, December 2026.
OPERATION = 'gen_ai.operation.name'
PROVIDER = 'gen_ai.provider.name'
AGENT_NAME = 'gen_ai.agent.name'
AGENT_ROOT = 'gen_ai.agent.invocation.root'
CONVERSATION_ID = 'gen_ai.conversation.id'
REQUEST_MODEL = 'gen_ai.request.model'
REQUEST_MAX_TOKENS = 'gen_ai.request.max_tokens'
REQUEST_REASONING = 'gen_ai.request.reasoning.level'
REQUEST_STREAM = 'gen_ai.request.stream'
FINISH_REASONS = 'gen_ai.response.finish_reasons'
TIME_TO_FIRST_CHUNK = 'gen_ai.response.time_to_first_chunk'
INPUT_TOKENS = 'gen_ai.usage.input_tokens'
OUTPUT_TOKENS = 'gen_ai.usage.output_tokens'
CACHE_READ_TOKENS = 'gen_ai.usage.cache_read.input_tokens'
CACHE_WRITE_TOKENS = 'gen_ai.usage.cache_creation.input_tokens'
TOOL_NAME = 'gen_ai.tool.name'
TOOL_TYPE = 'gen_ai.tool.type'
TOOL_DESCRIPTION = 'gen_ai.tool.description'
TOOL_CALL_ID = 'gen_ai.tool.call.id'
TOOL_ARGUMENTS = 'gen_ai.tool.call.arguments'
TOOL_RESULT = 'gen_ai.tool.call.result'
INPUT_MESSAGES = 'gen_ai.input.messages'
OUTPUT_MESSAGES = 'gen_ai.output.messages'
SYSTEM_INSTRUCTIONS = 'gen_ai.system_instructions'
TOKEN_MODALITY = 'gen_ai.token.modality'
ERROR_TYPE = 'error.type'
EVALUATION_EVENT = 'gen_ai.evaluation.result'
EVALUATION_NAME = 'gen_ai.evaluation.name'
EVALUATION_LABEL = 'gen_ai.evaluation.score.label'
EVALUATION_SCORE = 'gen_ai.evaluation.score.value'
EVALUATION_EXPLANATION = 'gen_ai.evaluation.explanation'

METRIC_INFERENCE_DURATION = 'gen_ai.client.inference.duration'
METRIC_TIME_TO_FIRST_CHUNK = 'gen_ai.client.inference.time_to_first_chunk'
METRIC_INPUT_TOKENS = 'gen_ai.client.inference.usage.input_tokens'
METRIC_OUTPUT_TOKENS = 'gen_ai.client.inference.usage.output_tokens'
METRIC_AGENT_DURATION = 'gen_ai.invoke_agent.duration'
METRIC_AGENT_INFERENCE_CALLS = 'gen_ai.invoke_agent.inference_calls'
METRIC_AGENT_TOOL_CALLS = 'gen_ai.invoke_agent.tool_calls'
METRIC_LIMIT_REACHED = 'glimpse.session.limit_reached'
METRIC_COST = 'glimpse.cost'
METRIC_ACTIONS = 'glimpse.actions'
METRIC_FEEDBACK = 'glimpse.feedback'

# The official instrumentations that make Glimpse's own model spans redundant, by provider SDK.
_INSTRUMENTORS = (
    ('anthropic', 'opentelemetry.instrumentation.anthropic', 'AnthropicInstrumentor'),
    ('openai', 'opentelemetry.instrumentation.openai_v2', 'OpenAIInstrumentor'),
    ('google', 'opentelemetry.instrumentation.google_genai', 'GoogleGenAiSdkInstrumentor'),
)


@dataclass(frozen=True)
class Telemetry:
    """How Glimpse traces questions. Pass it as ``attach(telemetry=...)``.

    :param content: "none" (default) records no text from the page, the user or the model. "redacted" adds the
        question, the page state, tool calls and the answer, after redact= and exclude_fields=. "full" also adds
        the system prompt and the developer context
    :param max_content_chars: the longest text kept in one attribute, so that backends do not drop it
    :param tracer_provider: default: the app's global provider
    :param meter_provider: default: the app's global provider. False turns metrics off
    :param model_spans: "auto" skips Glimpse's own model-call spans when the official OpenTelemetry instrumentation
        of the provider SDK is active, to avoid two spans per call. True or False force it
    :param attributes: extra attributes for each question's root span, or a function returning them, such as a
        hashed user id. Glimpse adds no user identity itself
    :param agent_name: the gen_ai.agent.name of the root span
    """

    content: str = 'none'
    max_content_chars: int = 8000
    tracer_provider: Any = None
    meter_provider: Any = None
    model_spans: bool | str = 'auto'
    attributes: Mapping[str, Any] | Callable[[], Mapping[str, Any]] | None = None
    agent_name: str = 'glimpse'

    def __post_init__(self) -> None:
        if self.content not in CONTENT_LEVELS:
            raise ValueError(f'content must be one of {CONTENT_LEVELS}, got {self.content!r}.')
        if self.model_spans not in ('auto', True, False):
            raise ValueError(f"model_spans must be 'auto', True or False, got {self.model_spans!r}.")
        if self.max_content_chars < 100:
            raise ValueError(f'max_content_chars must be at least 100, got {self.max_content_chars}.')


def _truthy(value: str | None) -> bool:
    return (value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def resolve_telemetry(value: Any) -> Telemetry | None:
    """Turn attach()'s telemetry= into settings. None defers to GLIMPSE_TELEMETRY, and False wins over it."""
    if _truthy(os.environ.get('OTEL_SDK_DISABLED')) or value is False:
        return None
    if value is None:
        if not _truthy(os.environ.get('GLIMPSE_TELEMETRY')):
            return None
        value = True
    if value is True:
        value = Telemetry(content=(os.environ.get('GLIMPSE_TELEMETRY_CONTENT') or 'none').strip().lower())
    if not isinstance(value, Telemetry):
        raise TypeError(f'telemetry must be True, False or a glimpse.Telemetry, got {value!r}.')
    try:
        import opentelemetry.trace  # noqa: F401
    except ImportError as error:
        raise ImportError(INSTALL_MESSAGE) from error
    return value


_CURRENT: contextvars.ContextVar[TurnTrace | None] = contextvars.ContextVar('glimpse_turn_trace', default=None)


def current() -> TurnTrace | None:
    """The trace of the question being answered, if telemetry is on. Engines read it once, when they start."""
    return _CURRENT.get()


def provider_name(model: str) -> tuple[str, str, str]:
    """The gen_ai.provider.name, the model name and the provider SDK for a "provider:model" string."""
    from .engines.direct import parse_model

    provider, name = parse_model(model)
    if provider == 'vertex':
        return 'gcp.vertex_ai', name, 'anthropic' if name.startswith('claude') else 'google'
    if provider == 'gemini':
        return 'gcp.gemini', name, 'google'
    if provider == 'anthropic':
        return 'anthropic', name, 'anthropic'
    return provider, name, 'openai'


def _sdk_instrumented(sdk: str) -> bool:
    for name, module_name, class_name in _INSTRUMENTORS:
        module = sys.modules.get(module_name) if name == sdk else None
        if module is not None:
            try:
                return bool(getattr(module, class_name)().is_instrumented_by_opentelemetry)
            except Exception:
                return False
    return False


class _Metrics:
    def __init__(self, meter_provider: Any) -> None:
        from opentelemetry import metrics

        from . import __version__

        meter = metrics.get_meter('glimpse', __version__, meter_provider=meter_provider)
        self.inference_duration = meter.create_histogram(METRIC_INFERENCE_DURATION, unit='s',
                                                         description='GenAI client inference operation duration.')
        self.time_to_first_chunk = meter.create_histogram(METRIC_TIME_TO_FIRST_CHUNK, unit='s',
                                                          description='Time to the first chunk of a streamed answer.')
        self.input_tokens = meter.create_counter(METRIC_INPUT_TOKENS, unit='{token}', description='Input tokens used.')
        self.output_tokens = meter.create_counter(METRIC_OUTPUT_TOKENS, unit='{token}', description='Output tokens used.')
        self.agent_duration = meter.create_histogram(METRIC_AGENT_DURATION, unit='s',
                                                     description='Time to answer one question.')
        self.agent_inference_calls = meter.create_histogram(METRIC_AGENT_INFERENCE_CALLS, unit='{inference_call}',
                                                            description='Model calls made to answer one question.')
        self.agent_tool_calls = meter.create_histogram(METRIC_AGENT_TOOL_CALLS, unit='{tool_call}',
                                                       description='Tool calls made to answer one question.')
        self.limit_reached = meter.create_counter(METRIC_LIMIT_REACHED, unit='{question}',
                                                  description='Questions refused because a session limit was reached.')
        self.cost = meter.create_counter(METRIC_COST, unit='USD', description='Cost of answers, from pricing=.')
        self.actions = meter.create_counter(METRIC_ACTIONS, unit='{action}',
                                            description='Actions the assistant called, by level and outcome.')
        self.feedback = meter.create_counter(METRIC_FEEDBACK, unit='{rating}',
                                             description='Ratings of answers by users, up or down.')


class SessionTelemetry:
    """Telemetry for one conversation. Holds the tracer, the instruments and the conversation id."""

    def __init__(self, settings: Telemetry, *, engine: Any = None) -> None:
        from opentelemetry import trace

        from . import __version__

        self.settings = settings
        self.tracer = trace.get_tracer('glimpse', __version__, tracer_provider=settings.tracer_provider)
        self.conversation_id = uuid.uuid4().hex
        self.engine_name = _engine_name(engine)
        self.model = str(getattr(engine, 'model', None) or '')
        self._action_spans: dict[tuple[int, int], Any] = {}
        """Span contexts of actions that can still be undone, so the undo span can link to them."""
        self.metrics: _Metrics | None = None
        if settings.meter_provider is not False:
            try:
                self.metrics = _Metrics(settings.meter_provider)
            except Exception:
                log.exception('Glimpse could not create its metrics')

    def limit_reached(self) -> None:
        if self.metrics is not None:
            _safe(self.metrics.limit_reached.add, 1, {AGENT_NAME: self.settings.agent_name})

    def count_action(self, level: str, status: str) -> None:
        if self.metrics is not None:
            _safe(self.metrics.actions.add, 1, {AGENT_NAME: self.settings.agent_name, 'glimpse.action.level': level,
                                                'glimpse.action.status': status})

    def undo_span(self, turn_id: int, index: int, record: Any) -> Any:
        """A span for the user undoing an action, after its question's trace ended, linked to the action's span."""
        from opentelemetry import trace

        context = self._action_spans.pop((turn_id, index), None)
        links = [trace.Link(context)] if context is not None else None
        attributes = {AGENT_NAME: self.settings.agent_name, CONVERSATION_ID: self.conversation_id,
                      TOOL_NAME: record.name, 'glimpse.action.level': record.level}
        span = _safe(self.tracer.start_span, 'glimpse.action.undo', links=links, attributes=attributes)
        return span if span is not None else trace.INVALID_SPAN

    def undo_done(self, span: Any, record: Any, ok: bool) -> None:
        if ok:
            self.count_action(record.level, 'undone')
        else:
            _safe(span.set_attribute, ERROR_TYPE, 'undo_failed')
            _safe(span.set_status, self._status_error())
        _safe(span.end)

    def feedback(self, turn: Turn, feedback: Feedback, *, ok: bool) -> None:
        """Record a rating in the trace of the answer it is about, which has ended by now.

        :param ok: False when the app's on_feedback failed. The user then sees that it was not saved, so it is not counted
        """
        from opentelemetry import trace

        attributes: dict[str, Any] = {EVALUATION_NAME: 'user_feedback', EVALUATION_LABEL: feedback.rating,
                                      EVALUATION_SCORE: 1.0 if feedback.rating == 'up' else 0.0}
        if self.settings.content != 'none' and feedback.comment:
            attributes[EVALUATION_EXPLANATION] = feedback.comment[:self.settings.max_content_chars]
        parent = trace.set_span_in_context(trace.NonRecordingSpan(turn.trace_context)) if turn.trace_context else None
        span = _safe(self.tracer.start_span, 'glimpse.feedback', context=parent, attributes={
            AGENT_NAME: self.settings.agent_name, CONVERSATION_ID: self.conversation_id,
            'glimpse.feedback.id': feedback.id, 'glimpse.feedback.has_comment': bool(feedback.comment), **attributes})
        if span is None:
            return
        _safe(span.add_event, EVALUATION_EVENT, attributes)
        if not ok:
            _safe(span.set_attribute, ERROR_TYPE, 'feedback_failed')
            _safe(span.set_status, self._status_error())
        _safe(span.end)
        # A comment on the same rating is not another rating.
        if ok and self.metrics is not None and (turn.feedback is None or turn.feedback.rating != feedback.rating):
            _safe(self.metrics.feedback.add, 1, {AGENT_NAME: self.settings.agent_name, EVALUATION_LABEL: feedback.rating})

    @contextmanager
    def agent_tool(self, name: str) -> Iterator[None]:
        """A span for one tool call from an outside agent through glimpse[mcp]. It holds no arguments or results."""
        from opentelemetry import trace

        attributes = {OPERATION: 'execute_tool', TOOL_NAME: name, TOOL_TYPE: 'function', AGENT_NAME: self.settings.agent_name,
                      CONVERSATION_ID: self.conversation_id, 'glimpse.mcp': True}
        span = _safe(self.tracer.start_span, f'execute_tool {name}', attributes=attributes) or trace.INVALID_SPAN
        try:
            with trace.use_span(span, end_on_exit=False):
                yield
        except BaseException as error:
            _safe(span.set_attribute, ERROR_TYPE, type(error).__qualname__)
            _safe(span.set_status, self._status_error())
            raise
        finally:
            _safe(span.end)

    def _status_error(self) -> Any:
        from opentelemetry import trace

        return trace.Status(trace.StatusCode.ERROR)

    @contextmanager
    def turn(self) -> Iterator[TurnTrace | None]:
        """Trace one question. Its root span is current for everything the answer runs."""
        from opentelemetry import context, trace

        try:
            turn_trace = TurnTrace(self)
            token = context.attach(trace.set_span_in_context(turn_trace.root))
            var_token = _CURRENT.set(turn_trace)
        except Exception:
            log.exception('Glimpse telemetry failed to start a trace')
            yield None
            return
        try:
            yield turn_trace
        finally:
            _CURRENT.reset(var_token)
            context.detach(token)
            turn_trace.close()


def _engine_name(engine: Any) -> str:
    names = {'DirectEngine': 'direct', 'CouncilEngine': 'council', 'AdkEngine': 'adk',
             'LangGraphEngine': 'langgraph', 'OfflineEngine': 'offline'}
    return names.get(type(engine).__name__, 'custom')


def _cache_attributes(read: int, write: int) -> dict[str, int]:
    """Both are part of the input tokens. Left out when no prompt cache was used."""
    return {CACHE_READ_TOKENS: read, CACHE_WRITE_TOKENS: write} if read or write else {}


def _safe(function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return function(*args, **kwargs)
    except Exception:
        log.exception('Glimpse telemetry failed')
        return None


@dataclass
class ModelCall:
    """One model call being timed. span is None when the provider's own instrumentation reports it."""

    span: Any
    started: float
    labels: dict[str, Any]


class TurnTrace:
    """The spans of one question. Every method is safe to call: a failure is logged, never raised."""

    def __init__(self, session: SessionTelemetry) -> None:
        from opentelemetry import trace

        self.session = session
        self.settings = session.settings
        self.content = self.settings.content
        self._trace = trace
        self.started = time.monotonic()
        self.inference_calls = 0
        self.tool_calls = 0
        self.error_type = ''
        self._closed = False
        attributes: dict[str, Any] = {
            OPERATION: 'invoke_agent',
            AGENT_NAME: self.settings.agent_name,
            AGENT_ROOT: True,
            CONVERSATION_ID: session.conversation_id,
            'glimpse.engine': session.engine_name,
        }
        if session.model:
            attributes[REQUEST_MODEL] = session.model
        extra = self.settings.attributes
        try:
            attributes.update((extra() if callable(extra) else extra) or {})
        except Exception:
            log.exception('Glimpse telemetry attributes= failed')
        self.root = session.tracer.start_span(f'invoke_agent {self.settings.agent_name}', attributes=attributes)

    # Spans

    def start(self, name: str, attributes: Mapping[str, Any] | None = None, *, parent: Any = None,
              client: bool = False) -> Any:
        """Start a span under parent (default: the root). It is not made current."""
        trace = self._trace
        kind = trace.SpanKind.CLIENT if client else trace.SpanKind.INTERNAL
        context = trace.set_span_in_context(parent if parent is not None else self.root)
        span = _safe(self.session.tracer.start_span, name, context=context, kind=kind, attributes=attributes)
        return span if span is not None else trace.INVALID_SPAN

    @contextmanager
    def active(self, span: Any) -> Iterator[None]:
        """Make span current around code that does not yield, so libraries it calls nest under it."""
        with self._trace.use_span(span, end_on_exit=False, record_exception=False, set_status_on_exception=False):
            yield

    def end(self, span: Any, error_type: str = '') -> None:
        if error_type:
            _safe(span.set_attribute, ERROR_TYPE, error_type)
            _safe(span.set_status, self._trace.Status(self._trace.StatusCode.ERROR))
        _safe(span.end)

    def text(self, value: str) -> str:
        limit = self.settings.max_content_chars
        return value if len(value) <= limit else value[:limit] + TRUNCATED

    def json(self, value: Any) -> str:
        # The conventions describe structured values, but OpenTelemetry Python attributes hold only
        # primitives, so they are sent as JSON, as the upstream GenAI instrumentations do.
        return json.dumps(value, ensure_ascii=False, default=str)

    # The pipeline

    def request_built(self, messages: list[Message], page: PageContext, system: str = '') -> None:
        """Record the budget fit on the root, and the model input when content capture is on."""
        report = page.report
        _safe(self.root.set_attributes, {
            # No limit attribute when the request had no budget (budget=None).
            **({'glimpse.budget.limit': report.budget} if report.budget is not None else {}),
            'glimpse.budget.used': report.used,
            'glimpse.budget.page_tokens': report.page_tokens,
            'glimpse.budget.history_tokens': report.history_tokens,
            'glimpse.detail_level': report.detail_level,
            'glimpse.history.dropped_messages': report.dropped_messages,
            'glimpse.page.truncated': report.truncated_page,
            'glimpse.page.elements': len(page.elements),
        })
        if self.content == 'none':
            return
        from .prompt import escape_fences

        parts = []
        if self.content == 'full' and page.developer_context:
            parts.append(f'<developer_context>\n{escape_fences(page.developer_context)}\n</developer_context>')
        parts.append(f'<page_state>\n{escape_fences(page.rendered)}\n</page_state>')
        parts.append(f'The user asks: {messages[-1].content}')
        conversation = [*messages[:-1], type(messages[-1])('user', '\n\n'.join(parts))]
        attributes = {INPUT_MESSAGES: self.json([
            {'role': message.role, 'parts': [{'type': 'text', 'content': self.text(message.content)}]}
            for message in conversation])}
        if self.content == 'full' and system:
            attributes[SYSTEM_INSTRUCTIONS] = self.json([{'type': 'text', 'content': self.text(system)}])
        _safe(self.root.set_attributes, attributes)

    def capture_span(self) -> Any:
        return self.start('glimpse.capture')

    def capture_done(self, span: Any, page: PageContext | None, error_type: str = '') -> None:
        if page is not None:
            _safe(span.set_attributes, {'glimpse.page.elements': len(page.elements),
                                        'glimpse.page.notes': len(page.notes)})
        self.end(span, error_type)

    # Model calls and tools, from the direct engine's tool loop

    def model_span(self, model: str, *, parent: Any = None, max_tokens: int = 0, effort: str = '') -> ModelCall:
        """Start timing one model call, with a span unless model spans are off for this provider."""
        try:
            provider, name, sdk = provider_name(model) if model else ('', '', '')
        except Exception:
            provider, name, sdk = '', model, ''
        labels: dict[str, Any] = {OPERATION: 'chat', AGENT_NAME: self.settings.agent_name}
        if provider:
            labels[PROVIDER] = provider
        if name:
            labels[REQUEST_MODEL] = name
        setting = self.settings.model_spans
        if setting is False or (setting == 'auto' and sdk and _sdk_instrumented(sdk)):
            # The provider's own instrumentation reports this call, spans and metrics both.
            return ModelCall(None, time.monotonic(), labels)
        attributes = {key: value for key, value in labels.items() if key != AGENT_NAME}
        attributes[REQUEST_STREAM] = True
        if max_tokens:
            attributes[REQUEST_MAX_TOKENS] = max_tokens
        if effort:
            attributes[REQUEST_REASONING] = effort
        span = self.start(f'chat {name}'.strip(), attributes, parent=parent, client=True)
        return ModelCall(span, time.monotonic(), labels)

    def model_done(self, call: ModelCall, *, input_tokens: int = 0, output_tokens: int = 0, stop_reason: str = '',
                   first_chunk: float | None = None, text: str = '', error_type: str = '', cache_read: int = 0,
                   cache_write: int = 0) -> None:
        self.inference_calls += 1
        if call.span is None:
            return
        attributes: dict[str, Any] = {INPUT_TOKENS: input_tokens, OUTPUT_TOKENS: output_tokens,
                                      **_cache_attributes(cache_read, cache_write)}
        if stop_reason:
            attributes[FINISH_REASONS] = [stop_reason]
        if first_chunk is not None:
            attributes[TIME_TO_FIRST_CHUNK] = first_chunk - call.started
        if self.content != 'none' and text:
            attributes[OUTPUT_MESSAGES] = self.json([{'role': 'assistant', 'finish_reason': stop_reason or 'stop',
                                                      'parts': [{'type': 'text', 'content': self.text(text)}]}])
        _safe(call.span.set_attributes, attributes)
        metrics = self.session.metrics
        if metrics is not None:
            labels = {**call.labels, ERROR_TYPE: error_type} if error_type else call.labels
            _safe(metrics.inference_duration.record, time.monotonic() - call.started, labels)
            if first_chunk is not None:
                _safe(metrics.time_to_first_chunk.record, first_chunk - call.started, labels)
            token_labels = {**labels, TOKEN_MODALITY: 'text'}
            _safe(metrics.input_tokens.add, input_tokens, token_labels)
            _safe(metrics.output_tokens.add, output_tokens, token_labels)
        self.end(call.span, error_type)

    def tool_span(self, name: str, call_id: str, description: str = '', *, parent: Any = None) -> Any:
        attributes = {OPERATION: 'execute_tool', TOOL_NAME: name, TOOL_TYPE: 'function'}
        if call_id:
            attributes[TOOL_CALL_ID] = call_id
        if description:
            attributes[TOOL_DESCRIPTION] = description
        return self.start(f'execute_tool {name}', attributes, parent=parent)

    def tool_done(self, span: Any, *, arguments: Any, result: str, is_error: bool, truncated: bool,
                  images: int = 0) -> None:
        self.tool_calls += 1
        attributes: dict[str, Any] = {'glimpse.tool.truncated': truncated}
        if images:
            # Only the count. Image bytes never go to traces, whatever the content setting.
            attributes['glimpse.tool.images'] = images
        element_id = arguments.get('element_id') if isinstance(arguments, dict) else None
        if isinstance(element_id, str) and element_id:
            attributes['glimpse.tool.element_id'] = element_id
        if self.content != 'none':
            attributes[TOOL_ARGUMENTS] = self.text(self.json(arguments))
            attributes[TOOL_RESULT] = self.text(result)
        _safe(span.set_attributes, attributes)
        self.end(span, 'tool_error' if is_error else '')

    # Page actions, from the session's action gate. They run inside the tool call's span.

    def _current(self) -> Any:
        return self._trace.get_current_span()

    def approval_span(self) -> Any:
        """A span for the time the approval card waits, so it can be told apart from the assistant's own time."""
        return self.start('glimpse.await_approval', parent=self._current())

    def approval_done(self, span: Any, outcome: str) -> None:
        _safe(span.set_attribute, 'glimpse.action.approval', outcome)
        self.end(span)

    def recapture_span(self) -> Any:
        return self.start('glimpse.capture', {'glimpse.capture.after_action': True}, parent=self._current())

    def action_recorded(self, turn_id: int, index: int, record: Any) -> None:
        """Describe an action on its tool span, and count it."""
        span = self._current()
        _safe(span.set_attributes, {
            'glimpse.action.level': record.level,
            'glimpse.action.status': record.status,
            'glimpse.action.confirmed': record.confirmed,
            'glimpse.action.undoable': record.undoable,
        })
        if record.undoable:
            context = _safe(span.get_span_context)
            if context is not None and context.is_valid:
                self.session._action_spans[(turn_id, index)] = context
        self.session.count_action(record.level, record.status)

    # The council

    def role_span(self, role: str, model: str) -> Any:
        attributes = {OPERATION: 'invoke_agent', AGENT_NAME: role}
        if model:
            attributes[REQUEST_MODEL] = model
        return self.start(f'invoke_agent {role}', attributes)

    def set_root(self, key: str, value: Any) -> None:
        _safe(self.root.set_attribute, key, value)

    def event(self, name: str, attributes: Mapping[str, Any] | None = None) -> None:
        _safe(self.root.add_event, name, attributes)

    # The end of the question

    def finish(self, turn: Turn) -> None:
        """Record the outcome on the root span. close() ends it."""
        turn.trace_context = _safe(self.root.get_span_context)
        attributes: dict[str, Any] = {
            'glimpse.turn.status': turn.status,
            'glimpse.tool_calls': self.tool_calls,
            'glimpse.inference_calls': self.inference_calls,
            'glimpse.sanitize.removed_images': turn.removed_images,
            'glimpse.sanitize.blocked_links': turn.blocked_links,
            'glimpse.citations': len(turn.citations),
        }
        if turn.usage is not None:
            attributes[INPUT_TOKENS] = turn.usage.input_tokens
            attributes[OUTPUT_TOKENS] = turn.usage.output_tokens
            attributes.update(_cache_attributes(turn.usage.cache_read_tokens, turn.usage.cache_write_tokens))
            attributes['glimpse.usage.estimated'] = turn.usage.estimated
            if turn.usage.cost is not None:
                attributes['glimpse.cost'] = turn.usage.cost
        if self.content != 'none' and turn.text:
            attributes[OUTPUT_MESSAGES] = self.json([{'role': 'assistant', 'finish_reason': turn.status,
                                                      'parts': [{'type': 'text', 'content': self.text(turn.text)}]}])
            attributes['glimpse.content.unsanitized'] = True
        _safe(self.root.set_attributes, attributes)
        if turn.status == 'stopped':
            self.event('glimpse.cancelled')
        for notice in turn.engine_notices:
            self.event('glimpse.engine_notice', {'glimpse.notice': notice} if self.content != 'none' else None)
        metrics = self.session.metrics
        if metrics is not None:
            labels = {OPERATION: 'invoke_agent', AGENT_NAME: self.settings.agent_name, AGENT_ROOT: True}
            if self.session.model:
                labels[REQUEST_MODEL] = self.session.model
            if self.error_type:
                labels[ERROR_TYPE] = self.error_type
            _safe(metrics.agent_duration.record, time.monotonic() - self.started, labels)
            if self.session.engine_name in ('direct', 'council'):
                _safe(metrics.agent_inference_calls.record, self.inference_calls, labels)
                _safe(metrics.agent_tool_calls.record, self.tool_calls, labels)
            if turn.usage is not None and turn.usage.cost:
                _safe(metrics.cost.add, turn.usage.cost, {AGENT_NAME: self.settings.agent_name})

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self.end(self.root, self.error_type)

