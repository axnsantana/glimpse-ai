"""Observability: trace every question with OpenTelemetry.

Run:    pip install "glimpse-ai[otel]" opentelemetry-sdk
        python examples/13_observability.py
Then:   ask a question on /, then open /traces in another tab.

telemetry= turns on one trace per question: the page capture, the budget fit, each
model call and tool call, the council's roles and your ADK agent's own spans. By
default the spans hold no page text, questions, prompts or answers. Pass
content="redacted" to record what the model saw, after redact= and exclude_fields=.

This example keeps spans in memory and lists them on /traces, so it needs no
backend. In a real app you configure your own provider once, for example:

    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    provider = TracerProvider()
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)
    glimpse.attach(telemetry=True)

Logfire (logfire.configure()) and Langfuse (get_client()) set up the provider for
you, and Cloud Trace, Jaeger, Grafana Tempo and Datadog all take OTLP.
"""

from nicegui import ui
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import glimpse

SPANS = InMemorySpanExporter()
PROVIDER = TracerProvider()
PROVIDER.add_span_processor(SimpleSpanProcessor(SPANS))

ORDERS = [
    {'id': 1, 'region': 'EMEA', 'amount': 120},
    {'id': 2, 'region': 'Americas', 'amount': 340},
    {'id': 3, 'region': 'APAC', 'amount': 90},
    {'id': 4, 'region': 'EMEA', 'amount': 210},
]


@ui.page('/')
def orders_page() -> None:
    ui.label('Orders').classes('text-h5')
    ui.table(columns=[{'name': key, 'label': key.title(), 'field': key} for key in ('id', 'region', 'amount')],
             rows=ORDERS)
    ui.link('See the traces', '/traces')
    glimpse.attach(
        suggestions=['What is the total amount?', 'Which region has the most orders?'],
        # The default, content='none', records counts, names, ids and timings only.
        telemetry=glimpse.Telemetry(content='none', tracer_provider=PROVIDER, meter_provider=False),
    )


@ui.page('/traces')
def traces_page() -> None:
    ui.label('Spans of recent questions').classes('text-h5')
    columns = [{'name': key, 'label': key, 'field': key, 'align': 'left'} for key in ('span', 'ms', 'attributes')]
    table = ui.table(columns=columns, rows=[]).classes('w-full')

    def refresh() -> None:
        table.rows = [
            {'span': span.name, 'ms': round((span.end_time - span.start_time) / 1e6, 1),
             'attributes': ', '.join(f'{key}={value}' for key, value in sorted((span.attributes or {}).items()))}
            for span in reversed(SPANS.get_finished_spans()[-50:])
        ]

    refresh()
    ui.timer(2.0, refresh)


ui.run(title='Glimpse observability')
