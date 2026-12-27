"""OBS-1: opt-in OpenTelemetry traces and metrics, with no page data in them by default."""

from __future__ import annotations

import asyncio
import importlib
import json
import sys

import pytest

pytest.importorskip('opentelemetry.sdk.trace')

from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

import glimpse
from glimpse import ChatSession, CouncilEngine, DirectEngine, GlimpseConfig, OfflineEngine, PageContext, Telemetry
from glimpse import telemetry as telemetry_module
from glimpse.engine import as_engine
from glimpse.engines.direct import RoundResult, ToolCall
from glimpse.events import TextMessageContent
from glimpse.telemetry import INSTALL_MESSAGE, resolve_telemetry

from .helpers import RecordingEngine
from .test_council import RoleProvider, says
from .test_engines import ScriptedProvider

CANARY = 'CANARY'


class Traces:
    """A tracer and meter provider of the test's own, so nothing global is needed."""

    def __init__(self) -> None:
        self.exporter = InMemorySpanExporter()
        self.tracer_provider = TracerProvider()
        self.tracer_provider.add_span_processor(SimpleSpanProcessor(self.exporter))
        self.reader = InMemoryMetricReader()
        self.meter_provider = MeterProvider(metric_readers=[self.reader])

    def settings(self, **options) -> Telemetry:
        return Telemetry(tracer_provider=self.tracer_provider, meter_provider=self.meter_provider, **options)

    @property
    def spans(self):
        return self.exporter.get_finished_spans()

    def named(self, name: str):
        found = [span for span in self.spans if span.name == name]
        assert found, f'no span {name!r} in {[span.name for span in self.spans]}'
        return found

    def root(self):
        (root,) = self.named('invoke_agent glimpse')
        return root

    def everything_recorded(self) -> str:
        parts = []
        for span in self.spans:
            parts += [str(value) for value in (span.attributes or {}).values()]
            parts += [f'{event.name} {dict(event.attributes or {})}' for event in span.events]
        return '\n'.join(parts)

    def metrics(self) -> dict[str, list]:
        found: dict[str, list] = {}
        data = self.reader.get_metrics_data()
        for resource in data.resource_metrics if data else ():
            for scope in resource.scope_metrics:
                for metric in scope.metrics:
                    found.setdefault(metric.name, []).extend(metric.data.data_points)
        return found


def canary_page() -> PageContext:
    return PageContext(title='Sales', developer_context=f'Amounts are in euros. {CANARY}-CONTEXT', elements=[
        glimpse.ElementSnapshot(id='table-1', kind='table', label='Orders', table=glimpse.TableData(
            columns=['id', 'customer', 'amount'],
            rows=[{'id': 1, 'customer': f'{CANARY}-CUSTOMER', 'amount': 10},
                  {'id': 2, 'customer': 'SECRET-NAME', 'amount': 20}])),
    ])


def tool_then_answer() -> ScriptedProvider:
    return ScriptedProvider(
        [RoundResult(tool_calls=[ToolCall('t1', 'get_rows', {'element_id': 'table-1'})], input_tokens=100,
                     output_tokens=5, stop_reason='tool_use')],
        [TextMessageContent(f'{CANARY}-ANSWER [ref:table-1]'), RoundResult(input_tokens=120, output_tokens=9,
                                                                         stop_reason='end_turn')],
    )


async def ask(engine, traces: Traces, question: str = f'{CANARY}-QUESTION?', session: ChatSession | None = None,
              **settings):
    config = settings.pop('config', {})

    async def capture():
        return canary_page()

    session = session or ChatSession(as_engine(engine), GlimpseConfig(telemetry=traces.settings(**settings), **config),
                                     capture, lambda turn: None)
    task = session.ask(question)
    if task is not None:
        await asyncio.wait_for(task, 10)
    return session.turns[-1], session


def direct_engine(provider=None) -> DirectEngine:
    return DirectEngine('vertex:claude-opus-5-5', provider=provider or tool_then_answer(), effort='low')


async def test_one_question_is_one_trace_with_the_pipeline_under_it():
    traces = Traces()
    turn, _ = await ask(direct_engine(), traces)
    assert turn.status == 'done', turn.error

    root = traces.root()
    assert root.parent is None, 'no app span was open, so the question starts a trace'
    assert {span.context.trace_id for span in traces.spans} == {root.context.trace_id}, 'one trace per question'
    children = {span.name for span in traces.spans if span.parent and span.parent.span_id == root.context.span_id}
    assert children == {'glimpse.capture', 'chat claude-opus-5-5', 'execute_tool get_rows'}

    attributes = root.attributes
    assert attributes['gen_ai.operation.name'] == 'invoke_agent'
    assert attributes['gen_ai.agent.invocation.root'] is True
    assert attributes['glimpse.engine'] == 'direct'
    assert attributes['gen_ai.request.model'] == 'vertex:claude-opus-5-5'
    assert attributes['glimpse.turn.status'] == 'done'
    assert attributes['gen_ai.usage.input_tokens'] == 220 and attributes['gen_ai.usage.output_tokens'] == 14
    assert attributes['glimpse.inference_calls'] == 2 and attributes['glimpse.tool_calls'] == 1
    assert attributes['glimpse.budget.limit'] == 16000 and attributes['glimpse.budget.used'] > 0
    assert attributes['glimpse.citations'] == 1

    first, second = traces.named('chat claude-opus-5-5')
    assert first.attributes['gen_ai.provider.name'] == 'gcp.vertex_ai'
    assert first.attributes['gen_ai.request.reasoning.level'] == 'low'
    assert first.attributes['gen_ai.usage.input_tokens'] == 100
    assert first.attributes['gen_ai.response.finish_reasons'] == ('tool_use',)
    assert 'gen_ai.response.time_to_first_chunk' in second.attributes, 'the streamed round reports its first chunk'

    (tool,) = traces.named('execute_tool get_rows')
    assert tool.attributes['gen_ai.tool.call.id'] == 't1'
    assert tool.attributes['glimpse.tool.element_id'] == 'table-1'
    assert tool.attributes['glimpse.tool.truncated'] is False


async def test_by_default_no_text_from_the_page_the_user_or_the_model_is_recorded():
    traces = Traces()
    turn, _ = await ask(direct_engine(), traces)
    assert turn.status == 'done', turn.error
    recorded = traces.everything_recorded()
    assert CANARY not in recorded
    assert 'SECRET-NAME' not in recorded
    for key in ('gen_ai.input.messages', 'gen_ai.output.messages', 'gen_ai.tool.call.result',
                'gen_ai.system_instructions'):
        assert all(key not in span.attributes for span in traces.spans)


async def test_redacted_content_is_what_the_model_saw_after_redaction():
    traces = Traces()
    turn, _ = await ask(direct_engine(), traces, content='redacted',
                        config={'redact': lambda text: text.replace('SECRET-NAME', '[name]')})
    assert turn.status == 'done', turn.error
    recorded = traces.everything_recorded()
    assert 'SECRET-NAME' not in recorded, 'redact= runs before telemetry sees anything'

    messages = json.loads(traces.root().attributes['gen_ai.input.messages'])
    last = messages[-1]['parts'][0]['content']
    assert f'{CANARY}-CUSTOMER' in last and f'{CANARY}-QUESTION?' in last and '[name]' in last
    assert f'{CANARY}-CONTEXT' not in recorded, 'the developer context needs content="full"'
    assert 'gen_ai.system_instructions' not in traces.root().attributes
    assert f'{CANARY}-ANSWER' in traces.root().attributes['gen_ai.output.messages']
    assert traces.root().attributes['glimpse.content.unsanitized'] is True
    (tool,) = traces.named('execute_tool get_rows')
    assert f'{CANARY}-CUSTOMER' in tool.attributes['gen_ai.tool.call.result']
    assert json.loads(tool.attributes['gen_ai.tool.call.arguments']) == {'element_id': 'table-1'}


async def test_full_content_adds_the_system_prompt_and_developer_context():
    traces = Traces()
    await ask(direct_engine(), traces, content='full')
    root = traces.root().attributes
    assert glimpse.DEFAULT_SYSTEM_PROMPT[:60] in root['gen_ai.system_instructions']
    assert f'{CANARY}-CONTEXT' in root['gen_ai.input.messages']


async def test_long_content_is_cut_to_the_limit():
    traces = Traces()
    await ask(direct_engine(), traces, content='redacted', max_content_chars=100)
    result = traces.named('execute_tool get_rows')[0].attributes['gen_ai.tool.call.result']
    assert result.endswith('[truncated]') and len(result) <= 100 + len(telemetry_module.TRUNCATED)


async def test_the_conversation_id_is_random_and_stable_across_questions():
    traces = Traces()
    _, session = await ask(OfflineEngine(), traces)
    await ask(OfflineEngine(), traces, session=session, question='And now?')
    roots = traces.named('invoke_agent glimpse')
    ids = {span.attributes['gen_ai.conversation.id'] for span in roots}
    assert len(roots) == 2 and len(ids) == 1
    assert roots[0].context.trace_id != roots[1].context.trace_id, 'one trace per question'


async def test_developer_attributes_are_added_to_each_question():
    traces = Traces()
    await ask(OfflineEngine(), traces, attributes=lambda: {'enduser.id': 'hash-1'})
    assert traces.root().attributes['enduser.id'] == 'hash-1'


@pytest.mark.allow_error_logs
async def test_a_broken_attributes_function_never_breaks_the_answer(caplog):
    traces = Traces()

    def broken():
        raise RuntimeError('boom')

    turn, _ = await ask(OfflineEngine(), traces, attributes=broken)
    assert turn.status == 'done'
    assert 'attributes= failed' in caplog.text


@pytest.mark.allow_error_logs
async def test_a_broken_tracer_provider_never_breaks_the_answer(caplog):
    class BrokenTracer:
        def start_span(self, *args, **kwargs):
            raise RuntimeError('exporter down')

    class BrokenProvider:
        def get_tracer(self, *args, **kwargs):
            return BrokenTracer()

    async def capture():
        return canary_page()

    session = ChatSession(as_engine(direct_engine()),
                          GlimpseConfig(telemetry=Telemetry(tracer_provider=BrokenProvider(), meter_provider=False)),
                          capture, lambda turn: None)
    await asyncio.wait_for(session.ask('Q'), 10)
    assert session.turns[-1].status == 'done', session.turns[-1].error
    assert 'telemetry failed' in caplog.text


async def test_without_telemetry_no_spans_are_made():
    traces = Traces()

    async def capture():
        return canary_page()

    session = ChatSession(as_engine(direct_engine()), GlimpseConfig(), capture, lambda turn: None)
    await asyncio.wait_for(session.ask('Q'), 10)
    assert session.turns[-1].status == 'done'
    assert not traces.spans


async def test_errors_are_typed_on_the_root_span():
    traces = Traces()

    async def failing(messages, page):
        raise glimpse.EngineError('The model is unavailable.')
        yield ''

    turn, _ = await ask(failing, traces)
    assert turn.status == 'error'
    root = traces.root()
    assert root.attributes['error.type'] == 'engine_error'
    assert root.status.status_code.name == 'ERROR'
    assert 'unavailable' not in traces.everything_recorded(), 'error messages may hold page data'


async def test_stopping_an_answer_ends_every_span():
    traces = Traces()
    started = asyncio.Event()

    class SlowConversation:
        async def next_round(self, *, use_tools):
            yield TextMessageContent('Partial')
            started.set()
            await asyncio.sleep(30)

        def add_tool_results(self, results):
            pass

    class SlowProvider:
        def conversation(self, system, messages, tools):
            return SlowConversation()

    async def capture():
        return canary_page()

    session = ChatSession(as_engine(direct_engine(SlowProvider())), GlimpseConfig(telemetry=traces.settings()),
                          capture, lambda turn: None)
    task = session.ask('Q')
    await asyncio.wait_for(started.wait(), 5)
    await asyncio.sleep(0.05)
    session.cancel()
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
    root = traces.root()
    assert root.attributes['glimpse.turn.status'] == 'stopped'
    assert [event.name for event in root.events] == ['glimpse.cancelled']
    (chat,) = traces.named('chat claude-opus-5-5')
    assert chat.attributes['error.type'] == 'cancelled'


async def test_session_limits_are_counted():
    traces = Traces()
    _, session = await ask(OfflineEngine(), traces, config={'max_session_tokens': 1})
    await ask(OfflineEngine(), traces, session=session)
    assert session.turns[-1].status == 'error'
    points = traces.metrics()['glimpse.session.limit_reached']
    assert sum(point.value for point in points) == 1


async def test_metrics_follow_the_genai_conventions():
    traces = Traces()
    await ask(direct_engine(), traces, config={'pricing': glimpse.Pricing(input=1.0, output=2.0)})
    metrics = traces.metrics()
    (duration,) = metrics['gen_ai.client.inference.duration']
    assert duration.count == 2
    assert duration.attributes['gen_ai.provider.name'] == 'gcp.vertex_ai'
    assert duration.attributes['gen_ai.request.model'] == 'claude-opus-5-5'
    assert sum(point.value for point in metrics['gen_ai.client.inference.usage.input_tokens']) == 220
    assert sum(point.value for point in metrics['gen_ai.client.inference.usage.output_tokens']) == 14
    assert metrics['gen_ai.client.inference.usage.input_tokens'][0].attributes['gen_ai.token.modality'] == 'text'
    (agent,) = metrics['gen_ai.invoke_agent.duration']
    assert agent.count == 1
    assert metrics['gen_ai.invoke_agent.inference_calls'][0].sum == 2
    assert metrics['gen_ai.invoke_agent.tool_calls'][0].sum == 1
    assert sum(point.value for point in metrics['glimpse.cost']) == pytest.approx((220 * 1 + 14 * 2) / 1e6)


async def test_metrics_can_be_turned_off():
    traces = Traces()
    settings = Telemetry(tracer_provider=traces.tracer_provider, meter_provider=False)

    async def capture():
        return canary_page()

    session = ChatSession(as_engine(direct_engine()), GlimpseConfig(telemetry=settings), capture, lambda turn: None)
    await asyncio.wait_for(session.ask('Q'), 10)
    assert session._telemetry.metrics is None
    assert traces.root()


async def test_model_spans_step_aside_for_the_provider_sdk_instrumentation(monkeypatch):
    traces = Traces()
    monkeypatch.setattr(telemetry_module, '_sdk_instrumented', lambda sdk: sdk == 'anthropic')
    await ask(direct_engine(), traces)
    assert not [span for span in traces.spans if span.name.startswith('chat ')]
    assert traces.root().attributes['glimpse.inference_calls'] == 2, 'the calls are still counted'
    assert 'gen_ai.client.inference.duration' not in traces.metrics(), 'the instrumentation reports these'

    traces = Traces()
    await ask(direct_engine(), traces, model_spans=True)
    assert len(traces.named('chat claude-opus-5-5')) == 2


async def test_council_roles_are_agent_spans_with_their_own_model_calls():
    traces = Traces()
    provider = RoleProvider(says('The total is 40.'), says('VERDICT: REVISE\n- It is 30.'),
                            says('The total is 30 [ref:table-1].'), says('VERDICT: APPROVE'))
    turn, _ = await ask(CouncilEngine('anthropic:claude-opus-5-5', provider=provider), traces)
    assert turn.status == 'done', turn.error
    root = traces.root()
    assert root.attributes['glimpse.engine'] == 'council'
    assert root.attributes['glimpse.council.outcome'] == 'revised'
    roles = [span for span in traces.spans if span.name.startswith('invoke_agent ') and span is not root]
    assert [span.name for span in sorted(roles, key=lambda span: span.start_time)] == [
        'invoke_agent actor', 'invoke_agent critic', 'invoke_agent actor', 'invoke_agent critic']
    assert all(span.parent.span_id == root.context.span_id for span in roles)
    verdicts = [span.attributes['glimpse.council.verdict'] for span in sorted(roles, key=lambda span: span.start_time)
                if span.name == 'invoke_agent critic']
    assert verdicts == ['revise', 'approve']
    role_ids = {span.context.span_id for span in roles}
    chats = traces.named('chat claude-opus-5-5')
    assert len(chats) == 4 and all(span.parent.span_id in role_ids for span in chats)


def test_resolving_the_setting(monkeypatch):
    monkeypatch.delenv('GLIMPSE_TELEMETRY', raising=False)
    monkeypatch.delenv('OTEL_SDK_DISABLED', raising=False)
    assert resolve_telemetry(None) is None
    assert resolve_telemetry(False) is None
    assert resolve_telemetry(True) == Telemetry()
    settings = Telemetry(content='redacted')
    assert resolve_telemetry(settings) is settings

    monkeypatch.setenv('GLIMPSE_TELEMETRY', '1')
    monkeypatch.setenv('GLIMPSE_TELEMETRY_CONTENT', 'redacted')
    assert resolve_telemetry(None) == Telemetry(content='redacted')
    assert resolve_telemetry(False) is None, 'the argument wins over the environment'

    monkeypatch.setenv('OTEL_SDK_DISABLED', 'true')
    assert resolve_telemetry(True) is None

    monkeypatch.delenv('OTEL_SDK_DISABLED')
    with pytest.raises(TypeError):
        resolve_telemetry('yes')
    with pytest.raises(ValueError, match='content'):
        Telemetry(content='everything')
    with pytest.raises(ValueError, match='model_spans'):
        Telemetry(model_spans='sometimes')


def test_a_missing_opentelemetry_says_how_to_install_it(monkeypatch):
    monkeypatch.delenv('OTEL_SDK_DISABLED', raising=False)
    monkeypatch.setitem(sys.modules, 'opentelemetry.trace', None)
    with pytest.raises(ImportError, match='glimpse-ai\\[otel\\]'):
        resolve_telemetry(True)
    assert 'pip install' in INSTALL_MESSAGE


async def test_adk_spans_nest_under_glimpse_and_follow_its_content_setting(monkeypatch):
    pytest.importorskip('google.adk')
    from google.adk.agents import LlmAgent

    from .helpers import global_span_exporter
    from .test_adk import call_reply, scripted, text_reply

    # Even with content capture switched on for the whole process, telemetry= decides for ADK's spans.
    monkeypatch.setenv('OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT', 'SPAN_ONLY')
    exporter = global_span_exporter()
    model = scripted(call_reply('get_rows', {'element_id': 'table-1'}), text_reply(f'{CANARY}-ANSWER'))
    agent = LlmAgent(name='analyst', model=model)

    async def capture():
        return canary_page()

    from opentelemetry import trace

    settings = Telemetry(tracer_provider=trace.get_tracer_provider(), meter_provider=False)
    session = ChatSession(as_engine(glimpse.AdkEngine(agent)), GlimpseConfig(telemetry=settings), capture,
                          lambda turn: None)
    await asyncio.wait_for(session.ask(f'{CANARY}-QUESTION?'), 20)
    assert session.turns[-1].status == 'done', session.turns[-1].error

    spans = exporter.get_finished_spans()
    (root,) = [span for span in spans if span.name == 'invoke_agent glimpse']
    assert root.attributes['glimpse.engine'] == 'adk'
    assert {span.context.trace_id for span in spans} == {root.context.trace_id}, 'ADK spans join the question trace'
    (tool,) = [span for span in spans if span.name == 'execute_tool get_rows']
    assert tool.attributes['glimpse.tool.element_id'] == 'table-1'
    recorded = [*(value for span in spans for value in (span.attributes or {}).values())]
    assert CANARY not in str(recorded)


def test_attach_resolves_telemetry(monkeypatch):
    attach_module = importlib.import_module('glimpse.adapters.nicegui.attach')

    seen = {}
    original = attach_module.GlimpseConfig

    def spy(**kwargs):
        seen.update(kwargs)
        return original(**kwargs)

    monkeypatch.setattr(attach_module, 'GlimpseConfig', spy)
    monkeypatch.setattr(attach_module.app, 'on_connect', lambda handler: None)
    attach_module.attach(engine='offline', telemetry=Telemetry(content='redacted'))
    assert seen['telemetry'] == Telemetry(content='redacted')




async def test_a_custom_engine_can_hold_its_own_span_across_yields():
    """Each event is read in its own task, but all of them share one context, so this logs no detach error."""
    traces = Traces()
    tracer = traces.tracer_provider.get_tracer('my-engine')

    async def engine(messages, page):
        with tracer.start_as_current_span('my_step'):
            yield 'The total '
            await asyncio.sleep(0.01)
            yield 'is 30.'

    turn, _ = await ask(engine, traces)
    assert turn.text == 'The total is 30.'
    (mine,) = traces.named('my_step')
    assert mine.parent.span_id == traces.root().context.span_id


async def test_a_context_variable_set_by_an_engine_survives_its_yields():
    import contextvars

    seen = contextvars.ContextVar('seen', default='unset')

    async def engine(messages, page):
        seen.set('set')
        yield 'a'
        yield seen.get()

    async def capture():
        return PageContext(title='T')

    session = ChatSession(as_engine(engine), GlimpseConfig(), capture, lambda turn: None)
    await asyncio.wait_for(session.ask('Q'), 10)
    assert session.turns[-1].text == 'aset'


def flag_action():
    @glimpse.action
    def flag(order_id: str) -> str:
        """Flag one order."""
        return 'Flagged.'

    return flag


async def ask_with_action(traces: Traces, action, approve: bool | None):
    provider = ScriptedProvider(
        [RoundResult(tool_calls=[ToolCall('t1', action.name, {'order_id': 'SO-7'})])],
        [TextMessageContent('Done.'), RoundResult()],
    )

    async def capture():
        return canary_page()

    session = ChatSession(as_engine(direct_engine(provider)),
                          GlimpseConfig(actions=(action,), telemetry=traces.settings()), capture, lambda turn: None)
    task = session.ask('Flag SO-7')
    if approve is not None:
        for _ in range(500):
            if session.turns and session.turns[-1].approval:
                break
            await asyncio.sleep(0.01)
        session.resolve_approval(session.turns[-1].approval['id'], approve)
    await asyncio.wait_for(task, 10)
    assert session.turns[-1].status == 'done', session.turns[-1].error
    return session


async def test_an_approved_action_is_traced_on_its_tool_span():
    traces = Traces()
    await ask_with_action(traces, flag_action(), approve=True)
    (span,) = traces.named('execute_tool flag')
    assert span.parent.span_id == traces.root().context.span_id
    assert span.attributes['glimpse.action.level'] == 'change'
    assert span.attributes['glimpse.action.status'] == 'done'
    assert span.attributes['glimpse.action.confirmed'] is True
    children = {child.name: child for child in traces.spans if child.parent and child.parent.span_id == span.context.span_id}
    assert children['glimpse.await_approval'].attributes['glimpse.action.approval'] == 'approved'
    assert children['glimpse.capture'].attributes['glimpse.capture.after_action'] is True, 'the page is read again'
    assert 'SO-7' not in traces.everything_recorded(), 'action arguments are user data'
    (point,) = traces.metrics()['glimpse.actions']
    assert point.value == 1 and point.attributes['glimpse.action.status'] == 'done'


async def test_a_declined_action_is_counted_by_level():
    traces = Traces()
    await ask_with_action(traces, flag_action(), approve=False)
    (span,) = traces.named('execute_tool flag')
    assert span.attributes['glimpse.action.status'] == 'declined'
    (wait,) = traces.named('glimpse.await_approval')
    assert wait.attributes['glimpse.action.approval'] == 'declined'
    assert not [s for s in traces.spans if s.name == 'glimpse.capture' and s.parent.span_id == span.context.span_id]
    (point,) = traces.metrics()['glimpse.actions']
    assert point.attributes == {'gen_ai.agent.name': 'glimpse', 'glimpse.action.level': 'change',
                                'glimpse.action.status': 'declined'}


async def test_an_undo_after_the_answer_is_its_own_span_linked_to_the_action():
    traces = Traces()

    @glimpse.action(level='view')
    def flag(order_id: str) -> glimpse.Undoable:
        """Flag one order."""
        return glimpse.Undoable('Flagged.', lambda: None)

    session = await ask_with_action(traces, flag, approve=None)
    (action_span,) = traces.named('execute_tool flag')
    assert action_span.attributes['glimpse.action.undoable'] is True
    assert await session.undo(session.turns[-1].id, 0)
    (undo,) = traces.named('glimpse.action.undo')
    assert [link.context.span_id for link in undo.links] == [action_span.context.span_id]
    assert undo.attributes['gen_ai.tool.name'] == 'flag'
    assert undo.attributes['gen_ai.conversation.id'] == traces.root().attributes['gen_ai.conversation.id']
    statuses = {point.attributes['glimpse.action.status']: point.value for point in traces.metrics()['glimpse.actions']}
    assert statuses == {'done': 1, 'undone': 1}


@pytest.mark.parametrize('content', ['none', 'redacted'])
async def test_a_rating_joins_the_trace_of_its_answer(content):
    traces = Traces()
    session = make_rated_session(traces, lambda feedback: None, content=content)
    await session.ask('Q')
    turn = session.turns[-1]
    for rating, comment in [('down', ''), ('down', 'CANARY comment'), ('up', 'CANARY comment')]:
        assert await session.rate(turn.id, rating, comment)
    spans = traces.named('glimpse.feedback')
    root = traces.root()
    assert {(span.context.trace_id, span.parent.span_id) for span in spans} == {
        (root.context.trace_id, root.context.span_id)}
    assert [span.attributes['gen_ai.evaluation.score.value'] for span in spans] == [0.0, 0.0, 1.0]
    assert [span.attributes['glimpse.feedback.has_comment'] for span in spans] == [False, True, True]
    assert len({span.attributes['glimpse.feedback.id'] for span in spans}) == 1
    (event,) = spans[-1].events
    assert event.name == 'gen_ai.evaluation.result' and event.attributes['gen_ai.evaluation.score.label'] == 'up'
    assert (CANARY in traces.everything_recorded()) is (content == 'redacted')
    counts = {point.attributes['gen_ai.evaluation.score.label']: point.value
              for point in traces.metrics()['glimpse.feedback']}
    assert counts == {'down': 1, 'up': 1}, 'a comment on the same rating is not counted again'


@pytest.mark.allow_error_logs
async def test_a_rating_the_app_could_not_save_is_marked_and_not_counted():
    def fail(feedback):
        raise RuntimeError('database is down')

    traces = Traces()
    session = make_rated_session(traces, fail)
    await session.ask('Q')
    assert not await session.rate(session.turns[-1].id, 'up')
    (span,) = traces.named('glimpse.feedback')
    assert span.attributes['error.type'] == 'feedback_failed'
    assert 'glimpse.feedback' not in traces.metrics()


def make_rated_session(traces: Traces, on_feedback, **options) -> ChatSession:
    async def capture():
        return PageContext(title='T')

    config = GlimpseConfig(telemetry=traces.settings(**options), on_feedback=on_feedback)
    return ChatSession(RecordingEngine('Fine.'), config, capture, lambda turn: None)
