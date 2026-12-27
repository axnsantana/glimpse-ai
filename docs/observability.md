# Observability

Glimpse can trace every question with [OpenTelemetry](https://opentelemetry.io). One question is one trace: the page capture, the budget fit, each model call and tool call, the council's roles, and your ADK or LangGraph agent's own steps. It is off by default and adds no dependency until you turn it on.

```bash
pip install "glimpse-ai[otel]"
```

```python
glimpse.attach(model='vertex:claude-opus-5-5', telemetry=True)
```

Glimpse uses only the OpenTelemetry API. Your app configures the provider and exporter once, and the spans go wherever it sends the rest of its telemetry:

```python
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

provider = TracerProvider()
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)
```

| Backend | Setup |
|---|---|
| Jaeger, Grafana Tempo, Honeycomb, Datadog | An OTLP exporter, as above |
| Google Cloud Trace | The Cloud Trace exporter, or OTLP to Google's endpoint |
| [Logfire](https://logfire.pydantic.dev/docs/ai-observability) | `logfire.configure()` |
| [Langfuse](https://langfuse.com/integrations/native/opentelemetry) | `from langfuse import get_client; get_client()` |

With no provider configured, the OpenTelemetry API does nothing, so `telemetry=True` costs almost nothing.

## Options

```python
glimpse.attach(
    telemetry=glimpse.Telemetry(
        content='none',                 # 'none' (default), 'redacted' or 'full'
        max_content_chars=8000,         # the longest text kept in one attribute
        tracer_provider=None,           # default: the global provider
        meter_provider=None,            # default: the global provider. False turns metrics off
        model_spans='auto',             # see "Model calls" below
        attributes=lambda: {'enduser.id': hashed_user_id()},
        agent_name='glimpse',
    ),
)
```

`GLIMPSE_TELEMETRY=1` turns telemetry on without a code change, and `GLIMPSE_TELEMETRY_CONTENT` sets `content`. `telemetry=False` wins over both, and `OTEL_SDK_DISABLED=true` turns it off. A failure inside telemetry, such as a broken `attributes=` function, is logged and never stops an answer.

## What is recorded

| Span | When | Attributes, always |
|---|---|---|
| `invoke_agent glimpse` | One per question, the root | `gen_ai.conversation.id` (random per panel session), `gen_ai.request.model`, `glimpse.engine`, `glimpse.turn.status`, token usage, `glimpse.cost` with `pricing=`, budget use (`glimpse.budget.*`, `glimpse.detail_level`, `glimpse.history.dropped_messages`), `glimpse.tool_calls`, `glimpse.inference_calls`, sanitizer counts, `error.type` |
| `glimpse.capture` | Reading the page | `glimpse.page.elements`, `glimpse.page.notes` |
| `chat {model}` | Each model call of the direct, council and LangGraph engines | `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.request.reasoning.level`, `gen_ai.response.finish_reasons`, token usage, with what Claude read from and stored in its prompt cache, `gen_ai.response.time_to_first_chunk` |
| `execute_tool {name}` | Each page tool call, and with the LangGraph engine your agent's own tools too | `gen_ai.tool.call.id`, `glimpse.tool.element_id`, `glimpse.tool.truncated`, `error.type` for a rejected call |
| `invoke_agent actor`, `critic`, `mediator` | Each council role, holding its own model and tool spans | `glimpse.council.verdict` on the critic. The root gets `glimpse.council.outcome`: approved, revised, mediated or no_draft |
| ADK's own spans | With the ADK engine | ADK's `invoke_agent`, `generate_content` and `execute_tool`, in the same trace. Glimpse adds `glimpse.tool.element_id` to its page tools |

## Page actions

An action the assistant calls (see [actions.md](actions.md)) is an `execute_tool` span, with:

- `glimpse.action.level` (view, change or consequential), `glimpse.action.status` (done, declined, expired, failed, unavailable or limit), `glimpse.action.confirmed` and `glimpse.action.undoable`.
- A `glimpse.await_approval` child span for the time the approval card waits, with `glimpse.action.approval` set to approved, declined, expired or cancelled. Leave it out of latency dashboards, since it measures the user.
- A `glimpse.capture` child span with `glimpse.capture.after_action`, for reading the page again after the action.
- When the user clicks Undo later, a separate `glimpse.action.undo` span, linked to the action's span and carrying the same `gen_ai.conversation.id`.

The `glimpse.actions` counter counts actions by level and status, undos included. A rise in declined consequential actions can be an early sign of prompt injection in page text. Action arguments and results are recorded only with `content="redacted"` or `"full"`, like other tool calls. `on_action` remains the place for your own audit log.

## User feedback

With `on_feedback=`, each rating is also recorded, in the trace of the answer it is about:

- A `glimpse.feedback` span with a `gen_ai.evaluation.result` event, the name OpenTelemetry has for scoring an answer. Both carry `gen_ai.evaluation.name` (`user_feedback`), `gen_ai.evaluation.score.label` (`up` or `down`) and `gen_ai.evaluation.score.value` (1 or 0). The span also has `glimpse.feedback.id`, the same id your function gets, and `glimpse.feedback.has_comment`.
- The comment itself, as `gen_ai.evaluation.explanation`, only with `content="redacted"` or `"full"`.
- The `glimpse.feedback` counter, by rating. Adding a comment does not count again, and changing from down to up counts one of each.

A user who changes their mind or adds a comment makes another span with the same `glimpse.feedback.id`, and the latest one holds. If your function raises, the span has `error.type` set to `feedback_failed`, and the rating is not counted.

## Root span and metrics

The root span starts in the current context, so if your app already traces requests, questions appear inside those traces. Stopping an answer adds a `glimpse.cancelled` event.

**Metrics:** `gen_ai.client.inference.duration`, `gen_ai.client.inference.time_to_first_chunk`, `gen_ai.client.inference.usage.input_tokens` and `.output_tokens` per model call; `gen_ai.invoke_agent.duration`, `gen_ai.invoke_agent.inference_calls` and `gen_ai.invoke_agent.tool_calls` per question; `glimpse.cost` (USD, with `pricing=`), `glimpse.session.limit_reached`, `glimpse.actions` and `glimpse.feedback`.

Names follow the [OpenTelemetry GenAI semantic conventions](https://github.com/open-telemetry/semantic-conventions-genai), which are still at Development status and may be renamed upstream. Glimpse keeps them in one place, `glimpse/telemetry.py`.

## Privacy

| `content=` | Spans also carry | Meant for |
|---|---|---|
| `'none'` (default) | Nothing from the page, the user or the model | Production |
| `'redacted'` | `gen_ai.input.messages` (history, page state and question), `gen_ai.output.messages` (the answer, and each model call's text), `gen_ai.tool.call.arguments` and `.result`, and the user's comment on an answer | Staging, or production with a trusted backend |
| `'full'` | Also `gen_ai.system_instructions` and the developer context | Local debugging |

- Content is copied from the request after `redact=` and `exclude_fields=`, so telemetry never holds more than the model received.
- The answer is recorded as the model wrote it, before sanitizing, and the root span says so with `glimpse.content.unsanitized`.
- Glimpse adds no user identity. Use `attributes=` if you want one, preferably a hash.
- Error messages are never recorded, only `error.type`, because provider errors can quote the request.

Other libraries can record page data even with `content='none'`: see [data-flow.md](data-flow.md#where-page-data-goes). With telemetry on, Glimpse sets ADK's content capture to match `content=` for each question.

## Model calls

The official OpenTelemetry instrumentations of the Anthropic, OpenAI and Google GenAI SDKs also trace model calls. With `model_spans='auto'`, Glimpse skips its own `chat` spans and model metrics when the instrumentation for that SDK is active, so each call is reported once. Pass `model_spans=False` for other instrumentations, such as Logfire's `instrument_anthropic()`, or `True` to always emit them.

## Custom engines

Your engine runs inside the question's root span, so spans you start with plain OpenTelemetry nest under it, including `with tracer.start_as_current_span(...)` around a `yield`. Glimpse adds the root and capture spans for every engine.
