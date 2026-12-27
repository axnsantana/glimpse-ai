"""ENG-4: Google ADK agents as engines, through a thin adapter.

The real ADK runner runs here. A scripted model stands in for the LLM, so these tests check
what the adapter gives the agent and how it maps ADK events, with no network. One test also
runs ADK's real Gemini model class against a local server that speaks the Gemini wire format.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any

import pytest
from nicegui import ui
from nicegui.testing import User

import glimpse
from glimpse import AdkEngine, ChatSession, GlimpseConfig, PageContext
from glimpse.config import Pricing
from glimpse.engine import as_engine
from glimpse.engines import resolve_engine
from glimpse.prompt import DEFAULT_SYSTEM_PROMPT

from .helpers import global_span_exporter, panel_of
from .test_providers import GEMINI_TEXT_STREAM, GEMINI_TOOL_STREAM, provider  # noqa: F401

pytest.importorskip('google.adk')

from google.adk.agents import LlmAgent, SequentialAgent
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.genai import types


def text_reply(*chunks: str, prompt_tokens: int = 50, output_tokens: int = 5) -> list[LlmResponse]:
    """What a streaming model sends: partial chunks, then the whole message with usage."""
    partials = [LlmResponse(content=types.Content(role='model', parts=[types.Part(text=chunk)]), partial=True)
                for chunk in chunks]
    final = LlmResponse(content=types.Content(role='model', parts=[types.Part(text=''.join(chunks))]),
                        usage_metadata=types.GenerateContentResponseUsageMetadata(
                            prompt_token_count=prompt_tokens, candidates_token_count=output_tokens))
    return [*partials, final]


def call_reply(name: str, arguments: dict[str, Any]) -> list[LlmResponse]:
    return [LlmResponse(content=types.Content(role='model', parts=[
        types.Part(function_call=types.FunctionCall(id=f'adk-{name}', name=name, args=arguments))]),
        usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=40, candidates_token_count=3))]


def cached(replies: list[LlmResponse], read: int, stored: int | None = None) -> list[LlmResponse]:
    """The same replies, with the prompt cache counts ADK reports: a field, and for Claude also an extra attribute."""
    usage = replies[-1].usage_metadata
    usage.cached_content_token_count = read
    if stored is not None:
        object.__setattr__(usage, 'cache_creation_input_tokens', stored)
    return replies


class ScriptedLlm(BaseLlm):
    """Answers each model call with the next script, and keeps every request it got."""

    model: str = 'scripted'
    scripts: list[Any] = []
    requests: list[Any] = []

    async def generate_content_async(self, llm_request, stream: bool = False) -> AsyncGenerator[LlmResponse, None]:
        self.requests.append(llm_request)
        script = self.scripts.pop(0)
        if isinstance(script, Exception):
            raise script
        for response in script:
            yield response


def scripted(*scripts) -> ScriptedLlm:
    return ScriptedLlm(scripts=list(scripts), requests=[])


def table_page() -> PageContext:
    return PageContext(title='Sales', elements=[glimpse.ElementSnapshot(
        id='table-1', kind='table', label='Orders',
        table=glimpse.TableData(columns=['id', 'amount'], rows=[{'id': 1, 'amount': 10}, {'id': 2, 'amount': 20}]),
    )])


async def run(engine, question: str = 'What is the total?', session: ChatSession | None = None):
    progress: list[str] = []

    async def capture():
        return table_page()

    session = session or ChatSession(as_engine(engine), GlimpseConfig(), capture,
                                     lambda turn: progress.append(turn.progress))
    await asyncio.wait_for(session.ask(question), 20)
    return session.turns[-1], progress, session


def system_text(request) -> str:
    instruction = request.config.system_instruction
    return instruction if isinstance(instruction, str) else ''.join(part.text or '' for part in instruction.parts)


def declared_tools(request) -> set[str]:
    return {declaration.name for tool in request.config.tools or () for declaration in tool.function_declarations or ()}


def last_user_text(request) -> str:
    return ''.join(part.text or '' for part in request.contents[-1].parts)


def stock_level(item: str) -> dict:
    """The developer's own tool: how many of an item are in stock."""
    return {'item': item, 'count': 3}


async def test_your_agent_gets_the_page_its_tools_and_the_rules():
    model = scripted(text_reply('The total ', 'is 30 [ref:table-1].'))
    agent = LlmAgent(name='analyst', model=model, instruction='You are a terse analyst.', tools=[stock_level])
    turn, _, _ = await run(AdkEngine(agent))
    assert turn.status == 'done', turn.error
    assert turn.text == 'The total is 30 [ref:table-1].', 'partial chunks stream, and the final copy is not repeated'
    assert turn.usage.input_tokens == 50 and turn.usage.output_tokens == 5

    request = model.requests[0]
    system = system_text(request)
    assert system.startswith(DEFAULT_SYSTEM_PROMPT) and 'You are a terse analyst.' in system
    assert '<page_state>\n' not in system, 'page data stays out of the instruction (SEC-4)'
    assert declared_tools(request) == {'stock_level', 'get_rows', 'aggregate_rows', 'get_series', 'get_element'}
    assert '<page_state>' in last_user_text(request) and 'What is the total?' in last_user_text(request)
    assert len(agent.tools) == 1 and agent.instruction == 'You are a terse analyst.', 'your agent is not changed'


async def test_page_tools_run_inside_adk_and_are_recorded():
    model = scripted(call_reply('aggregate_rows', {'element_id': 'table-1', 'column': 'amount', 'operation': 'sum'}),
                     text_reply('The total is 30 [ref:table-1].'))
    turn, progress, _ = await run(AdkEngine(LlmAgent(name='analyst', model=model)))
    assert turn.status == 'done', turn.error
    assert [(call['name'], call['element_id']) for call in turn.tool_calls] == [('aggregate_rows', 'table-1')]
    assert any('aggregate_rows' in step for step in progress)
    response = model.requests[1].contents[-1].parts[0].function_response
    assert response.name == 'aggregate_rows'
    assert response.response['result'].startswith('<tool_result>') and '"result": 30' in response.response['result']
    assert turn.usage.input_tokens == 90


async def test_cached_tokens_are_counted_and_priced():
    model = scripted(cached(call_reply('get_rows', {'element_id': 'table-1'}), read=0, stored=30),
                     cached(text_reply('Three rows.', prompt_tokens=100), read=60))
    turn, _, _ = await run(AdkEngine(LlmAgent(name='analyst', model=model)))
    usage = turn.usage
    assert (usage.input_tokens, usage.cache_read_tokens, usage.cache_write_tokens) == (140, 60, 30)
    cost = Pricing(input=10.0).cost(usage)
    assert cost == pytest.approx((50 * 10 + 60 * 1 + 30 * 12.5) / 1_000_000)


async def test_bad_tool_input_goes_back_to_the_agent_as_an_error():
    model = scripted(call_reply('get_rows', {'element_id': 'nope'}), text_reply('Sorry.'))
    turn, _, _ = await run(AdkEngine(LlmAgent(name='analyst', model=model)))
    response = model.requests[1].contents[-1].parts[0].function_response
    assert 'not on this page' in response.response['error']
    assert turn.status == 'done' and turn.tool_calls[0]['error'] == 'yes'


async def test_history_goes_into_the_adk_session_as_text():
    model = scripted(text_reply('One.'), text_reply('Two.'))
    engine = AdkEngine(LlmAgent(name='analyst', model=model))
    _, _, session = await run(engine, 'First?')
    await run(engine, 'Second?', session)
    contents = model.requests[1].contents
    assert [content.role for content in contents] == ['user', 'model', 'user']
    assert contents[0].parts[0].text == 'First?', 'the old page state is not sent again'
    assert contents[1].parts[0].text == 'One.'
    assert '<page_state>' in contents[2].parts[0].text


async def test_a_pipeline_shows_only_the_agents_you_name():
    researcher_model = scripted(text_reply('Notes: total 30.'))
    writer_model = scripted(text_reply('The total is 30 [ref:table-1].'))
    pipeline = SequentialAgent(name='pipeline', sub_agents=[
        LlmAgent(name='researcher', model=researcher_model, instruction='Collect the facts.'),
        LlmAgent(name='writer', model=writer_model, instruction='Write the answer.'),
    ])
    turn, progress, _ = await run(AdkEngine(pipeline, answer_from=['writer']))
    assert turn.status == 'done', turn.error
    assert turn.text == 'The total is 30 [ref:table-1].'
    assert 'researcher is working' in progress
    for model in (researcher_model, writer_model):
        assert 'get_rows' in declared_tools(model.requests[0]), 'every agent in the tree can read the page'
        assert system_text(model.requests[0]).startswith(DEFAULT_SYSTEM_PROMPT)


async def test_rules_can_be_left_to_your_instruction():
    model = scripted(text_reply('Hi.'))
    await run(AdkEngine(LlmAgent(name='analyst', model=model, instruction='Only mine.'), glimpse_rules=False))
    assert system_text(model.requests[0]) .startswith('Only mine.')


@pytest.mark.allow_error_logs
async def test_model_errors_under_adk_become_safe_messages():
    from google.genai import errors

    failure = errors.ClientError(429, {'error': {'code': 429, 'message': 'internal detail secret', 'status': 'X'}})
    turn, _, _ = await run(AdkEngine(LlmAgent(name='analyst', model=scripted(failure))))
    assert turn.status == 'error' and 'rate limiting' in turn.error and 'secret' not in turn.error


async def test_attach_accepts_an_adk_agent_directly(user: User):
    agent = LlmAgent(name='analyst', model=scripted(text_reply('Hi.')))

    @ui.page('/')
    def page():
        glimpse.attach(engine=agent)

    await user.open('/')
    engine = panel_of(user).session.engine
    assert isinstance(engine, AdkEngine) and engine.agent is agent


def test_built_agents_and_their_models():
    with pytest.raises(ValueError, match='needs an ADK agent'):
        AdkEngine()
    with pytest.raises(ValueError, match='gemini:, vertex: and anthropic:'):
        AdkEngine(model='openai:gpt-5')
    with pytest.raises(TypeError, match='not an ADK agent'):
        AdkEngine(object())
    engine = resolve_engine('adk', model='vertex:gemini-flash-latest', project='my-project', location='europe-west4')
    assert isinstance(engine, AdkEngine)
    agent = engine._base_agent()
    assert agent.model.model == 'gemini-flash-latest'
    assert agent.model.client_kwargs == {'vertexai': True, 'project': 'my-project', 'location': 'europe-west4'}
    claude = AdkEngine(model='vertex:claude-opus-5-5', project='my-project', location='us-east5')._base_agent().model
    assert type(claude).__name__ == 'Claude' and claude.client.region == 'us-east5'
    assert claude.client.project_id == 'my-project'


async def test_a_built_agent_runs_on_real_gemini_wire_format(provider, monkeypatch):  # noqa: F811
    """ADK's own Gemini class, streaming from a local server, through the adapter."""
    fake, url = provider
    monkeypatch.setenv('GOOGLE_GEMINI_BASE_URL', url)
    fake.responses = [(200, GEMINI_TOOL_STREAM), (200, GEMINI_TEXT_STREAM)]
    turn, _, _ = await run(AdkEngine(model='gemini:gemini-flash-latest', api_key='gemini-key'))
    assert turn.status == 'done', turn.error
    assert turn.text.endswith('The total is 30 [ref:table-1].')
    assert turn.usage.input_tokens == 140 and turn.usage.cache_read_tokens == 50
    assert [call['name'] for call in turn.tool_calls] == ['aggregate_rows']
    first, second = fake.requests
    assert fake.headers[0]['x-goog-api-key'] == 'gemini-key'
    assert DEFAULT_SYSTEM_PROMPT[:60] in json.dumps(first['systemInstruction'])
    response = second['contents'][-1]['parts'][0]['functionResponse']
    assert response['name'] == 'aggregate_rows' and '"result": 30' in response['response']['result']


async def test_stop_cancels_the_adk_run():
    class SlowLlm(ScriptedLlm):
        async def generate_content_async(self, llm_request, stream: bool = False):
            yield LlmResponse(content=types.Content(role='model', parts=[types.Part(text='Partial')]), partial=True)
            await asyncio.sleep(30)
            yield LlmResponse(content=types.Content(role='model', parts=[types.Part(text='Never')]))

    async def capture():
        return table_page()

    session = ChatSession(as_engine(AdkEngine(LlmAgent(name='analyst', model=SlowLlm()))), GlimpseConfig(), capture,
                          lambda turn: None)
    task = session.ask('Q')
    while not session.turns[-1].text:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    session.cancel()
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
    assert session.turns[-1].status == 'stopped' and session.turns[-1].text == 'Partial'



async def test_page_text_stays_out_of_adk_traces_by_default(monkeypatch):
    """ADK traces itself whenever the app sets up OpenTelemetry, for example Cloud Trace on Cloud Run.

    Its spans must not carry the page, the question or the answer unless the developer turns on content capture.
    """
    for name in ('OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT', 'ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS',
                 'OTEL_SEMCONV_STABILITY_OPT_IN'):
        monkeypatch.delenv(name, raising=False)
    exporter = global_span_exporter()
    page = PageContext(title='Sales', elements=[glimpse.ElementSnapshot(
        id='table-1', kind='table', label='Orders',
        table=glimpse.TableData(columns=['id', 'customer'], rows=[{'id': 1, 'customer': 'CANARY-CUSTOMER'}]),
    )])

    async def capture():
        return page

    model = scripted(call_reply('get_rows', {'element_id': 'table-1'}), text_reply('CANARY-ANSWER'))
    session = ChatSession(as_engine(AdkEngine(LlmAgent(name='analyst', model=model))), GlimpseConfig(), capture,
                          lambda turn: None)
    await asyncio.wait_for(session.ask('CANARY-QUESTION?'), 20)
    assert session.turns[-1].status == 'done', session.turns[-1].error

    spans = exporter.get_finished_spans()
    assert {span.name for span in spans} >= {'invoke_agent analyst', 'execute_tool get_rows'}, 'ADK traced the run'
    for span in spans:
        recorded = [*(span.attributes or {}).values(), *(event.attributes for event in span.events)]
        assert 'CANARY' not in str(recorded), f'page data reached the {span.name!r} span'


async def test_actions_reach_your_agent_and_keep_their_approval_step():
    calls = []

    @glimpse.action(label='Flag an order')
    def flag(order_id: str) -> str:
        """Flag one order for review."""
        calls.append(order_id)
        return 'Flagged.'

    model = scripted(call_reply('flag', {'order_id': 'SO-7'}), text_reply('SO-7 is flagged.'))

    async def capture():
        return table_page()

    session = ChatSession(as_engine(AdkEngine(LlmAgent(name='analyst', model=model))),
                          GlimpseConfig(actions=(flag,)), capture, lambda turn: None)
    task = session.ask('Flag SO-7')
    for _ in range(500):
        if session.turns and session.turns[-1].approval:
            break
        await asyncio.sleep(0.01)
    assert calls == [], 'nothing runs before the user allows it'
    request = model.requests[0]
    assert 'flag' in declared_tools(request)
    assert 'cannot change it' not in system_text(request) and 'only when the user asks' in system_text(request)
    session.resolve_approval(session.turns[-1].approval['id'], True)
    await asyncio.wait_for(task, 20)
    turn = session.turns[-1]
    assert turn.status == 'done', turn.error
    assert calls == ['SO-7'] and turn.actions[0].confirmed


@pytest.mark.parametrize('code, message, expected', [
    ('UNAVAILABLE', 'The model is overloaded.', 'busy right now'),
    ('503', 'Service Unavailable', 'busy right now'),
    ('RESOURCE_EXHAUSTED', 'Quota exceeded for quotaId GenerateRequestsPerDayPerProjectPerModel', 'usage limit'),
    ('RESOURCE_EXHAUSTED', 'Too many requests per minute', 'rate limiting'),
])
def test_adk_model_errors_share_the_provider_messages(code, message, expected):
    from glimpse.engines.adk import _event_error_message

    assert expected in _event_error_message(code, message)


# Images reach ADK agents.


def _image_parts(request) -> list:
    response = request.contents[-1].parts[0].function_response
    return [part.inline_data for part in response.parts or ()]


async def test_look_at_sends_the_image_to_an_adk_agent_in_the_function_response():
    from .test_screenshots import IMAGE, session

    model = scripted(call_reply('look_at', {'element_id': 'map-1'}), text_reply('Two sites [ref:map-1].'))
    model.model = 'gemini-3.5-flash'
    engine = AdkEngine(LlmAgent(name='analyst', model=model))
    assert engine.image_family == 'gemini' and engine.accepts_images
    chat = session(engine, screenshots='unreadable')
    await asyncio.wait_for(chat.ask('How many sites are on the map?'), 20)
    turn = chat.turns[-1]
    assert turn.status == 'done', turn.error
    assert 'look_at' in declared_tools(model.requests[0])
    blob, = _image_parts(model.requests[1])
    assert blob.data == IMAGE.data and blob.mime_type == 'image/png'
    response = model.requests[1].contents[-1].parts[0].function_response.response
    assert 'images' not in response and response['result'].startswith('<tool_result>')
    assert [image['element_id'] for image in turn.images] == ['map-1']


async def test_adk_agents_with_unknown_models_are_not_offered_images_unless_vision_is_set():
    from .test_screenshots import session

    mixed = SequentialAgent(name='team', sub_agents=[
        LlmAgent(name='a', model=scripted(text_reply('x'))), LlmAgent(name='b', model='gemini-3.5-flash')])
    assert AdkEngine(mixed).image_family == ''
    assert AdkEngine(model='anthropic:claude-opus-5-5').image_family == 'claude'
    both = SequentialAgent(name='team', sub_agents=[
        LlmAgent(name='a', model='claude-opus-5-5'), LlmAgent(name='b', model='gemini-3.5-flash')])
    assert AdkEngine(both).image_family == 'claude', 'mixed families count images at the dearer rule'

    model = scripted(call_reply('look_at', {'element_id': 'map-1'}), text_reply('Two sites.'))
    chat = session(AdkEngine(LlmAgent(name='analyst', model=model)), screenshots='unreadable')
    await asyncio.wait_for(chat.ask('How many sites?'), 20)
    assert 'look_at' not in declared_tools(model.requests[0])

    model = scripted(call_reply('look_at', {'element_id': 'map-1'}), text_reply('Two sites.'))
    chat = session(AdkEngine(LlmAgent(name='analyst', model=model)), screenshots='unreadable', vision=True)
    await asyncio.wait_for(chat.ask('How many sites?'), 20)
    assert len(_image_parts(model.requests[1])) == 1


def test_images_spend_the_same_tool_budget_as_text():
    from glimpse.engines import adk

    budget = adk.ToolBudget(1000)
    budget.fit('x' * 400)
    left = budget.remaining
    assert not budget.take(left + 1), 'an image that does not fit is left out, and costs nothing'
    assert budget.take(left) and budget.remaining == 0


# ADK Workflow, which replaces the deprecated SequentialAgent and ParallelAgent.


def _texts(request) -> list[str]:
    return [''.join(part.text or '' for part in content.parts or ()) for content in request.contents]


async def test_every_agent_in_a_workflow_gets_the_page_the_question_and_the_history():
    from google.adk.workflow import JoinNode, Workflow

    readers = {name: scripted(text_reply(f'{name} report'), text_reply(f'{name} again')) for name in ('left', 'right')}
    writer = scripted(call_reply('get_rows', {'element_id': 'table-1'}), text_reply('First answer.'),
                      text_reply('Second answer.'))
    seen = []
    agents = tuple(LlmAgent(name=name, model=model, before_model_callback=lambda **kwargs: seen.append(kwargs) or None)
                   for name, model in readers.items())
    workflow = Workflow(name='team', edges=[
        ('START', agents, JoinNode(name='reports'), LlmAgent(name='writer', model=writer, instruction='Write it.'))])
    engine = as_engine(AdkEngine(workflow, answer_from=['writer']))
    turn, progress, session = await run(engine, 'Question one?')
    assert turn.status == 'done', turn.error
    assert turn.text == 'First answer.'
    assert 'left is working' in progress and 'team is working' not in progress
    page_and_question, reports = _texts(writer.requests[0])
    assert '<page_state>' in page_and_question and 'Question one?' in page_and_question
    assert json.loads(reports) == {'left': 'left report', 'right': 'right report'}
    assert len(writer.requests[1].contents) == 4, 'the page is not added twice after a tool call'
    assert system_text(writer.requests[0]).startswith(DEFAULT_SYSTEM_PROMPT)
    assert 'Write it.' in system_text(writer.requests[0])

    turn, _, _ = await run(engine, 'Question two?', session)
    assert turn.text == 'Second answer.', turn.error
    for model in (*readers.values(), writer):
        first, answer, now, *_ = _texts(model.requests[-1])
        assert (first, answer) == ('Question one?', 'First answer.')
        assert '<page_state>' in now and 'Question two?' in now
        assert 'get_rows' in declared_tools(model.requests[-1])
    assert len(seen) == 4, 'your own callbacks still run'
    assert all(not getattr(node, 'tools', ()) for node in workflow.graph.nodes), 'your workflow is not changed'


async def test_nested_workflows_and_parallel_workers_get_the_page():
    from google.adk.workflow import Workflow

    def split(node_input: Any) -> list[str]:
        return ['one', 'two']

    worker, last = scripted(text_reply('w1'), text_reply('w2')), scripted(text_reply('Done.'))
    inner = Workflow(name='inner', edges=[('START', split, LlmAgent(name='worker', model=worker, parallel_worker=True))])
    engine = AdkEngine(Workflow(name='outer', edges=[('START', inner, LlmAgent(name='last', model=last))]),
                       answer_from=['last'])
    turn, _, _ = await run(engine)
    assert turn.status == 'done' and turn.text == 'Done.', turn.error
    assert sorted(_texts(request)[-1] for request in worker.requests) == ['one', 'two']
    for request in (*worker.requests, *last.requests):
        assert '<page_state>' in _texts(request)[0] and 'get_rows' in declared_tools(request)


async def test_a_workflow_with_a_loop_keeps_its_routes():
    from google.adk.events import Event
    from google.adk.workflow import Workflow

    draft = scripted(text_reply('Draft.'), text_reply('Better.'))
    rounds = []

    def check(node_input: Any) -> Event:
        rounds.append(node_input)
        return Event(route='again' if len(rounds) == 1 else 'done', output=node_input)

    writer, last = LlmAgent(name='writer', model=draft), LlmAgent(name='last', model=scripted(text_reply('Final.')))
    turn, _, _ = await run(AdkEngine(Workflow(name='loop', edges=[
        ('START', writer, check), (check, {'again': writer, 'done': last})]), answer_from=['last']))
    assert turn.status == 'done' and turn.text == 'Final.', turn.error
    assert len(draft.requests) == 2 and len(rounds) == 2


async def test_workflows_are_checked_for_images_like_agent_trees():
    from google.adk.workflow import Workflow

    def team(second: Any) -> AdkEngine:
        return AdkEngine(Workflow(name='team', edges=[
            ('START', LlmAgent(name='a', model='claude-opus-5-5'), LlmAgent(name='b', model=second))]))

    assert team('gemini-3.5-flash').image_family == 'claude'
    assert team(scripted()).image_family == ''
    assert isinstance(resolve_engine(team('gemini-3.5-flash').agent), AdkEngine), 'attach(engine=workflow) works'


@pytest.mark.allow_error_logs
async def test_model_errors_inside_a_workflow_become_safe_messages():
    from google.adk.workflow import Workflow
    from google.genai import errors

    failure = errors.ClientError(429, {'error': {'code': 429, 'message': 'internal detail secret', 'status': 'X'}})
    turn, _, _ = await run(AdkEngine(Workflow(name='team', edges=[
        ('START', LlmAgent(name='analyst', model=scripted(failure)))])))
    assert turn.status == 'error' and 'rate limiting' in turn.error and 'secret' not in turn.error


async def test_questions_do_not_repeat_the_deprecation_warning_of_your_agent():
    import warnings

    with pytest.warns(DeprecationWarning, match='SequentialAgent is deprecated'):
        pipeline = SequentialAgent(name='pipeline', sub_agents=[
            LlmAgent(name='analyst', model=scripted(text_reply('Hi.')))])
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        turn, _, _ = await run(AdkEngine(pipeline))
    assert turn.text == 'Hi.', turn.error
    assert not [str(w.message) for w in caught if 'Agent is deprecated' in str(w.message)]
