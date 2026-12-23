"""LangGraph and LangChain agents as Glimpse engines, through a thin adapter (ENG-4).

    agent = create_agent(model, tools=[...], middleware=[glimpse.LangGraphPage()])
    glimpse.attach(engine=agent)

A compiled graph has its tools and prompts fixed inside, and no public way to add more. So the developer
leaves a place for the page, in one of two ways:

- LangGraphPage, a middleware for create_agent, adds the page tools and rules to each model call.
- LangGraphEngine(build=...) calls the developer's function with the page tools, to build the graph for each question.

A graph with neither still answers from the page state in the question, without tools or actions.

Glimpse keeps the history and budgets it, so the graph runs without its checkpointer, and nothing about a
session is kept between questions (SEC-1). LangGraph is an optional extra, imported only when this engine is
used (NFR-1). No LangGraph type reaches the panel.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from typing import Any

from .. import telemetry
from ..engine import EngineError, Message
from ..events import EngineEvent, StepStarted, TextMessageContent, ToolCallEnd, ToolCallResult, ToolCallStart, Usage, usage_event
from ..page import PageContext
from ..prompt import default_system_prompt, user_turn
from ._agents import ToolBudget, safe_error
from .direct import google_cloud, image_family, parse_model, tool_call_record, tool_schemas_text

log = logging.getLogger('glimpse')

AGENT_NAME = 'glimpse_assistant'
INSTALL_MESSAGE = 'LangGraph is not installed on the server. Run: pip install "glimpse-ai[langgraph]"'
PAUSED_MESSAGE = 'The assistant paused to ask something, which this panel cannot show.'
# Each provider: the package that LangChain needs for it, and the name init_chat_model knows it by.
PROVIDERS = (('anthropic', 'langchain-anthropic', 'anthropic'), ('openai', 'langchain-openai', 'openai'),
             ('gemini', 'langchain-google-genai', 'google_genai'), ('vertex', 'langchain-google-genai', 'google_genai'))


def is_langgraph(value: Any) -> bool:
    """True for a compiled LangGraph graph, which is what create_agent returns, or one still to be compiled."""
    return any(cls.__module__.startswith('langgraph.') and cls.__name__ in ('Pregel', 'StateGraph')
               for cls in type(value).__mro__)


class LangGraphEngine:
    """Runs a LangGraph graph for each question, with the page's tools.

    :param graph: your compiled graph, or the agent create_agent returned. Its state needs a "messages" key. Give
        each agent in it middleware=[glimpse.LangGraphPage()] to let it use the page tools and actions
    :param build: instead of graph, a function (tools, rules) that returns the compiled graph, for agents that take no
        middleware. It runs for each question, with the page tools as LangChain tools and Glimpse's rules as text for
        your prompt. Create models and clients outside it
    :param model: instead of graph, a model for Glimpse to build one agent from: "anthropic:claude-opus-5-5",
        "openai:gpt-5", "gemini:gemini-flash-latest" or "vertex:gemini-flash-latest"
    :param system_prompt: the built agent's system prompt. Default: Glimpse's own prompt
    :param project: the Google Cloud project for vertex: models, instead of GOOGLE_CLOUD_PROJECT
    :param location: the Vertex AI location, instead of GOOGLE_CLOUD_LOCATION. Default "global"
    :param api_key: a key for the built agent's model, instead of its environment variable
    :param glimpse_rules: let LangGraphPage add Glimpse's rules for page data in front of each agent's system prompt
    :param answer_from: names of the agents or graph nodes whose text is the answer. Others show as progress only.
        Default: every agent's text is shown
    :param langsmith: let LangSmith trace the questions, when your app has it on. Its traces hold the page text, the
        question and the answer, so it is off by default
    :param max_output_tokens: for a built agent
    """

    def __init__(
        self,
        graph: Any = None,
        *,
        build: Callable[[list[Any], str], Any] | None = None,
        model: str | None = None,
        system_prompt: str | Callable[[PageContext], str] | None = None,
        project: str | None = None,
        location: str | None = None,
        api_key: str | None = None,
        glimpse_rules: bool = True,
        answer_from: tuple[str, ...] | list[str] | None = None,
        langsmith: bool = False,
        max_output_tokens: int = 16000,
    ) -> None:
        if sum(value is not None for value in (graph, build, model)) != 1:
            raise ValueError('LangGraphEngine needs one of a graph, build= or model=.')
        if graph is not None:
            _check_graph(graph)
        if model is not None:
            provider, name = parse_model(model)
            if provider not in [known for known, *_ in PROVIDERS] or (provider == 'vertex' and name.startswith('claude')):
                raise ValueError('LangGraphEngine builds agents for anthropic:, openai: and gemini: models, and Gemini on '
                                 f'vertex:, not {model!r}. For others, pass your own agent.')
        self.graph = graph
        self.build = build
        self.model = model
        self.system_prompt = system_prompt
        self.project = project
        self.location = location
        self.api_key = api_key
        self.glimpse_rules = glimpse_rules
        self.answer_from = (answer_from,) if isinstance(answer_from, str) else tuple(answer_from or ()) or None
        self.langsmith = langsmith
        self.max_output_tokens = max_output_tokens
        self._chat_model: Any = None
        """The model of a built agent, kept so that its client is reused. It holds no session data."""
        self._warned = False

    def _instruction(self, page: PageContext) -> str:
        if callable(self.system_prompt):
            return self.system_prompt(page)
        return default_system_prompt(page) if self.system_prompt is None else self.system_prompt

    def system_for(self, page: PageContext) -> str:
        """The built agent's system prompt. Your own graph does not say which prompts it uses, so "" for it."""
        return self._instruction(page) if self.model is not None else ''

    @property
    def accepts_images(self) -> bool:
        """Whether the look_at tool can be offered. A compiled graph does not say which models it uses, so for your own,
        pass vision=True on attach()."""
        return bool(image_family(self.model))

    def overhead_text(self, page: PageContext) -> str:
        """The rules and tools Glimpse adds, so the budget can count them. A graph's own prompts cannot be read."""
        if self.model is not None:
            text = self._instruction(page)
        else:
            text = default_system_prompt(page) if self.glimpse_rules else ''
        return text + tool_schemas_text(page)

    def _model(self) -> Any:
        if self._chat_model is None:
            from langchain.chat_models import init_chat_model

            provider, name = parse_model(self.model)
            package, langchain_name = next((package, known) for key, package, known in PROVIDERS if key == provider)
            options: dict[str, Any] = {'max_tokens': self.max_output_tokens}
            if provider == 'vertex':
                cloud = google_cloud(self.project, self.location)
                options.update(vertexai=True, project=cloud.project, location=cloud.location)
            elif self.api_key:
                options['api_key'] = self.api_key
            try:
                self._chat_model = init_chat_model(name, model_provider=langchain_name, **options)
            except ImportError as error:
                raise EngineError(f'{package} is not installed on the server. Run: pip install {package}') from error
        return self._chat_model

    def _graph_for(self, page: PageContext, tools: list[Any]) -> Any:
        if self.graph is not None:
            graph = self.graph
        elif self.build is not None:
            graph = self.build(tools, default_system_prompt(page))
            _check_graph(graph)
        else:
            from langchain.agents import create_agent

            graph = create_agent(self._model(), tools=tools, system_prompt=self._instruction(page), name=AGENT_NAME)
        # Glimpse sends the history itself, so a checkpointer would keep a second copy of every page it saw.
        return graph.copy({'checkpointer': None})

    async def respond(self, messages: list[Message], page: PageContext) -> AsyncIterator[EngineEvent]:
        import asyncio

        try:
            from langchain_core.messages import AIMessage, HumanMessage
            from langsmith import tracing_context

            from ._langchain import CURRENT, PageRequest, TraceHandler, page_tools
        except ImportError as error:
            raise EngineError(INSTALL_MESSAGE) from error

        # Earlier turns go in as text only, like the other engines. The page goes in the last message.
        # The ids tell these messages apart from what the graph adds.
        conversation = [(HumanMessage if message.role == 'user' else AIMessage)(message.content, id=str(uuid.uuid4()))
                        for message in messages[:-1]]
        conversation.append(HumanMessage(user_turn(page, messages[-1].content), id=str(uuid.uuid4())))
        request = PageRequest(page, conversation, ToolBudget(page.report.remaining or 0), asyncio.get_running_loop(),
                              glimpse_rules=self.glimpse_rules, answer_from=self.answer_from)
        graph = self._graph_for(page, page_tools(request))
        trace = telemetry.current()
        handler = TraceHandler(trace, {tool.name for tool in page.tools}) if trace is not None else None
        # A subgraph may have a checkpointer of its own, which needs a thread. A new one each time shares nothing.
        config: dict[str, Any] = {'configurable': {'thread_id': str(uuid.uuid4())}}
        if handler is not None:
            config['callbacks'] = [handler]
        mapper = _EventMapper(self.answer_from, self.model or getattr(graph, 'name', '') or 'langgraph',
                              {message.id for message in conversation})
        token = CURRENT.set(request)
        try:
            with tracing_context(enabled=None if self.langsmith else False):
                stream = graph.astream({'messages': conversation}, config, stream_mode=['messages', 'updates'],
                                       subgraphs=True, version='v2')
                async with aclosing(stream) as parts:
                    async for part in parts:
                        for event in mapper.map(part['type'], part['data']):
                            yield event
        except EngineError:
            raise
        except Exception as error:
            safe = safe_error(error, 'LangGraph')
            if safe is None:
                raise
            raise safe from error
        finally:
            CURRENT.reset(token)
            request.close()
            if handler is not None:
                handler.close()
        self._warn(request, mapper)
        yield mapper.usage()

    def _warn(self, request: Any, mapper: _EventMapper) -> None:
        """Tell the developer once about a setup that runs, but cannot do what they expect."""
        if self._warned:
            return
        if self.graph is not None and not request.connected:
            self._warned = True
            log.warning('Glimpse: no agent in the LangGraph graph uses the page tools%s, so answers come from the page '
                        'summary alone, without Glimpse\'s rules for page data. Add middleware=[glimpse.LangGraphPage()] '
                        'to create_agent, or pass glimpse.LangGraphEngine(build=...).',
                        ' or actions' if request.page.actions else '')
        elif self.answer_from and mapper.hidden and not mapper.showed:
            self._warned = True
            log.warning('Glimpse: answer_from=%s matched no agent that wrote text, so the answer is empty. The agents that '
                        'did are: %s', list(self.answer_from), ', '.join(sorted(mapper.hidden)))


def _check_graph(graph: Any) -> None:
    if not is_langgraph(graph):
        raise TypeError(f'{graph!r} is not a LangGraph graph. Pass a compiled graph or an agent from create_agent.')
    if not hasattr(graph, 'astream'):
        raise TypeError('The LangGraph graph is not compiled. Pass graph.compile().')
    if 'messages' not in graph.channels:
        raise ValueError('The LangGraph graph has no "messages" in its state, which is where Glimpse puts the page and '
                         'the question. Use MessagesState, or add a "messages" key.')


class _EventMapper:
    """Turns LangGraph's stream into Glimpse events, so no LangGraph type reaches the panel."""

    def __init__(self, answer_from: tuple[str, ...] | None, model: str, sent: set[str]) -> None:
        self.answer_from = answer_from
        self.model = model
        self.input_tokens = 0
        self.output_tokens = 0
        self.sent = sent
        """Ids of the messages Glimpse sent, which come back in some updates."""
        self.calls: dict[str, tuple[str, Any]] = {}
        self.finished: set[str] = set()
        self.last_author = ''
        self.text_author: str | None = None
        self.showed = False
        self.hidden: set[str] = set()

    def map(self, kind: str, data: Any) -> list[EngineEvent]:
        if kind == 'messages':
            return self._message(*data)
        if '__interrupt__' in data:
            log.error('The LangGraph graph called interrupt(), which Glimpse does not support. Use a page action, which '
                      'asks the user in the panel. The interrupt was: %s', data['__interrupt__'])
            raise EngineError(PAUSED_MESSAGE)
        out: list[EngineEvent] = []
        for message in (message for update in data.values() for message in _messages_in(update)):
            out += self._update(message)
        return out

    def _message(self, message: Any, metadata: dict[str, Any]) -> list[EngineEvent]:
        """Text as the model writes it. LangGraph sends a message once: in chunks, or whole."""
        from langchain_core.messages import AIMessage

        from ._langchain import agent_names, is_shown

        if not isinstance(message, AIMessage) or message.id in self.sent:
            return []
        if usage := message.usage_metadata:
            self.input_tokens += usage.get('input_tokens', 0)
            self.output_tokens += usage.get('output_tokens', 0)
        if metadata.get('lc_source'):
            return []  # LangChain's own model calls, such as summarizing the conversation.
        out: list[EngineEvent] = []
        author = agent_names(metadata)[0]
        shown = is_shown(metadata, self.answer_from)
        if author != self.last_author:
            self.last_author = author
            if not shown:
                out.append(StepStarted(f'{author} is working'))
        if any(isinstance(block, dict) and block.get('type') in ('thinking', 'reasoning')
               for block in (message.content if isinstance(message.content, list) else ())):
            out.append(StepStarted('Thinking'))
        text = str(message.text)
        if not text:
            return out
        if not shown:
            self.hidden.add(author)
            return out
        self.showed = True
        if self.text_author is not None and author != self.text_author:
            text = '\n\n' + text  # Text from a second agent starts on a new paragraph.
        self.text_author = author
        return [*out, TextMessageContent(text)]

    def _update(self, message: Any) -> list[EngineEvent]:
        """Tool calls and their results. A graph repeats what its subgraphs added, so each call counts once."""
        from langchain_core.messages import AIMessage, ToolMessage

        out: list[EngineEvent] = []
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                call_id = call['id'] or call['name']
                if call_id not in self.calls:
                    self.calls[call_id] = (call['name'], call['args'])
                    self.text_author = None  # Text before a tool call is not part of the answer.
                    out.append(ToolCallStart(call_id, call['name']))
        elif isinstance(message, ToolMessage) and message.tool_call_id not in self.finished:
            call_id = message.tool_call_id
            self.finished.add(call_id)
            name, arguments = self.calls.get(call_id, (message.name or '', {}))
            text = str(message.text) or json.dumps(message.content, default=str)
            out += [ToolCallEnd(call_id), ToolCallResult(call_id, text),
                    tool_call_record(name, arguments, message.status == 'error'), StepStarted('Thinking')]
        return out

    def usage(self) -> EngineEvent:
        return usage_event(Usage(input_tokens=self.input_tokens, output_tokens=self.output_tokens, model=self.model))


def _messages_in(update: Any) -> list[Any]:
    """The messages one node added. A node may return several updates, and one message or a list."""
    if isinstance(update, list | tuple):
        return [message for item in update for message in _messages_in(item)]
    found = update.get('messages') if isinstance(update, dict) else None
    found = getattr(found, 'value', found)  # Overwrite(...), which replaces the state's messages.
    return list(found) if isinstance(found, list | tuple) else [found] if found is not None else []
