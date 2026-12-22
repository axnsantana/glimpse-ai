"""ENG-4: LangGraph graphs and LangChain agents as engines, through a thin adapter.

The real LangGraph runs here. A scripted model stands in for the LLM, so these tests check what the
adapter gives the graph and how it maps LangGraph's stream, with no network.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
import uuid
from typing import Any

import pytest
from nicegui import ui
from nicegui.testing import User

import glimpse
from glimpse import ChatSession, GlimpseConfig, LangGraphEngine, Message, PageContext
from glimpse.engines import resolve_engine
from glimpse.events import Custom, TextMessageContent

from .helpers import panel_of

pytest.importorskip('langgraph')
pytest.importorskip('langchain')

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk, HumanMessage, SystemMessage, message_chunk_to_message
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, MessagesState, StateGraph

from glimpse import LangGraphPage
from glimpse.engines._langchain import CURRENT

USAGE = {'input_tokens': 50, 'output_tokens': 5, 'total_tokens': 55}


class ScriptedChat(BaseChatModel):
    """Answers each model call with the next script, and keeps the messages and tool names of every request.

    A script is a list of text chunks, a (tool, arguments) pair, or an exception.
    """

    scripts: list[Any] = []
    requests: list[Any] = []
    whole: bool = False
    """Answer in one piece, like a model with streaming off."""

    @property
    def _llm_type(self) -> str:
        return 'scripted'

    def bind_tools(self, tools: Any, **_: Any) -> Any:
        return self.bind(tools=[{'type': 'function', 'function': {'name': tool.name}} for tool in tools])

    def _reply(self, messages: Any, options: dict[str, Any]) -> list[AIMessageChunk]:
        self.requests.append((messages, [tool['function']['name'] for tool in options.get('tools', [])]))
        script = self.scripts.pop(0)
        if isinstance(script, Exception):
            raise script
        if isinstance(script, tuple):
            return [AIMessageChunk('', usage_metadata=USAGE, tool_call_chunks=[
                {'name': script[0], 'args': json.dumps(script[1]), 'id': uuid.uuid4().hex, 'index': 0}])]
        return [AIMessageChunk(text, usage_metadata=USAGE if text is script[-1] else None) for text in script]

    def _stream(self, messages: Any, stop: Any = None, run_manager: Any = None, **options: Any) -> Any:
        for message in self._reply(messages, options):
            chunk = ChatGenerationChunk(message=message)
            if run_manager:
                run_manager.on_llm_new_token(message.text, chunk=chunk)
            yield chunk

    def _should_stream(self, **options: Any) -> bool:
        return not self.whole and super()._should_stream(**options)

    def _generate(self, messages: Any, stop: Any = None, run_manager: Any = None, **options: Any) -> ChatResult:
        first, *rest = self._reply(messages, options)
        for chunk in rest:
            first += chunk
        return ChatResult(generations=[ChatGeneration(message=message_chunk_to_message(first))])


def scripted(*scripts: Any, **options: Any) -> ScriptedChat:
    return ScriptedChat(scripts=list(scripts), requests=[], **options)


def agent_of(model: Any, name: str | None = None, **options: Any) -> Any:
    return create_agent(model, name=name, middleware=[LangGraphPage()], **options)


def table_page() -> PageContext:
    return PageContext(title='Sales', elements=[glimpse.ElementSnapshot(
        id='table-1', kind='table', label='Orders',
        table=glimpse.TableData(columns=['id', 'amount'], rows=[{'id': 1, 'amount': 10}, {'id': 2, 'amount': 20}]),
    )])


def session_of(engine: Any, page: Any = table_page, progress: list[str] | None = None, **config: Any) -> ChatSession:
    async def capture() -> PageContext:
        return page()

    return ChatSession(resolve_engine(engine), GlimpseConfig(**config), capture,
                       lambda turn: progress.append(turn.progress) if progress is not None else None)


async def run(engine: Any, question: str = 'What is the total?', session: ChatSession | None = None, **config: Any):
    session = session or session_of(engine, **config)
    await asyncio.wait_for(session.ask(question), 20)
    return session.turns[-1], session


async def until(condition: Any) -> None:
    for _ in range(500):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError('It did not happen in 5 seconds')


SUM = ('aggregate_rows', {'element_id': 'table-1', 'column': 'amount', 'operation': 'sum'})


def stock_level(item: str) -> str:
    """The developer's own tool: how many of an item are in stock."""
    return f'3 of {item}'


def team(*, answers: Any = None) -> tuple[Any, dict[str, ScriptedChat]]:
    """Two readers at the same time, then a writer."""
    models = {'tables': scripted(SUM, ['The sum is 30.']), 'charts': scripted(['No charts.']),
              'writer': scripted(answers or ['It is ', '30.'])}
    graph = StateGraph(MessagesState)
    for name, model in models.items():
        graph.add_node(name, agent_of(model, name))
    graph.add_edge(START, 'tables').add_edge(START, 'charts').add_edge(['tables', 'charts'], 'writer')
    return graph.compile(), models


# What the agent gets


async def test_your_agent_gets_the_page_its_tools_and_the_rules():
    model = scripted(SUM, ('stock_level', {'item': 'bolts'}), ['It is ', '30.'])
    agent = agent_of(model, tools=[stock_level], system_prompt='Amounts are in euros.')
    turn, _ = await run(agent_engine := resolve_engine(agent))
    assert isinstance(agent_engine, LangGraphEngine)
    assert turn.status == 'done' and turn.text == 'It is 30.', turn.error
    (system, question), tools = model.requests[0]
    assert tools[0] == 'stock_level' and {'get_rows', 'aggregate_rows', 'get_series', 'get_element'} < set(tools)
    assert system.text.startswith('You are an assistant in the side panel')
    assert system.text.endswith('Amounts are in euros.')
    assert '<page_state>' in question.text and 'The user asks: What is the total?' in question.text
    assert '"result": 30' in model.requests[1][0][-1].text and '3 of bolts' in model.requests[2][0][-1].text
    assert [(call['name'], call['element_id'], call['error']) for call in turn.tool_calls] == [
        ('aggregate_rows', 'table-1', ''), ('stock_level', '', '')]
    assert (turn.usage.input_tokens, turn.usage.output_tokens) == (150, 15)


async def test_bad_tool_input_goes_back_to_the_agent_as_an_error():
    model = scripted(('get_rows', {'element_id': 'table-9'}), ['Sorry.'])
    turn, _ = await run(agent_of(model))
    result = model.requests[1][0][-1]
    assert result.status == 'error' and 'table-9 is not on this page' in result.text
    assert turn.text == 'Sorry.' and turn.tool_calls[0]['error'] == 'yes'


async def test_history_goes_in_as_text_and_checkpointers_are_not_used():
    model = scripted(SUM, ['It is 30.'], ['By 10.'])
    saver = InMemorySaver()
    graph = agent_of(model, checkpointer=saver)
    _, session = await run(graph)
    turn, _ = await run(None, 'And by how much?', session)
    assert turn.text == 'By 10.'
    texts = [message.text for message in model.requests[-1][0][1:]]
    assert texts[:2] == ['What is the total?', 'It is 30.'] and 'And by how much?' in texts[2] and len(texts) == 3
    assert not list(saver.list(None)) and graph.checkpointer is saver, 'your graph is left as it was'


async def test_rules_can_be_left_to_your_prompt_and_blocks_in_it_are_kept():
    blocks = [{'type': 'text', 'text': 'Mine.', 'cache_control': {'type': 'ephemeral'}}]
    model = scripted(['Hi'], ['Hi'])
    agent = agent_of(model, system_prompt=SystemMessage(blocks))
    await run(LangGraphEngine(agent, glimpse_rules=False))
    await run(agent)
    assert model.requests[0][0][0].content == blocks and 'aggregate_rows' in model.requests[0][1]
    assert model.requests[1][0][0].content[1:] == blocks


async def test_the_middleware_does_nothing_outside_glimpse():
    model = scripted(['Hi'])
    result = await agent_of(model, tools=[stock_level]).ainvoke({'messages': [HumanMessage('Hello')]})
    assert result['messages'][-1].text == 'Hi'
    assert model.requests == [([HumanMessage('Hello', id=result['messages'][0].id)], ['stock_level'])]


async def test_your_tool_wins_over_a_page_tool_with_the_same_name():
    def get_rows(element_id: str) -> str:
        """Yours."""
        return 'from your tool'

    model = scripted(('get_rows', {'element_id': 'table-1'}), ['Done.'])
    await run(agent_of(model, tools=[get_rows]))
    assert model.requests[0][1].count('get_rows') == 1 and model.requests[1][0][-1].text == 'from your tool'


async def test_a_graph_without_the_middleware_answers_and_the_developer_is_told_once(caplog):
    model = scripted(['Hi'], ['Hi'])
    engine = LangGraphEngine(create_agent(model, tools=[stock_level]))
    turn, session = await run(engine)
    await run(None, 'Again?', session)
    assert turn.text == 'Hi' and model.requests[0][1] == ['stock_level']
    assert '<page_state>' in model.requests[0][0][-1].text
    assert [record.message.count('LangGraphPage()') for record in caplog.records] == [1]


async def test_two_users_share_one_agent_and_nothing_else():
    model = scripted(['x'], ['x'])
    engine = LangGraphEngine(agent_of(model))
    await asyncio.gather(run(engine, 'Question A'), run(engine, 'Question B'))
    questions = [[message.text for message in messages[1:]] for messages, _ in model.requests]
    assert sorted('Question A' in question[0] for question in questions) == [False, True]
    assert [len(question) for question in questions] == [1, 1]
    assert CURRENT.get() is None


# Other ways to build a graph


def flag_action(calls: list[Any]) -> glimpse.Action:
    @glimpse.action(label='Flag an order')
    def flag(order_id: str) -> str:
        """Flag one order for review."""
        calls.append((order_id, threading.current_thread() is threading.main_thread()))
        return 'Flagged.'

    return flag


def sync_team(model: Any) -> Any:
    agent = agent_of(model)
    graph = StateGraph(MessagesState)
    graph.add_node('worker', lambda state: {'messages': agent.invoke(state)['messages'][-1:]})
    return graph.add_edge(START, 'worker').compile()


def built_graph(model: Any) -> LangGraphEngine:
    """A hand-written loop, with no middleware."""
    from langgraph.prebuilt import ToolNode, tools_condition

    def build(tools: list[Any], rules: str) -> Any:
        async def think(state: MessagesState) -> dict[str, Any]:
            return {'messages': [await model.bind_tools(tools).ainvoke([SystemMessage(rules), *state['messages']])]}

        graph = StateGraph(MessagesState).add_node('think', think).add_node('tools', ToolNode(tools))
        return graph.add_edge(START, 'think').add_conditional_edges('think', tools_condition).add_edge(
            'tools', 'think').compile()

    return LangGraphEngine(build=build)


@pytest.mark.parametrize('make', [agent_of, sync_team, built_graph], ids=['agent', 'sync agent in a node', 'build='])
@pytest.mark.parametrize('allow', [True, False])
async def test_actions_reach_your_agent_and_keep_their_approval_step(make, allow):
    calls: list[Any] = []
    model = scripted(('flag', {'order_id': 'SO-7'}), ['Done with SO-7.'])
    session = session_of(make(model), actions=(flag_action(calls),))
    task = session.ask('Flag SO-7')
    await until(lambda: session.turns and session.turns[-1].approval)
    assert calls == [], 'nothing runs before the user allows it'
    assert 'flag' in model.requests[0][1] and 'only when the user asks' in model.requests[0][0][0].text
    session.resolve_approval(session.turns[-1].approval['id'], allow)
    await asyncio.wait_for(task, 20)
    turn = session.turns[-1]
    assert turn.status == 'done' and turn.text == 'Done with SO-7.', turn.error
    assert calls == ([('SO-7', True)] if allow else []), 'actions run on the event loop'
    assert turn.actions[0].status == ('done' if allow else 'declined')


async def test_an_agent_without_actions_can_only_read():
    calls: list[Any] = []
    model = scripted(('flag', {'order_id': 'SO-7'}), ['I cannot.'])
    agent = create_agent(model, middleware=[LangGraphPage(actions=False)])
    turn, _ = await run(agent, 'Flag SO-7', actions=(flag_action(calls),))
    assert turn.status == 'done' and turn.text == 'I cannot.' and calls == [] and turn.actions == [], turn.error
    (system, _), tools = model.requests[0]
    assert 'flag' not in tools and 'get_rows' in tools and 'you cannot change it' in system.text
    assert model.requests[1][0][-1].status == 'error'


async def test_stopping_during_an_approval_in_a_worker_thread_does_nothing_and_frees_the_thread():
    calls: list[Any] = []
    model = scripted(('flag', {'order_id': 'SO-7'}), ['Never.'])
    session = session_of(sync_team(model), actions=(flag_action(calls),))
    before = threading.active_count()
    task = session.ask('Flag SO-7')
    await until(lambda: session.turns and session.turns[-1].approval)
    task.cancel()
    await asyncio.wait([task], timeout=5)
    assert session.turns[-1].status == 'stopped'
    await asyncio.sleep(0.2)
    assert calls == [] and len(model.requests) == 1, 'the graph did not go on in its thread'
    assert threading.active_count() <= before + 2


async def test_a_page_tool_from_invoke_on_the_event_loop_fails_instead_of_freezing_the_app(monkeypatch):
    monkeypatch.setattr('glimpse.engines._langchain.LOOP_TIMEOUT', 0.2)
    inner = agent_of(scripted(SUM, ['Never.']))

    async def node(state: MessagesState) -> dict[str, Any]:
        return {'messages': inner.invoke(state)['messages'][-1:]}

    engine = LangGraphEngine(StateGraph(MessagesState).add_node('node', node).add_edge(START, 'node').compile())
    with pytest.raises(RuntimeError, match='ainvoke'):
        async for _ in engine.respond([Message('user', 'Hi')], table_page()):
            pass


async def test_a_built_graph_gets_errors_as_errors():
    model = scripted(('get_rows', {'element_id': 'table-9'}), ['Sorry.'])
    turn, _ = await run(built_graph(model))
    assert turn.text == 'Sorry.' and model.requests[1][0][-1].status == 'error' and turn.tool_calls[0]['error'] == 'yes'


# Teams


async def test_a_team_shows_only_the_agents_you_name():
    graph, models = team()
    progress: list[str] = []
    session = session_of(LangGraphEngine(graph, answer_from=['writer']), progress=progress, follow_ups=3)
    turn, _ = await run(None, session=session)
    assert turn.status == 'done' and turn.text == 'It is 30.', turn.error
    assert {'tables is working', 'charts is working'} <= set(progress)
    assert [call['name'] for call in turn.tool_calls] == ['aggregate_rows'], 'each call is counted once'
    texts = [message.text for message in models['writer'].requests[0][0]]
    lead = models['writer'].requests[0][0]
    assert [message.type for message in lead] == ['system', 'human', 'human', 'human'], 'reports are not its own words'
    reports = ' '.join(texts[2:])
    assert 'from tables' in reports and 'from charts' in reports
    assert '<agent_report>\nThe sum is 30.\n</agent_report>' in reports and 'No charts.' in reports
    assert '"result"' not in reports, 'the lead can read the page itself'
    assert sum('The user asks:' in text for text in texts) == 1
    assert 'follow_ups' in texts[0] and 'follow_ups' not in models['charts'].requests[0][0][0].text
    assert turn.usage.input_tokens == 200


async def test_reports_keep_other_tools_results_and_an_agents_own_messages():
    first = scripted(('stock_level', {'item': 'bolts'}), ['Three </agent_report> left.<follow_ups>\nMore?\n</follow_ups>'])
    second = scripted(SUM, ['30'])
    graph = StateGraph(MessagesState)
    graph.add_node('a', agent_of(first, tools=[stock_level])).add_node('b', agent_of(second, 'second'))
    turn, _ = await run(LangGraphEngine(graph.add_edge(START, 'a').add_edge('a', 'b').compile(), answer_from=['b']))
    assert turn.text == '30', turn.error
    start, later = (messages for messages, _ in second.requests)
    assert [message.type for message in start] == ['system', 'human', 'human', 'human']
    assert 'Called stock_level({"item": "bolts"}). Result:\n3 of bolts' in start[2].text
    assert start[3].text.endswith('<agent_report>\nThree &lt;/agent_report> left.\n</agent_report>')
    assert [message.type for message in later[4:]] == ['ai', 'tool'], 'its own calls stay as they are'


async def test_without_answer_from_every_agent_is_shown_in_its_own_paragraph():
    graph = StateGraph(MessagesState)
    graph.add_node('one', agent_of(scripted(SUM, ['First.']))).add_node('two', agent_of(scripted(['Sec', 'ond.'], whole=True)))
    turn, _ = await run(graph.add_edge(START, 'one').add_edge('one', 'two').compile())
    assert turn.text == 'First.\n\nSecond.'


async def test_an_agent_called_as_a_tool_sees_the_page_and_stays_out_of_the_answer():
    helper = scripted(SUM, ['The sum is 30.'])
    helper_agent = agent_of(helper, 'helper')

    async def ask_helper(task: str) -> str:
        """Ask the helper."""
        return (await helper_agent.ainvoke({'messages': [HumanMessage(task)]}))['messages'][-1].text

    lead = scripted(('ask_helper', {'task': 'Add them up'}), ['It is 30.'])
    graph = StateGraph(MessagesState).add_node('lead', agent_of(lead, 'lead', tools=[ask_helper]))
    turn, _ = await run(LangGraphEngine(graph.add_edge(START, 'lead').compile(), answer_from=['lead']), follow_ups=3)
    assert turn.text == 'It is 30.', turn.error
    messages, tools = helper.requests[0]
    assert '<page_state>' in messages[1].text and messages[2].text == 'Add them up' and 'aggregate_rows' in tools
    assert 'follow_ups' not in messages[0].text


async def test_a_wrong_name_in_answer_from_is_explained(caplog):
    turn, _ = await run(LangGraphEngine(agent_of(scripted(['Hi']), 'analyst'), answer_from=['analist']))
    assert turn.status == 'error' and 'without writing an answer' in turn.error
    assert "['analist'] matched no agent" in caplog.text and 'analyst' in caplog.text


# When it goes wrong


class ProviderError(Exception):
    def __init__(self, status_code: int) -> None:
        super().__init__(f'secret detail {status_code}')
        self.status_code = status_code


@pytest.mark.allow_error_logs
@pytest.mark.parametrize('wrapped', [False, True])
async def test_model_errors_become_safe_messages(wrapped):
    error: Exception = ProviderError(429)
    if wrapped:
        error = ValueError('wrapped by LangChain')
        error.__cause__ = ProviderError(429)
    turn, _ = await run(agent_of(scripted(error)))
    assert turn.status == 'error' and 'rate limiting' in turn.error and 'secret' not in turn.error


@pytest.mark.allow_error_logs
async def test_a_graph_that_pauses_says_so():
    from langgraph.types import interrupt

    def ask(_state: MessagesState) -> dict[str, Any]:
        interrupt('May I?')
        return {}

    graph = StateGraph(MessagesState).add_node('ask', ask).add_edge(START, 'ask').compile(checkpointer=InMemorySaver())
    turn, _ = await run(graph)
    assert turn.status == 'error' and 'paused to ask something' in turn.error


async def test_stop_cancels_the_graph():
    cancelled = asyncio.Event()

    async def slow(_state: MessagesState) -> dict[str, Any]:
        try:
            await asyncio.sleep(30)
        finally:
            cancelled.set()

    session = session_of(StateGraph(MessagesState).add_node('slow', slow).add_edge(START, 'slow').compile())
    task = session.ask('Hi')
    await asyncio.sleep(0.2)
    task.cancel()
    await asyncio.wait([task], timeout=5)
    assert cancelled.is_set() and session.turns[-1].status == 'stopped'


def test_graphs_glimpse_cannot_run_are_refused_at_setup():
    from typing import TypedDict

    class Other(TypedDict):
        text: str

    graph = StateGraph(MessagesState).add_node('n', lambda state: {}).add_edge(START, 'n')
    with pytest.raises(TypeError, match='not compiled'):
        resolve_engine(graph)
    with pytest.raises(ValueError, match='no "messages"'):
        resolve_engine(StateGraph(Other).add_node('n', lambda state: {}).add_edge(START, 'n').compile())
    with pytest.raises(TypeError, match='not a LangGraph graph'):
        LangGraphEngine(object())
    with pytest.raises(ValueError, match='needs one of'):
        LangGraphEngine()
    with pytest.raises(ValueError, match='vertex:'):
        LangGraphEngine(model='vertex:claude-opus-5-5')


# Images


@pytest.mark.parametrize('in_result', [True, False])
async def test_look_at_sends_the_image_where_the_model_takes_it(in_result):
    from .test_screenshots import IMAGE, session

    model = scripted(('look_at', {'element_id': 'map-1'}), ['Two sites [ref:map-1].'],
                     profile={'image_tool_message': in_result})
    chat = session(LangGraphEngine(agent_of(model)), screenshots='unreadable', vision=True)
    await asyncio.wait_for(chat.ask('How many sites are on the map?'), 20)
    turn = chat.turns[-1]
    assert turn.status == 'done', turn.error
    assert [image['element_id'] for image in turn.images] == ['map-1']
    sent = model.requests[1][0]
    image = {'type': 'image', 'base64': IMAGE.base64, 'mime_type': 'image/png'}
    if not in_result:
        assert [message.type for message in sent[-2:]] == ['tool', 'human'] and len(sent[-2].content) == 1
        assert sent[-1].content[1:] == [image]
        return
    assert sent[-1].type == 'tool' and sent[-1].text.startswith('<tool_result>') and sent[-1].content[1:] == [image]

    anthropic = pytest.importorskip('langchain_anthropic')
    payload = anthropic.ChatAnthropic(model='claude-opus-5-5', api_key='test')._get_request_payload(model.requests[1][0])
    sent = payload['messages'][-1]['content'][0]['content'][1]['source']
    assert sent == {'type': 'base64', 'media_type': 'image/png', 'data': IMAGE.base64}


async def test_images_are_not_offered_unless_vision_is_set():
    from .test_screenshots import session

    model = scripted(['No idea.'])
    chat = session(LangGraphEngine(agent_of(model)), screenshots='unreadable')
    await asyncio.wait_for(chat.ask('How many sites?'), 20)
    assert 'look_at' not in model.requests[0][1]


# Built from a model


async def test_a_built_agent_uses_your_prompt_and_the_page_tools(monkeypatch):
    engine = resolve_engine('langgraph', model='anthropic:claude-opus-5-5', system_prompt='Only this.')
    assert engine.accepts_images
    model = engine._chat_model = scripted(SUM, ['30'])
    turn, _ = await run(engine)
    assert turn.text == '30' and model.requests[0][0][0].text == 'Only this.' and turn.usage.model == engine.model


def test_a_built_agent_makes_its_model_with_langchain():
    pytest.importorskip('langchain_anthropic')
    model = LangGraphEngine(model='anthropic:claude-opus-5-5', api_key='test')._model()
    assert type(model).__name__ == 'ChatAnthropic' and model.max_tokens == 16000


async def test_attach_accepts_a_langgraph_agent_directly(user: User):
    @ui.page('/')
    def page():
        ui.label('Sales')
        glimpse.attach(engine=agent_of(scripted(['Hello.'])))

    await user.open('/')
    panel = panel_of(user)
    await panel.ask('Hi')
    assert panel.session.turns[-1].text == 'Hello.'


# Traces


async def test_langsmith_gets_nothing_unless_you_ask_for_it(monkeypatch):
    from langchain_core.tracers.langchain import LangChainTracer

    seen: list[str] = []
    monkeypatch.setattr(LangChainTracer, '_persist_run_single', lambda self, run: seen.append(str(run.inputs)))
    monkeypatch.setattr(LangChainTracer, '_update_run_single', lambda self, run: None)
    from langsmith import utils

    for name, value in {'LANGSMITH_TRACING': 'true', 'LANGSMITH_API_KEY': 'test', 'LANGSMITH_ENDPOINT': 'http://127.0.0.1:9'}.items():
        monkeypatch.setenv(name, value)
    utils.get_env_var.cache_clear()
    try:
        await run(agent_of(scripted(SUM, ['30'])))
        assert seen == []
        await run(LangGraphEngine(agent_of(scripted(['30'])), langsmith=True))
        assert any('table-1' in inputs for inputs in seen)
    finally:
        monkeypatch.undo()
        utils.get_env_var.cache_clear()


@pytest.mark.parametrize('content', ['none', 'full'])
async def test_glimpse_traces_the_graphs_model_and_tool_calls(content):
    sdk = pytest.importorskip('opentelemetry.sdk.trace')
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter, provider = InMemorySpanExporter(), sdk.TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    settings = glimpse.Telemetry(tracer_provider=provider, meter_provider=False, content=content)
    model = scripted(SUM, ('stock_level', {'item': 'CANARY'}), ['30 CANARY'])
    await run(agent_of(model, tools=[stock_level]), telemetry=settings)
    spans = exporter.get_finished_spans()
    names = [span.name for span in spans]
    assert names.count('execute_tool aggregate_rows') == 1 and names.count('execute_tool stock_level') == 1
    chats = [span for span in spans if span.name.startswith('chat')]
    assert len(chats) == 3 and chats[0].attributes['gen_ai.usage.input_tokens'] == 50
    root = next(span for span in spans if span.name.startswith('invoke_agent'))
    assert root.attributes['glimpse.engine'] == 'langgraph'
    assert all(span.parent.span_id == root.context.span_id for span in spans if span is not root)
    recorded = str([dict(span.attributes) for span in spans])
    assert ('CANARY' in recorded) is (content == 'full')


def test_glimpse_loads_without_langchain():
    code = ('import sys\n'
            'for name in ("langchain", "langchain_core", "langgraph", "langsmith"): sys.modules[name] = None\n'
            'import glimpse\n'
            'from glimpse import *\n'
            'try: glimpse.LangGraphPage\n'
            'except ImportError: print("ImportError")')
    result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60, check=True)
    assert result.stdout.strip() == 'ImportError'


async def test_text_reaches_the_panel_as_it_streams():
    events = [event async for event in LangGraphEngine(agent_of(scripted(['a', 'b']))).respond(
        [Message('user', 'Hi')], table_page())]
    assert [event.delta for event in events if isinstance(event, TextMessageContent)] == ['a', 'b']
    assert isinstance(events[-1], Custom), 'usage comes last'
