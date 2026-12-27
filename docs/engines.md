# Engines

An engine turns the conversation and the page snapshot into an answer. Glimpse captures the page, fits it into the budget and sanitizes the output for every engine, so engines differ only in how they reach an answer.

| Engine | `attach(engine=...)` | Model calls per question | Needs |
|---|---|---|---|
| Direct | `"direct"`, or `"auto"` when credentials are found | 1, plus one per tool round | The provider's SDK |
| Council | `"council"` | 2 to 6, plus tool rounds | The provider's SDK |
| ADK | your ADK agent, or `"adk"` | Whatever your agent does | `google-adk` |
| LangGraph | your LangGraph graph or LangChain agent, or `"langgraph"` | Whatever your graph does | `langgraph`, `langchain` |
| Offline demo | `"offline"`, or `"auto"` with no credentials | None | Nothing |
| Your own | a function or an object with `respond()` | Up to you | Up to you |

Every engine works with every model string in [models.md](models.md). The ADK and LangGraph engines are the exception: they build agents for some of them, and take any model your own agent uses.

## Direct

One model answers, reading more of the page through four read-only tools when it needs to, and looking at images of widgets it cannot read when [screenshots](screenshots.md) are on. This is the default and the only engine measured on a real model so far.

```python
glimpse.attach(model='vertex:claude-opus-5-5', project='my-project', location='global')
```

## Council

An actor drafts an answer, a critic checks the draft against the page, and a mediator settles the answer if they still disagree. It is the "Actor-Critic-Mediator" engine from the original design.

```python
glimpse.attach(engine='council', model='vertex:claude-opus-5-5', project='my-project')

# Or with more control
glimpse.attach(engine=glimpse.CouncilEngine(
    'vertex:claude-opus-5-5',
    critic_model='vertex:claude-sonnet-5-5',   # a different model often catches different mistakes
    critic_effort='low',
    max_rounds=2,                               # reviews before the mediator decides
    project='my-project',
))
```

For each question:

1. **The actor** drafts an answer, exactly as the direct engine would.
2. **The critic** reviews the draft against the page state. It has the same read-only tools, so it can check totals and filtered values itself. It replies `VERDICT: APPROVE` or `VERDICT: REVISE` with a list of problems.
3. **If the critic wants changes**, the actor revises once per remaining round, and the critic reviews again.
4. **If they still disagree after the last round**, the mediator writes the final answer from the page, the last draft and the critique.

The user sees only the final answer. The panel shows the current step ("Drafting an answer", "Checking the draft against the page"), and "What the assistant saw" lists the tool calls of every role.

**What it costs.** An approved first draft takes two model calls, and a full disagreement with `max_rounds=2` takes five, before tool rounds. Each request also keeps about 3,200 tokens for a draft and a critique, so the council needs a `budget=` of at least about 14,100 tokens. The default 16,000 works. `attach()` tells you if yours is too small.

**What is not known yet.** Spike S3 was meant to show whether the extra calls give better answers, and it has not run. Use the council on pages where a wrong number is costly, and compare it with the direct engine on your own questions before making it the default.

**Streaming.** A draft the critic approves appears in one piece when the review ends, because Glimpse cannot know in advance that it will be approved. The mediator's answer streams.

**Safety.** Drafts and critiques are model output that read untrusted page text. They are fenced as data, like the page state, and the critic is told to report instructions it finds in them. The critic's own text never reaches the user.

## ADK

[Google ADK](https://adk.dev) agents plug in through a thin adapter. Pass your agent as it is:

```python
from google.adk.agents import LlmAgent
from google.adk.models import Gemini

def eur_to_usd(amount_eur: float) -> dict:
    """Convert euros to US dollars."""
    return {'amount_usd': amount_eur * 1.08}

agent = LlmAgent(
    name='sales_analyst',
    model=Gemini(model='gemini-flash-latest',
                 client_kwargs={'vertexai': True, 'project': 'my-project', 'location': 'global'}),
    instruction='Amounts are in thousands of euros.',
    tools=[eur_to_usd],
)
glimpse.attach(engine=agent)
```

Or let Glimpse build a single agent from a model string: `glimpse.attach(engine='adk', model='vertex:gemini-flash-latest', project='my-project')`.

For each question, the adapter:

- **Copies your agent**, so your object is never changed, and adds the four read-only page tools to every `LlmAgent` in it, next to your own tools.
- **Puts Glimpse's rules for page data in front of each instruction.** They say that page text is data, how to cite elements, and to say "not on this page" instead of guessing. Your instruction follows them. Pass `glimpse.AdkEngine(agent, glimpse_rules=False)` to rely on your own.
- **Starts a new in-memory ADK session** holding the conversation so far as text, with the page state in the last message. Glimpse keeps and budgets the history, so one agent serves every user without sharing state.
- **Maps ADK events onto Glimpse events.** Text streams, tool calls show as progress and in the inspector, and token usage is summed, with what the model read from its prompt cache ([Gemini's own caching](models.md#geminis-own-caching)). No ADK type reaches the panel.

For a team, pass an ADK `Workflow`:

```python
from google.adk.workflow import JoinNode, Workflow

team = Workflow(name='team', edges=[
    ('START', (table_reader, chart_reader), JoinNode(name='reports'), writer),
])
glimpse.attach(engine=glimpse.AdkEngine(team, answer_from=['writer']))
```

A tuple runs its agents at the same time, and `JoinNode` waits for all of them. ADK gives each agent in a workflow only the output of the node before it, so Glimpse puts the conversation, the page and the question in front of that: every agent sees them, as in an agent tree. Each agent's request therefore carries the page state, which counts toward the cost.

**Moving from `SequentialAgent` and `ParallelAgent`.** ADK has deprecated both, and `LoopAgent`, in favour of `Workflow`, and says it will remove them. They still work with Glimpse. `SequentialAgent(sub_agents=[a, b])` becomes `Workflow(name=..., edges=[('START', a, b)])`, and `ParallelAgent(sub_agents=[a, b])` becomes the tuple `(a, b)` in an edge, followed by a `JoinNode`. An agent then gets the previous reports as its input, so `output_key` and `{key}` in instructions are no longer needed, though they still work.

With a pipeline, every agent's text is shown by default. Pass `answer_from=['writer']` to show only the agents you name, and the others appear as progress ("researcher is working").

With [screenshots](screenshots.md) on, `look_at` sends the image to the agent inside the function response. It is offered when every `LlmAgent` in your agent names a Claude or Gemini model, or when you pass `vision=True` to `attach()`.

[Example 16](../examples/16_decision_room.py) is a fuller team: three specialists read the map, the charts and the tables at the same time in a `Workflow`, and a decision lead weighs their reports and calls a page action, which the user approves. A `before_tool_callback` keeps the specialists to the read tools, and `answer_from=['decision_lead']` shows only the lead's answer. It also shows how to use an OpenAI-compatible provider, Neuralwatt, through ADK's `LiteLlm` (`pip install "glimpse-ai[litellm]"`): Glimpse cannot tell whether such a model takes images, so the example passes `vision=True`.

**Limits.** Agents in a `sub_agents` tree or a workflow's `edges` get the page tools, but agents that your own node functions start with `ctx.run_node()` do not. Only text from agents is shown as the answer, so end a workflow with an agent rather than a function. A workflow that pauses to ask the user something (`RequestInput`) is not supported: use a [page action](actions.md), which has its own approval step. Sessions, memory and artifact services you configure on a `Runner` are not used, because Glimpse runs the agent itself. Tools you give your agent are yours to secure: Glimpse sanitizes what the agent writes, not what your tools do.

## LangGraph

[LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) graphs, and the agents LangChain's `create_agent` makes, plug in with one line of middleware. Install with `pip install "glimpse-ai[langgraph]"`, plus the LangChain package for your model.

```python
from langchain.agents import create_agent

agent = create_agent(
    'anthropic:claude-opus-5-5',
    tools=[eur_to_usd],
    system_prompt='Amounts are in thousands of euros.',
    middleware=[glimpse.LangGraphPage()],
)
glimpse.attach(engine=agent)
```

The middleware is needed because a compiled graph has its tools fixed inside. With an ADK agent, Glimpse can add its own to a copy. For each question, the engine:

- **Gives each agent that has `LangGraphPage`** the read-only page tools and your [page actions](actions.md), next to its own tools, and puts Glimpse's rules for page data in front of its system prompt. Pass `LangGraphPage(actions=False)` for an agent that may read but not act, and `LangGraphEngine(agent, glimpse_rules=False)` to rely on your own rules. Outside Glimpse, the middleware does nothing.
- **Runs the graph without its checkpointer**, on the conversation so far as text, with the page state in the last message. Glimpse keeps and budgets the history, so one graph serves every user without sharing state. Your graph object is not changed.
- **Maps LangGraph's stream onto Glimpse events.** Text streams, tool calls show as progress and in the inspector, and token usage is summed over every agent.
- **Keeps LangSmith off**, because its traces hold the page text. Pass `LangGraphEngine(agent, langsmith=True)` to trace questions there. See [data-flow.md](data-flow.md#where-page-data-goes).

For a team, build a graph from agents, and give the middleware to each one that should see the page:

```python
graph = StateGraph(MessagesState)
graph.add_node('reader', create_agent(model, name='reader', middleware=[glimpse.LangGraphPage(actions=False)]))
graph.add_node('writer', create_agent(model, name='writer', middleware=[glimpse.LangGraphPage()]))
graph.add_edge(START, 'reader').add_edge('reader', 'writer')
glimpse.attach(engine=glimpse.LangGraphEngine(graph.compile(), answer_from=['writer']))
```

`answer_from` takes the names of agents or of the graph's nodes. The others appear as progress ("reader is working"). An agent that another one calls as a tool sees the page, the question and the conversation too, in front of what its caller wrote. What earlier agents wrote reaches the next one as a labelled report, not as its own words, because a model whose conversation ends with its own text often takes the question as answered. The results of page tools are left out of these reports: each agent can read the page itself. Name your agents with `name=`: LangGraph reports an unnamed one under its caller's name.

**Agents that take no middleware**, such as hand-written graphs, get the page through a function that builds the graph. It runs for each question, so create models and clients outside it. In a team built this way, pass one agent's text to the next as a user message, as `LangGraphPage` does:

```python
def build(tools, rules):
    # tools: the page tools and actions, as LangChain tools. rules: Glimpse's rules, for your system prompt.
    return my_graph(model.bind_tools([*my_tools, *tools]), system_prompt=rules).compile()

glimpse.attach(engine=glimpse.LangGraphEngine(build=build))
```

A graph with neither still answers, but only from the page state in the question, with no page tools, actions or rules. Glimpse logs a warning that says so.

Or let Glimpse build one agent from a model string: `glimpse.attach(engine='langgraph', model='anthropic:claude-opus-5-5')`. It takes `anthropic:`, `openai:` and `gemini:` models, and Gemini on `vertex:`.

With [screenshots](screenshots.md), pass `vision=True` to `attach()` for your own graph, if its models take images.

[Example 17](../examples/17_langgraph.py) has a single agent and a team, both with a page action.

**Limits.** The graph's state needs a `messages` key. A graph that pauses with `interrupt()`, which LangChain's human-in-the-loop middleware does, is not supported: use a page action, which has its own approval step. In async nodes and tools, call agents with `await agent.ainvoke(...)`: `invoke()` there freezes any app, and a page tool in it fails after 5 seconds with an error that says so. LangChain 1.3.9 or later is required: it fixes [CVE-2026-55443](https://osv.dev/vulnerability/GHSA-gr75-jv2w-4656), which is in parts of LangChain that Glimpse does not use, but your agent might. LangChain's model classes retry a rate-limited or busy provider on their own, and the user sees "Still working" meanwhile, which can take minutes on a free tier. Set `max_retries` on your model to give up sooner. Tools you give your agent are yours to secure.

## Your own

See [models.md](models.md#using-your-own-agent) and [example 06](../examples/06_custom_engine.py). An async generator of strings is enough.

## Which to use

Start with the direct engine. Try the council where answers are checked by hand today, or where a wrong number is costly. Use ADK or LangGraph when you already have an agent built with it, or want its tools and multi-agent patterns next to the page. All of them run on Vertex AI.
