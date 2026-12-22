"""Google ADK agents as Glimpse engines, through a thin adapter (ENG-4).

Pass your own agent, or let Glimpse build a single LlmAgent from a model string:

    glimpse.attach(engine=my_adk_agent)                          # your agent, tools and callbacks
    glimpse.attach(engine=glimpse.AdkEngine(model='vertex:gemini-flash-latest', project='my-project'))

For each question the adapter clones the agent, adds the page's read-only tools and the
Glimpse rules for untrusted page data to every LlmAgent in it, and runs it in a new in-memory
ADK session filled with the conversation so far. Glimpse keeps the history and budgets it, so
nothing about a session is kept between questions and the engine stays safe to share (SEC-1).

ADK is an optional extra, imported only when this engine answers (NFR-1). No ADK type reaches
the panel: the adapter maps ADK events onto Glimpse events.
"""

from __future__ import annotations

import inspect
import json
import logging
import warnings
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from dataclasses import replace
from typing import Any

from .. import telemetry
from ..engine import EngineError, Message
from ..events import EngineEvent, StepStarted, TextMessageContent, ToolCallEnd, ToolCallResult, ToolCallStart, Usage, usage_event
from ..images import ToolResult, image_tokens
from ..page import PageContext
from ..prompt import default_system_prompt, tool_result_block, user_turn
from ..tokens import estimate_tokens, truncate_to_tokens
from ..tools import Tool, ToolInputError
from .direct import (
    MAX_TOOL_RESULT_TOKENS,
    google_auth_error,
    google_cloud,
    image_family,
    parse_model,
    tool_call_record,
    tool_schemas_text,
)

log = logging.getLogger('glimpse')

APP_NAME = 'glimpse'
USER_ID = 'glimpse-user'
AGENT_NAME = 'glimpse_assistant'
INSTALL_MESSAGE = 'Google ADK is not installed on the server. Run: pip install google-adk'


def is_adk_agent(value: Any) -> bool:
    """True for an ADK agent or Workflow, checked without importing ADK."""
    return any(cls.__module__.startswith('google.adk.') and cls.__name__ in ('BaseAgent', 'Workflow')
               for cls in type(value).__mro__)


class AdkEngine:
    """Runs a Google ADK agent for each question, with the page's tools.

    :param agent: your ADK agent, any BaseAgent, or an ADK Workflow. Leave it out to have Glimpse build one LlmAgent from model
    :param model: for a built agent, "vertex:gemini-flash-latest", "vertex:claude-opus-5-5",
        "gemini:gemini-flash-latest" or "anthropic:claude-opus-5-5"
    :param system_prompt: the built agent's instruction. Default: Glimpse's own prompt
    :param project: the Google Cloud project for vertex: models, instead of GOOGLE_CLOUD_PROJECT
    :param location: the Vertex AI location, instead of GOOGLE_CLOUD_LOCATION. Default "global"
    :param api_key: a key for gemini: or anthropic: models, instead of their environment variables
    :param glimpse_rules: add Glimpse's rules for page data in front of the instruction of every LlmAgent
        in your agent. Your instruction is kept after them. Built agents always have them
    :param answer_from: names of the agents whose text is the answer. Others show as progress only.
        Default: every agent's text is shown
    :param max_output_tokens: for a built agent
    """

    def __init__(
        self,
        agent: Any = None,
        *,
        model: str | None = None,
        system_prompt: str | Callable[[PageContext], str] | None = None,
        project: str | None = None,
        location: str | None = None,
        api_key: str | None = None,
        glimpse_rules: bool = True,
        answer_from: tuple[str, ...] | list[str] | None = None,
        max_output_tokens: int = 16000,
    ) -> None:
        if agent is None and model is None:
            raise ValueError('AdkEngine needs an ADK agent, or a model to build one from.')
        if agent is not None and not is_adk_agent(agent):
            raise TypeError(f'{agent!r} is not an ADK agent. Pass a google.adk agent or Workflow, or use model=.')
        if agent is None:
            provider, _ = parse_model(model)
            if provider not in ('gemini', 'vertex', 'anthropic'):
                raise ValueError(f'AdkEngine builds agents for gemini:, vertex: and anthropic: models, not {model!r}. '
                                 'For other providers, pass your own ADK agent, for example with LiteLlm.')
        self.agent = agent
        self.model = model
        self.system_prompt = system_prompt
        self.project = project
        self.location = location
        self.api_key = api_key
        self.glimpse_rules = glimpse_rules
        self.answer_from = tuple(answer_from) if answer_from else None
        self.max_output_tokens = max_output_tokens
        self._built: Any = None
        """The agent built from model, kept so that its model client is reused. It holds no session data."""

    def _instruction(self, page: PageContext) -> str:
        if callable(self.system_prompt):
            return self.system_prompt(page)
        return default_system_prompt(page) if self.system_prompt is None else self.system_prompt

    @property
    def image_family(self) -> str:
        """The image token rule of the agents' models, or "" if Glimpse cannot tell that they all take images.

        For your own agent, every LlmAgent in it must name a Claude or Gemini model. Otherwise pass vision=True
        on attach() to offer images anyway.
        """
        if self.agent is None:
            return image_family(self.model)
        families = {_model_family(agent) for agent in _llm_agents(self.agent)}
        if not families or '' in families:
            return ''
        return 'claude' if 'claude' in families else families.pop()

    @property
    def accepts_images(self) -> bool:
        """Whether the look_at tool can be offered. attach(vision=...) overrides it."""
        return bool(self.image_family)

    def overhead_text(self, page: PageContext) -> str:
        """The instruction and tools Glimpse adds, so the budget can count them."""
        if self.agent is None:
            text = self._instruction(page)
        else:
            own = getattr(self.agent, 'instruction', '')
            text = (default_system_prompt(page) if self.glimpse_rules else '') + (own if isinstance(own, str) else '')
        return text + tool_schemas_text(page)

    def _base_agent(self) -> Any:
        if self.agent is not None:
            return self.agent
        if self._built is None:
            from google.adk.agents import LlmAgent

            self._built = LlmAgent(name=AGENT_NAME, model=self._adk_model(),
                                   description='Answers questions about the page the user is looking at.')
        return self._built

    def _adk_model(self) -> Any:
        provider, name = parse_model(self.model)
        if provider == 'vertex' and name.startswith('claude'):
            import anthropic
            from google.adk.models.anthropic_llm import Claude

            cloud = google_cloud(self.project, self.location)
            client = anthropic.AsyncAnthropicVertex(project_id=cloud.project, region=cloud.location)
            return Claude(model=name, client=client, max_tokens=self.max_output_tokens)
        if provider == 'anthropic':
            import anthropic
            from google.adk.models.anthropic_llm import AnthropicLlm

            client = anthropic.AsyncAnthropic(**({'api_key': self.api_key} if self.api_key else {}))
            return AnthropicLlm(model=name, client=client, max_tokens=self.max_output_tokens)
        from google.adk.models import Gemini

        if provider == 'vertex':
            cloud = google_cloud(self.project, self.location)
            return Gemini(model=name, client_kwargs={'vertexai': True, 'project': cloud.project,
                                                     'location': cloud.location})
        return Gemini(model=name, client_kwargs={'api_key': self.api_key} if self.api_key else None)

    def _agent_for(self, page: PageContext, tools: list[Any], conversation: list[Any]) -> Any:
        """A copy of the agent tree or workflow with the page's tools, so the original is never changed.

        :param conversation: the earlier turns and the question with the page, as ADK contents
        """
        from google.adk.agents import BaseAgent, LlmAgent

        base = self._base_agent()
        if self.agent is None:
            instruction = self._instruction(page)

            def built_instruction(_context: Any) -> str:
                # A provider function also stops ADK from reading braces in the prompt as state keys.
                return instruction

            return base.clone(update={'tools': [*base.tools, *tools], 'instruction': built_instruction})

        rules = default_system_prompt(page)
        # Only the agents whose text is the answer suggest follow-up questions.
        quiet_rules = default_system_prompt(replace(page, follow_ups=0)) if self.answer_from else rules

        in_workflow = not isinstance(base, BaseAgent)

        def with_page(agent: Any) -> Any:
            if not isinstance(agent, BaseAgent):
                return _copy_node(agent, with_page)
            update: dict[str, Any] = {'sub_agents': [with_page(sub) for sub in agent.sub_agents]}
            if isinstance(agent, LlmAgent):
                update['tools'] = [*agent.tools, *tools]
                if in_workflow:
                    update['before_model_callback'] = [_conversation_callback(conversation),
                                                       *agent.canonical_before_model_callbacks]
                if self.glimpse_rules:
                    answers = self.answer_from is None or agent.name in self.answer_from
                    update['instruction'] = _with_rules(agent.instruction, rules if answers else quiet_rules)
            return agent.clone(update=update)

        with warnings.catch_warnings():
            # Copying a SequentialAgent, ParallelAgent or LoopAgent repeats the deprecation warning its developer
            # already got when creating it, on every question and from a line that is not theirs.
            warnings.filterwarnings('ignore', r'(Sequential|Parallel|Loop)Agent is deprecated', DeprecationWarning)
            return with_page(base)

    async def respond(self, messages: list[Message], page: PageContext) -> AsyncIterator[EngineEvent]:
        try:
            from google.adk.agents import BaseAgent, RunConfig
            from google.adk.agents.run_config import StreamingMode
            from google.adk.events import Event
            from google.adk.runners import Runner
            from google.adk.sessions import InMemorySessionService
            from google.genai import types
        except ImportError as error:
            raise EngineError(INSTALL_MESSAGE) from error

        budget = _ToolBudget(page.report.remaining or 0)
        page_tools = [_adk_tool(tool, budget, self.image_family or 'claude') for tool in page.tools]
        # Earlier turns go in as text only, like the other engines. The page goes in the last message.
        history = [types.Content(role='user' if message.role == 'user' else 'model',
                                 parts=[types.Part(text=message.content)]) for message in messages[:-1]]
        question = types.Content(role='user', parts=[types.Part(text=user_turn(page, messages[-1].content))])
        agent = self._agent_for(page, page_tools, [*history, question])
        sessions = InMemorySessionService()
        session = await sessions.create_session(app_name=APP_NAME, user_id=USER_ID)
        for number, content in enumerate(history):
            await sessions.append_event(session, Event(
                invocation_id=f'history-{number // 2}', author='user' if content.role == 'user' else agent.name,
                content=content))

        root = {'agent' if isinstance(agent, BaseAgent) else 'node': agent}
        runner = Runner(**root, app_name=APP_NAME, session_service=sessions)
        mapper = _EventMapper(self.answer_from, self.model or getattr(agent, 'name', 'adk'))
        try:
            stream = runner.run_async(user_id=USER_ID, session_id=session.id, new_message=question,
                                      run_config=RunConfig(streaming_mode=StreamingMode.SSE, **_telemetry_options()))
            async with aclosing(stream) as events:
                async for event in events:
                    for item in mapper.map(event):
                        yield item
        except EngineError:
            raise
        except Exception as error:
            safe = _safe_error(error)
            if safe is None:
                raise
            raise safe from error
        finally:
            await runner.close()
        yield mapper.usage()


def _copy_node(node: Any, copy: Callable[[Any], Any]) -> Any:
    """A copy of a workflow node, with copy() applied to the nodes inside it."""
    from google.adk.workflow import START, Workflow

    if isinstance(node, Workflow) and node.graph is not None:
        copies: dict[int, Any] = {id(START): START}

        def copied(child: Any) -> Any:
            # A node with several edges stays one node.
            if id(child) not in copies:
                copies[id(child)] = copy(child)
            return copies[id(child)]

        edges = [edge.model_copy(update={'from_node': copied(edge.from_node), 'to_node': copied(edge.to_node)})
                 for edge in node.graph.edges]
        graph = type(node.graph)(edges=edges)
        graph.validate_graph()  # Also finds the last nodes, whose output is the workflow's.
        return node.model_copy(update={'graph': graph})
    inner = getattr(node, '_node', None)
    if type(node).__name__ == '_ParallelWorker' and inner is not None:
        # What an agent with parallel_worker=True becomes in a workflow. ADK has no public way to replace its node.
        worker = node.model_copy()
        worker._node = copy(inner)
        return worker
    return node


def _conversation_callback(conversation: list[Any]) -> Callable[..., None]:
    """Puts the page, the question and the earlier turns in front of what a workflow gives an agent.

    An agent tree shares one session, so every agent in it reads these there. A workflow gives each agent only the
    output of the node before it, so an agent after the first would answer without the page or the question.
    """
    # include_contents cannot say whether the developer wants the history: a workflow sets it to 'none' on its agents.
    *history, question = conversation

    def add_conversation(callback_context: Any, llm_request: Any) -> None:
        contents = llm_request.contents
        found = next((number for number, content in enumerate(contents)
                      if any(part.text == question.parts[0].text for part in content.parts or ())), None)
        if found is None:
            llm_request.contents = [*history, question, *contents]
        elif found == 0:  # The first agent has the question already, and an agent in chat mode the history too.
            llm_request.contents = [*history, *contents]

    return add_conversation


def _with_rules(instruction: Any, rules: str) -> Any:
    if not callable(instruction):
        return f'{rules}\n\n{instruction}' if instruction else rules

    async def combined(context: Any) -> str:
        own = instruction(context)
        if inspect.isawaitable(own):
            own = await own
        return f'{rules}\n\n{own}'

    return combined


class _ToolBudget:
    """What is left of one request's budget for tool results, shared by every tool call in it."""

    def __init__(self, remaining: int) -> None:
        self.remaining = remaining

    def fit(self, content: str) -> str:
        content = truncate_to_tokens(content, min(MAX_TOOL_RESULT_TOKENS, max(self.remaining, 0)), estimate_tokens,
                                     '\n[result truncated to fit the budget]')
        self.remaining -= estimate_tokens(content)
        return content

    def take(self, cost: int) -> bool:
        """Spend cost tokens on images, if they fit in what is left."""
        if cost > self.remaining:
            return False
        self.remaining -= cost
        return True


def _llm_agents(agent: Any) -> list[Any]:
    from google.adk.agents import LlmAgent

    found = [agent] if isinstance(agent, LlmAgent) else []
    graph = getattr(agent, 'graph', None)
    inner = getattr(agent, '_node', None)
    for sub in (*getattr(agent, 'sub_agents', ()), *(graph.nodes if graph else ()), *([inner] if inner else ())):
        found += _llm_agents(sub)
    return found


def _model_family(agent: Any) -> str:
    """ "claude" or "gemini" for an agent whose model Glimpse recognises, else "". """
    model = agent.model if isinstance(agent.model, str) else getattr(agent.model, 'model', '')
    name = str(model or '').rsplit('/', 1)[-1]
    if name.startswith('claude') and not name.startswith(('claude-2', 'claude-instant')):
        return 'claude'
    return 'gemini' if name.startswith('gemini') else ''


def _adk_tool(tool: Tool, budget: _ToolBudget, family: str) -> Any:
    """Wrap one page tool or action as an ADK tool, with the same checks as the direct engine."""
    from google.adk.tools.base_tool import BaseTool
    from google.genai import types

    class PageTool(BaseTool):
        def _get_declaration(self) -> types.FunctionDeclaration:
            return types.FunctionDeclaration(name=tool.name, description=tool.description,
                                             parameters_json_schema=tool.parameters)

        async def run_async(self, *, args: dict[str, Any], tool_context: Any) -> dict[str, Any]:
            try:
                # Read tools go to a worker thread. Actions run on the event loop and ask the user when needed.
                content, error = await tool.run(args), False
            except ToolInputError as problem:
                content, error = str(problem), True
            images = ()
            if isinstance(content, ToolResult):
                content, images = content.text, content.images
            fitted = budget.fit(content)
            if images and not budget.take(sum(image_tokens(image.width, image.height, family) for image in images)):
                fitted, images = fitted + '\n[The image was left out, because it did not fit in the remaining budget.]', ()
            if telemetry.current() is not None:
                _note_tool(args, truncated=not fitted.startswith(content))
            result: dict[str, Any] = {'error' if error else 'result': tool_result_block(fitted)}
            if images:
                # ADK moves Parts found in a tool's result into the function response, which Gemini 3 and
                # Claude both read as images in the tool result.
                result['images'] = [types.Part.from_bytes(data=image.data, mime_type=image.mime) for image in images]
            return result

    return PageTool(name=tool.name, description=tool.description)


def _telemetry_options() -> dict[str, Any]:
    """With Glimpse telemetry on, ADK's own spans record content only as far as telemetry= allows."""
    trace = telemetry.current()
    if trace is None:
        return {}
    from google.adk.telemetry import ContentCapturingMode, TelemetryConfig

    mode = ContentCapturingMode.NO_CONTENT if trace.content == 'none' else ContentCapturingMode.SPAN_ONLY
    return {'telemetry': TelemetryConfig(capture_message_content=mode)}


def _note_tool(args: Any, *, truncated: bool) -> None:
    """Add what Glimpse knows to the execute_tool span ADK opened for this call."""
    try:
        from opentelemetry import trace

        span = trace.get_current_span()
        span.set_attribute('glimpse.tool.truncated', truncated)
        element_id = args.get('element_id') if isinstance(args, dict) else None
        if isinstance(element_id, str) and element_id:
            span.set_attribute('glimpse.tool.element_id', element_id)
    except Exception:
        log.exception('Glimpse telemetry failed')


class _EventMapper:
    """Turns ADK events into Glimpse events, so no ADK type reaches the panel."""

    def __init__(self, answer_from: tuple[str, ...] | None, model: str) -> None:
        self.answer_from = answer_from
        self.model = model
        self.input_tokens = 0
        self.output_tokens = 0
        self.streamed: set[str] = set()
        """Authors whose current reply already arrived in partial chunks."""
        self.calls: dict[str, tuple[str, Any]] = {}
        self.last_author = ''
        self.text_author: str | None = None

    def map(self, event: Any) -> list[EngineEvent]:
        out: list[EngineEvent] = []
        if event.error_code:
            log.error('ADK agent %r reported %s: %s', event.author, event.error_code, event.error_message)
            raise EngineError(_event_error_message(str(event.error_code), event.error_message or ''))
        author = event.author or ''
        shown = self.answer_from is None or author in self.answer_from
        # A workflow's own events, such as a JoinNode's output, have no content and are nobody's work.
        if event.content and author and author != self.last_author and author != 'user':
            self.last_author = author
            if not shown:
                out.append(StepStarted(f'{author} is working'))
        if not event.partial and event.usage_metadata:
            usage = event.usage_metadata
            self.input_tokens += usage.prompt_token_count or 0
            self.output_tokens += (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
        parts = event.content.parts if event.content and event.content.parts else []
        text = ''.join(part.text for part in parts if part.text and not part.thought)
        if any(part.thought for part in parts):
            out.append(StepStarted('Thinking'))
        if text and shown:
            if event.partial:
                self.streamed.add(author)
                out.append(TextMessageContent(self._separated(author, text)))
            elif author not in self.streamed:
                out.append(TextMessageContent(self._separated(author, text)))
        if not event.partial:
            self.streamed.discard(author)
            for call in event.get_function_calls():
                self.calls[call.id or call.name] = (call.name, call.args)
                out.append(ToolCallStart(call.id or call.name, call.name))
            for response in event.get_function_responses():
                call_id = response.id or response.name
                name, arguments = self.calls.get(call_id, (response.name, {}))
                result = response.response or {}
                content = result.get('result', result.get('error', '')) if isinstance(result, dict) else str(result)
                content = content if isinstance(content, str) else json.dumps(content, default=str)
                out += [ToolCallEnd(call_id), ToolCallResult(call_id, content),
                        tool_call_record(name, arguments, isinstance(result, dict) and 'error' in result)]
                out.append(StepStarted('Thinking'))
        return out

    def _separated(self, author: str, text: str) -> str:
        """Text from a second agent starts on a new paragraph."""
        if self.text_author is not None and author != self.text_author:
            text = '\n\n' + text
        self.text_author = author
        return text

    def usage(self) -> EngineEvent:
        return usage_event(Usage(input_tokens=self.input_tokens, output_tokens=self.output_tokens, model=self.model))


def _event_error_message(code: str, message: str) -> str:
    """ADK reports a failed model call as an event with a status name or number, and the message."""
    from ._google import api_error_message

    statuses = {'UNAUTHENTICATED': 401, 'PERMISSION_DENIED': 403, 'NOT_FOUND': 404, 'RESOURCE_EXHAUSTED': 429,
                'INTERNAL': 500, 'UNAVAILABLE': 503, 'DEADLINE_EXCEEDED': 504}
    if code.isdigit():
        return api_error_message(int(code), message)
    if code in statuses:
        return api_error_message(statuses[code], message)
    leading = message.split(' ', 1)[0]
    if leading.isdigit():
        return api_error_message(int(leading), message)
    return 'The agent could not answer. The details are in the server log.'


def _safe_error(error: Exception) -> EngineError | None:
    """A message for the end user, from the errors the model SDKs under ADK raise."""
    if (safe := google_auth_error(error)) is not None:
        return safe
    code = getattr(error, 'code', None) or getattr(error, 'status_code', None)
    if isinstance(code, int):
        from ._google import api_error_message

        log.error('The ADK agent failed with status %s: %s', code, error)
        return EngineError(api_error_message(code, str(error)))
    return None
