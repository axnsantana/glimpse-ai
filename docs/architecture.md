# Architecture

This page explains how Glimpse is built: how it reads a page, how the page reaches a model or an agent, how the assistant changes the page, and where your own code plugs in. It is written for contributors, and for developers who want to know what happens under `glimpse.attach()`.

- [The big picture](#the-big-picture)
- [One question, end to end](#one-question-end-to-end)
- [Reading the page](#reading-the-page)
- [From snapshot to model input](#from-snapshot-to-model-input)
- [Tools: reading more on demand](#tools-reading-more-on-demand)
- [Engines, and adding your own agent](#engines-and-adding-your-own-agent)
- [Page actions](#page-actions)
- [From answer to panel](#from-answer-to-panel)
- [Outside agents through MCP](#outside-agents-through-mcp)
- [State, threads and lifetime](#state-threads-and-lifetime)
- [Extension points](#extension-points)
- [Rules the design keeps](#rules-the-design-keeps)
- [Source map](#source-map)

## The big picture

Glimpse runs inside your NiceGUI process. It has no service of its own, and the browser never talks to a model.

```mermaid
flowchart TB
  subgraph browser["Browser"]
    widgets["Your page<br>grids, charts, inputs"]
    ui["Assistant panel<br>panel.js, Shadow DOM"]
  end
  subgraph server["Your NiceGUI process"]
    subgraph adapter["NiceGUI adapter"]
      capture["Capture and probe"]
      panel["GlimpsePanel"]
      view["View actions"]
    end
    subgraph core["Core, no NiceGUI import"]
      session["ChatSession"]
      builder["Context builder"]
      tools["Tools and actions"]
      sanitizer["Sanitizer"]
    end
    engine["Engine<br>direct, council, ADK,<br>LangGraph, offline, yours"]
  end
  model["Model provider"]

  ui -- "question" --> panel --> session
  session -- "read the page now" --> capture
  capture <-- "filters, zoom" --> widgets
  capture -- "PageContext" --> session
  session --> builder -- "messages and page" --> engine
  engine <--> model
  engine -- "tool calls" --> tools
  tools --> view --> widgets
  engine -- "events" --> session
  session --> sanitizer -- "safe blocks" --> ui
```

Four layers, each knowing only the one it needs:

| Layer | Where | Job |
|---|---|---|
| **Adapter** | [`adapters/nicegui/`](../src/glimpse/adapters/nicegui) | Everything that knows about NiceGUI: `attach()`, reading elements, asking the browser, the panel, the built-in view actions |
| **Core** | [`src/glimpse/*.py`](../src/glimpse) | The snapshot, the token budget, tools, the approval step, the sanitizer and the conversation. It never imports NiceGUI |
| **Engine** | [`engines/`](../src/glimpse/engines) | Turns messages and a snapshot into a stream of events. This is where a model or an agent framework is called |
| **Panel** | [`panel.js`](../src/glimpse/adapters/nicegui/panel.js) | Draws what the server sends, and reports what the user types and clicks |

Three objects pass between them:

- [`PageContext`](../src/glimpse/page.py) is a snapshot of one page for one user at one moment. It holds a list of `ElementSnapshot` objects, and later the page as text and the tools.
- [`Message`](../src/glimpse/engine.py) is one turn of the conversation: a role and text.
- [Events](../src/glimpse/events.py) are what an engine streams back: text, progress, tool calls and usage. Their names mirror AG-UI, without depending on it.

### What attach() does

[`attach()`](../src/glimpse/adapters/nicegui/attach.py) checks the options, resolves the engine, and adds a `GlimpsePanel` element to the page. Bad settings, such as a budget too small for the engine's own prompts, fail here and not on a user's first question.

- **Inside a page function**, it adds the panel to that page.
- **At module level**, it registers a handler that adds a panel to each client as it connects, except on `skip_paths` and on pages that already have one. All of those panels share one engine object.

Each `GlimpsePanel` owns one [`ChatSession`](../src/glimpse/session.py), which holds the conversation and runs each question. The session does not know about NiceGUI: the panel hands it functions for reading the page, capturing an image, and running an action in the page.

## One question, end to end

```mermaid
sequenceDiagram
  actor User
  participant Panel as Panel (browser)
  participant Session as ChatSession
  participant Capture as Capture and probe
  participant Builder as Context builder
  participant Engine
  participant Model

  User->>Panel: Types a question
  Panel->>Session: glimpse_send event
  Session-->>Panel: received, so the text box can be emptied
  Session->>Capture: Read this page now
  Capture->>Panel: Which filters, sort and zoom are applied?
  Panel-->>Capture: Row indices and state, not data
  Capture-->>Session: PageContext
  Session->>Builder: Redact, shape, fit the budget (worker thread)
  Builder-->>Session: Messages and the page as text
  Session->>Engine: respond(messages, page)
  loop Until the model stops asking for tools
    Engine->>Model: Prompt, page state, tool schemas
    Model-->>Engine: Text or tool calls
    Engine->>Engine: tool.run(), with an approval card if needed
  end
  Engine-->>Session: Events, as they arrive
  Session->>Panel: Sanitized blocks, for every update
```

In code, this is `ChatSession._answer()`. Two choices shape everything else:

1. **The page is read when the user asks, not before.** There is no background sync and no copy to go stale. A question about a filter the user set a second ago sees that filter.
2. **The page goes only in the latest message.** Earlier turns keep the question and the answer as text, so history stays small and the model never mixes an old page with the current one.

## Reading the page

Capture has two steps: walk the element tree on the server, then ask the browser for what only it knows. Both are in the adapter, and the result is a plain `PageContext`.

### 1. The walk

NiceGUI keeps every element of a page on the server, so most of the page can be read without touching the DOM. `Walker` in [`capture.py`](../src/glimpse/adapters/nicegui/capture.py) starts at `client.layout`, the root of *this* user's page, and visits each element in order:

1. **Skip** the assistant panel itself and elements with nothing to read, such as spinners and separators.
2. **Withhold** what the developer excluded with `glimpse.exclude()` or `describe(available=False)`. The model is told how many elements are withheld, and nothing else about them.
3. **Skip hidden content**: `.set_visibility(False)`, `display: none`, zero opacity and similar. Hidden text is a known way to plant instructions for a model.
4. **Follow containers.** Tabs, carousels, steppers, expansions, dialogs, menus and drawers know what is showing. Inactive tabs, slides and collapsed expansions are read and marked with a `hidden_reason`. An inactive step becomes a one-line stub, and a closed dialog is left out. [visibility-policy.md](visibility-policy.md) has the full table.
5. **Extract** everything else with the extractor for its class.

The walk also records how to bring each hidden element on screen, as a list of tabs and sections to open. That is what a click on an answer's source uses, and the `open_section` action.

### 2. Extractors

An extractor is a function that turns one NiceGUI element into an `ElementSnapshot`. `REGISTRY` in [`extractors.py`](../src/glimpse/adapters/nicegui/extractors.py) maps class names to extractors. The lookup goes from the most specific class to the least, so a subclass of `ui.table` is read as a table. It uses names, not classes, so an optional library such as Plotly is never imported to check for it.

| Widget | What is read |
|---|---|
| `ui.label`, `ui.markdown`, `ui.html`, `ui.code` | The text a user would see, without scripts, comments or hidden nodes |
| `ui.input`, `ui.select`, `ui.switch` and other inputs | Label, value and options. Passwords and names like `api_key` become `[withheld]` |
| `ui.table`, `ui.aggrid` | Displayed columns, rows, filter, sort, selection and page |
| `ui.echart`, `ui.plotly`, `ui.pyplot` | Series with their names, kinds and points. A candlestick is read as four series (open, close, low, high) and a boxplot as five. A bubble chart has its sizes as a series beside its points. A heatmap is read as one series for each row. For `ui.pyplot`, lines only |
| `ui.leaflet` | Where the map is centred and its zoom. Its layers need a [screenshot](screenshots.md) |
| `ui.scene`, `ui.image`, `ui.video` and others | Marked as "no readable data", so the model does not guess |

Every snapshot gets an ID made of its kind and NiceGUI's element ID, such as `table-13`. It stays the same as long as the element exists, and `describe(id=)` can replace it with a name of yours. The model uses it to call tools and to cite sources.

### 3. The browser probe

Some state never reaches the server: a grid's column filters and sort, a chart's zoom, and which series are hidden in the legend. If Glimpse ignored it, the assistant would answer from all the rows while the user looks at a few.

So [`probe.py`](../src/glimpse/adapters/nicegui/probe.py) sends one script to the browser that asks every grid and chart for its state, with a 1 second timeout.

- **It returns facts, not data.** A grid replies with the *indices* of the rows it shows, in order, and the server looks those rows up in its own copy. Replies stay under Socket.IO's 1 MB message limit, and a tampered browser can only mislead its own user's assistant about which rows show.
- **It covers other tabs.** NiceGUI keeps an opened tab mounted, so its filters are read too. A tab never opened has no browser state, and the server's data is what it will show.
- **It never fails silently.** If the browser does not answer, the page is still used, with a note to the model that filters and zoom are unknown.

`ui.table` needs no probe, because it reports its filter and sort to the server.

### 4. What comes out

This is the text for a small page where the user filtered a grid to EMEA. It is real output, with a few lines left out:

```text
Page: NiceGUI (/)

[text-4] text: Orders
[input-5] input "Year" = 2026
  Options: 2025, 2026
[input-6] input "Password" = [withheld]
[tabs-7] tabs "Tabs" = Overview
  Options: Overview, Customers

## Tab: Overview
[text-12] text: Open orders
[table-13] table "Open orders"
  Applied state: filter: {"region": {"filterType": "text", "type": "equals", "filter": "EMEA"}}
  Columns: Order, Region, Amount
  Showing all 3 of 6 rows after the filter.
  | Order | Region | Amount |
  | SO-1001 | EMEA | 120 |
  | SO-1003 | EMEA | 200 |
  | SO-1005 | EMEA | 280 |
[chart-14] chart "Revenue"
  Applied state: zoom: "40% to 80% of the axis"
  Series "Revenue" (bar), zoomed to 3 of 6 points: Mar=15, Apr=14, May=18

## Tab: Customers
[table-17] table "Top customers" (not visible: inactive tab)
  Columns: Customer, Revenue
  Showing all 1 rows.
  | Customer | Revenue |
  | Acme | 910 |
```

The rows in that grid also have a `margin` field that no column shows. It is not in the text, because rows are cut down to the displayed columns before an engine sees them.

## From snapshot to model input

[`prepare_request()`](../src/glimpse/builder.py) turns the snapshot, the history and the question into one request. It runs in a worker thread, because a large table takes time to sort and summarize.

1. **Project the tables.** Keep only displayed columns, and apply the filter and sort of a `ui.table`.
2. **Redact.** Your `redact=` hook runs on the question, the page title and URL, the developer context, and each element's section heading, label, description, text, value, options, state, table cells, column labels, series names and x values.
3. **Fit the budget.** `budget=` is the most input tokens one request may use, 16,000 by default. When tokens are estimated rather than counted, Glimpse plans to use 75% of it.
4. **Report.** What each part used goes into `page.report`, which the inspector shows.

### How the budget is shared

| Part | Limit |
|---|---|
| System prompt and tool schemas | Counted first. More than half the usable budget is refused as a misconfiguration |
| Question | Up to 20% |
| Developer context | Up to 15% |
| Page state | Up to 70% of what is left |
| Room for tool results | 15% kept free |
| History | The rest, newest first. Older messages are dropped |

If the page does not fit, it goes down a ladder of detail (`LADDER` in [`serialize.py`](../src/glimpse/serialize.py)):

| Level | Table rows | Chart points | Text per element |
|---|---|---|---|
| 0 | 50 | 120 | 2,000 characters |
| 1 | 25 | 60 | 1,000 |
| 2 | 10 | 24 | 400 |
| 3 | 0, statistics only | 0, statistics only | 160 |
| 4 | Names and counts only | Names and counts only | None |

Content that is not on screen drops to level 3 before anything on screen loses detail. A table that does not show all its rows gets exact statistics for each column, computed in Python over all of them, and a line such as "Showing 50 of 12,000 rows". A long series gets its minimum, maximum, mean, trend and a sampled shape. So the model knows what is missing, and which tool fetches it.

### What the model receives

[`prompt.py`](../src/glimpse/prompt.py) puts the pieces together:

```text
System     Glimpse's rules, or your system_prompt=. Glimpse adds no page data here
User       An earlier question, as text
Assistant  Its answer, as text
User       <developer_context> … </developer_context>
           <page_state> … </page_state>
           The user asks: …
```

Page text can be written by anyone, so it is treated as untrusted. It is fenced in `<page_state>`, any closing tag inside it is escaped so it cannot break out, and the system prompt says to treat it as data. Tool results are fenced the same way. The system prompt changes with what is on: rules for acting when there are actions, rules for images when `look_at` is offered, and a request for follow-up questions.

## Tools: reading more on demand

The page state is a summary, so the model also gets tools to read the rest. [`page_tools()`](../src/glimpse/tools.py) builds them over the snapshot already taken:

| Tool | Returns |
|---|---|
| `get_rows` | Rows of a table, with optional filters and sorting, at most 200 a call |
| `aggregate_rows` | An exact sum, mean, min, max, count or distinct count, optionally per group |
| `get_series` | Raw points of a chart, within the user's zoom, at most 500 a call |
| `get_element` | Everything captured about one element |
| `look_at` | An image of one element. Only with [`screenshots=`](screenshots.md) on and a model that takes images |

The first four read only the snapshot, so anything capture left out is out of their reach too. `look_at` goes back to the browser, and the session checks each request against the developer's settings.

`page.tools` is the single list an engine works with: these read tools, then the page actions. Each `Tool` has a name, a description, a JSON schema, a level, and `await tool.run(arguments)`. `run()` checks the arguments against the schema first, and a mistake raises `ToolInputError` with a message meant for the model.

## Engines, and adding your own agent

An engine has one job: take messages and a page, and stream an answer. The contract in [`engine.py`](../src/glimpse/engine.py) is one method:

```python
class Engine(Protocol):
    def respond(self, messages: list[Message], page: PageContext) -> AsyncIterator[EngineEvent | str]: ...
```

Capture, budget, approval cards, sanitizing, history and limits all sit outside it, so they work the same for every engine.

`attach(engine=...)` accepts any of these, and [`resolve_engine()`](../src/glimpse/engines/__init__.py) picks the adapter:

| You pass | You get |
|---|---|
| `"auto"` (default) | `DirectEngine` when a model or credentials are found, otherwise `OfflineEngine` |
| `"direct"`, `"council"`, `"adk"`, `"langgraph"`, `"offline"` | That engine, using `model=` |
| A Google ADK agent or `Workflow` | `AdkEngine` around it |
| A compiled LangGraph graph, or an agent from LangChain's `create_agent` | `LangGraphEngine` around it |
| An object with `respond()` | Your object, as it is |
| A function | `FunctionEngine` around it. An async generator streams, and a plain function runs in a worker thread |
| `None`, with `mcp=` on | A panel with no assistant of its own, for [outside agents](#outside-agents-through-mcp) |

### How the built-in engines work

- **Direct** ([`direct.py`](../src/glimpse/engines/direct.py)) calls one model in a loop: send the request, run the tools it asks for, send the results, repeat. After 4 rounds, or when the budget runs out, it turns the tools off, tells the model so, and asks for an answer from what it has. Each provider module (`_anthropic.py`, `_openai.py`, `_google.py`) only translates to that provider's wire format.
- **Council** ([`council.py`](../src/glimpse/engines/council.py)) runs three direct engines: an actor drafts, a critic checks the draft against the page, and a mediator decides if they still disagree. It never gets actions.
- **ADK** ([`adk.py`](../src/glimpse/engines/adk.py)) copies your agent for each question, adds the page tools and Glimpse's rules to every `LlmAgent` in the copy, and runs it in a fresh in-memory session.
- **LangGraph** ([`langgraph.py`](../src/glimpse/engines/langgraph.py)) runs your compiled graph without its checkpointer. A compiled graph cannot be given new tools from outside, so the `LangGraphPage` middleware adds them to each model call.
- **Offline** ([`offline.py`](../src/glimpse/engines/offline.py)) answers from simple rules, with no model.

### Adding an agent you already have

**ADK**: pass it. Your tools, callbacks and sub-agents keep working, and your object is not changed.

```python
glimpse.attach(engine=my_adk_agent)
```

**LangGraph or LangChain**: add one line of middleware, then pass it.

```python
agent = create_agent(model, tools=[my_tool], middleware=[glimpse.LangGraphPage()])
glimpse.attach(engine=agent)
```

[engines.md](engines.md) covers teams of agents, `answer_from=` and the limits of both.

### Writing an engine for anything else

The shortest engine is an async generator of strings. `page.to_prompt()` gives the developer context and the page state, already fenced and within the budget:

```python
async def my_engine(messages, page):
    yield await my_agent.run(page.to_prompt() + '\n\n' + messages[-1].content)

glimpse.attach(engine=my_engine)
```

An engine that also offers the page tools and actions needs a loop. Here `client` stands for your model or agent SDK:

```python
import glimpse
from glimpse.events import TextMessageContent, ToolCallEnd, ToolCallStart
from glimpse.prompt import default_system_prompt, tool_result_block
from glimpse.tools import ToolInputError


class MyEngine:
    def __init__(self, client) -> None:
        self.client = client  # Shared by every user, so keep no conversation here.

    def overhead_text(self, page: glimpse.PageContext) -> str:
        return default_system_prompt(page)  # Lets budget= count what this engine adds.

    async def respond(self, messages: list[glimpse.Message], page: glimpse.PageContext):
        tools = {tool.name: tool for tool in page.tools}
        schemas = [{'name': t.name, 'description': t.description, 'parameters': t.parameters} for t in page.tools]
        sent = [{'role': m.role, 'content': m.content} for m in messages[:-1]]
        sent.append({'role': 'user', 'content': f'{page.to_prompt()}\n\nThe user asks: {messages[-1].content}'})

        for _ in range(5):
            reply = await self.client.complete(system=default_system_prompt(page), messages=sent, tools=schemas)
            yield TextMessageContent(reply.text)
            if not reply.tool_calls:
                return
            sent.append({'role': 'assistant', 'content': reply.text, 'tool_calls': reply.tool_calls})
            for call in reply.tool_calls:
                yield ToolCallStart(call.id, call.name)
                try:
                    result = await tools[call.name].run(call.arguments)  # An action shows its approval card here.
                except ToolInputError as error:
                    result = str(error)
                text = result if isinstance(result, str) else result.text  # look_at returns a ToolResult with images.
                sent.append({'role': 'tool', 'tool_call_id': call.id, 'content': tool_result_block(text)})
                yield ToolCallEnd(call.id)


glimpse.attach(engine=MyEngine(client))
```

What the session does with the events you yield:

| Event | Effect |
|---|---|
| A string, or `TextMessageContent` | Added to the answer |
| `StepStarted`, `StepFinished` | Progress in the panel, such as "Checking the draft" |
| `ToolCallStart` | Shows which tool runs, and clears the text so far: what a model writes before a tool call is not part of the answer |
| `RunError`, or raising `EngineError` | The user sees that message. Any other exception shows a general one, and the details go to the server log |
| `Custom('glimpse.tool_call', {...})` | Lists the call in the inspector, and its element as a source. `tool_call_record()` in `direct.py` builds it |
| `usage_event(Usage(...))` | Real token counts, for limits and cost. Without it, Glimpse estimates |
| `Custom(glimpse.FOLLOW_UPS_EVENT, [...])` | Your own follow-up questions |

These optional attributes let an engine tell Glimpse more: `overhead_text(page)` and `reserved_tokens` for the budget, `context_window` for `budget="model"`, `accepts_images` for `look_at`, and `banner` for a line at the top of the panel.

When the user stops an answer, the session closes your generator, so clean up in `finally`. [Example 06](../examples/06_custom_engine.py) has three smaller engines that run without a key.

## Page actions

By default the assistant can only read. Two options on `attach()` change that, and both end up as tools in the same list:

- **`actions=[...]`** offers your own functions, marked with `@glimpse.action`. [`actions.py`](../src/glimpse/actions.py) builds the tool's JSON schema from the type hints and its description from the docstring, when the page is built.
- **`view_actions=True`** offers built-in ones: filter, sort, zoom, show or hide a series, move a map, open a section, set a control. [`view_actions.py`](../src/glimpse/adapters/nicegui/view_actions.py) and [`controls.py`](../src/glimpse/adapters/nicegui/controls.py) build them for each snapshot, so the model can only choose elements that capture could read.

### What happens when the model calls one

```mermaid
flowchart TD
  call["Model calls an action"] --> valid{"Valid, and under<br>the limit?"}
  valid -- no --> error["Error to the model"]
  valid -- yes --> confirm{"Needs<br>approval?"}
  confirm -- no --> available
  confirm -- yes --> card["Card in the panel with<br>the exact arguments"]
  card -- "Don't allow, or no answer" --> declined["Not run.<br>The model is told"]
  card -- Allow --> available{"Still<br>available?"}
  available -- no --> error
  available -- yes --> run["Run the function<br>in this user's page"]
  run -- fails --> error
  run -- works --> record["Record it, keep its Undo"]
  record --> reread["Read the page again,<br>then tell the model"]
```

"Valid" means that the arguments fit the action's schema, and the limit is `max_actions_per_answer`, 5 by default. The code is `ChatSession._run_action()`. The points that matter:

- **The approval step is inside the tool.** An engine only holds `tool.run()`, so no engine, including yours, can run an action through `page.tools` without it.
- **You set the level, not the model.** `view` runs at once unless you pass `confirm=True`, `change` asks unless you pass `confirm=False`, and `consequential` always asks.
- **What the user approves is what runs.** The arguments are copied before the card shows. The browser can only answer the open card, by a random ID, and only an explicit Allow counts.
- **It runs in the right page.** The function runs inside that client's layout on the event loop, like a NiceGUI event handler. A `ui.notify()` in it reaches the user who asked.
- **The model then sees the new page.** After a successful action, Glimpse captures the page again and swaps it into the same `PageContext`, so the read tools return the current state. The text already in the prompt is from before, and the result says so.
- **Undo is a function.** An action that returns `glimpse.Undoable(result, undo)` gets an Undo button, which runs `undo` once.
- **Everything is recorded.** Each call with valid arguments becomes an `ActionRecord`, whether it was done, declined, not answered or failed. It shows under the answer and in the inspector, goes to `on_action=`, and is noted in the history so later answers know what was done.

### How a view action reaches the widget

View actions use the widget's own API in the browser, not simulated clicks. `filter_table`, for example, checks the column against the snapshot, opens the grid's tab if it was never loaded, reads the current filter for Undo, calls AG Grid's `setFilterModel`, and reports how many rows show now. The app's own `filterChanged` handlers still fire.

[actions.md](actions.md) is the guide to declaring actions, and [security.md](security.md#page-actions) lists the risks and defences.

## From answer to panel

Model output is untrusted too. It may repeat instructions planted in a page, so it never reaches the browser as HTML or Markdown.

1. The session collects the text and redraws at most every 50 ms.
2. For each update, [`render_safe()`](../src/glimpse/sanitize.py) parses the whole text into a tree of simple blocks: paragraphs, lists, tables, code. Images become a note. Links stay clickable only for same-site paths and hosts in `allowed_link_hosts`.
3. Citations such as `[ref:table-13]` become source buttons if the ID is in this snapshot, and are dropped if not. Some models write `[table-13]`, as the page state does. That becomes a source button too if the ID is in this snapshot, is dropped if an action in this answer took the element off the page, and otherwise stays as text.
4. The server sends the tree to `panel.js`, which builds DOM nodes with `textContent`. There is no `innerHTML`.

Clicking a source scrolls to the element. If it is on another tab, the server opens that tab first.

The panel lives in a Shadow DOM attached to `<body>`, so your CSS cannot break it and its CSS cannot leak out. **What the assistant saw** under each answer shows the page state that was sent, the token use, the tool calls, the actions and any images.

## Outside agents through MCP

With `mcp=True`, an agent such as Claude Code can use a page too. It is not an engine: the agent runs its own model, and Glimpse serves it tools.

[`mcp_server.py`](../src/glimpse/mcp_server.py) mounts an endpoint on your app's own server. The user presses **Agent** in the panel, which creates a token for that browser. A request with the token reaches the `ChatSession` of the tab used last, and goes through the same capture, tools, approval cards and Undo. `get_page` returns the same text a model would get, and the panel lists what the agent does. [mcp.md](mcp.md) has the setup and the security rules.

## State, threads and lifetime

| What | Lives in | Ends when |
|---|---|---|
| Conversation, history, totals | The `ChatSession` of one panel | The page is reloaded or closed. `keep_history=` saves it, as text, in NiceGUI's per-tab storage, and `history=` in a folder or bucket ([history.md](history.md)) |
| Snapshot | The turn it answers | With the conversation |
| Engine | One per `attach()` call. At module level, one for all users | The app stops, or the page goes |
| MCP tokens | Memory of the app | The user disconnects, or the browser's last tab closes |

An engine may serve many users, so it must not keep a conversation. Everything about a session arrives in `respond()`.

| Work | Runs on |
|---|---|
| The walk | The event loop. It only references data, so it is quick |
| Projection, redaction, statistics, budget | A worker thread |
| Read tools, and engines that are plain functions | A worker thread |
| Actions, `look_at`, async engines | The event loop |

A question can end early in three ways. The user presses Stop, the client goes away, or the engine is silent for `request_timeout` seconds (300 by default, not counting time spent on an approval card). In each case the session closes the engine's stream.

## Extension points

| To do this | Use | Guide |
|---|---|---|
| Bring your own agent or model | `attach(engine=...)` | [Above](#engines-and-adding-your-own-agent), [engines.md](engines.md) |
| Let the assistant do something | `@glimpse.action`, `attach(actions=[...])` | [actions.md](actions.md) |
| Read a custom component | `glimpse.register_extractor()` | [Below](#reading-a-custom-component) |
| Explain an element, or add data to it | `glimpse.describe()` | [getting-started.md](getting-started.md#annotate-only-if-you-want-to) |
| Withhold or clean data | `glimpse.exclude()`, `exclude_fields=`, `redact=`, `redact_image=` | [security.md](security.md#controlling-what-is-sent) |
| Change the text format of the page | `serializer=`, a function `(page, detail) -> str` | [data-flow.md](data-flow.md#swapping-the-serializer) |
| Count tokens exactly | `count_tokens=` | [models.md](models.md) |
| Collect ratings of answers | `on_feedback=` | [getting-started.md](getting-started.md#collect-feedback) |
| Trace and measure | `telemetry=`, `on_usage=`, `on_action=` | [observability.md](observability.md) |

### Reading a custom component

If your app has a component Glimpse does not know, register an extractor for its class:

```python
class Gauge(ui.element):
    def __init__(self, title: str, value: float, unit: str) -> None:
        super().__init__('div')
        self.title, self.value, self.unit = title, value, unit


def read_gauge(element, walker) -> glimpse.ElementSnapshot:
    return glimpse.ElementSnapshot(
        id=f'gauge-{element.id}', kind='gauge', label=element.title,
        value=element.value, has_value=True, state={'unit': element.unit},
        dom_id=element.html_id, handle=element.id,
    )


glimpse.register_extractor(Gauge, read_gauge)
```

The model then sees `[gauge-15] gauge "Fuel" = 40`, with the unit under it. Set `table=` or `series=` on the snapshot instead of a value, and the read tools and the budget work on it too. `dom_id` lets a click on a source scroll to the element.

## Rules the design keeps

[`tests/test_architecture.py`](../tests/test_architecture.py) enforces the first four.

1. **Only the adapter imports NiceGUI.** Another framework would need its own adapter, not a new core.
2. **Undocumented NiceGUI APIs live in one file**, [`_compat.py`](../src/glimpse/adapters/nicegui/_compat.py), and private attributes are not used at all. [nicegui-internals.md](nicegui-internals.md) lists what Glimpse relies on.
3. **No session or page data at module level.** One user's page can never reach another user.
4. **NiceGUI is the only required dependency.** Provider SDKs and agent frameworks load when an engine first needs them.
5. **Page text and model text are both untrusted.** One is fenced on the way in, the other is sanitized on the way out.
6. **Gaps in the data are announced.** A shortened table, a browser that did not answer or a withheld element leaves a note the model can read.

## Source map

| File | Holds |
|---|---|
| [`adapters/nicegui/attach.py`](../src/glimpse/adapters/nicegui/attach.py) | `attach()` and its options |
| [`adapters/nicegui/capture.py`](../src/glimpse/adapters/nicegui/capture.py) | The walk and the visibility rules |
| [`adapters/nicegui/extractors.py`](../src/glimpse/adapters/nicegui/extractors.py) | One reader per widget |
| [`adapters/nicegui/probe.py`](../src/glimpse/adapters/nicegui/probe.py) | Browser state: filters, sort, zoom, legend |
| [`adapters/nicegui/screenshot.py`](../src/glimpse/adapters/nicegui/screenshot.py) | Images of single elements |
| [`adapters/nicegui/view_actions.py`](../src/glimpse/adapters/nicegui/view_actions.py) | The built-in view actions |
| [`adapters/nicegui/controls.py`](../src/glimpse/adapters/nicegui/controls.py) | Setting the page's controls |
| [`compute.py`](../src/glimpse/compute.py), [`adapters/nicegui/scratch_pad.py`](../src/glimpse/adapters/nicegui/scratch_pad.py) | The scratch pad: values computed from the snapshot, and the charts, tables and text that show them |
| [`adapters/nicegui/ask_button.py`](../src/glimpse/adapters/nicegui/ask_button.py) | The button that asks about one element |
| [`adapters/nicegui/panel.py`](../src/glimpse/adapters/nicegui/panel.py), [`panel.js`](../src/glimpse/adapters/nicegui/panel.js) | The panel, on the server and in the browser |
| [`adapters/nicegui/mcp.py`](../src/glimpse/adapters/nicegui/mcp.py), [`mcp_server.py`](../src/glimpse/mcp_server.py) | Outside agents |
| [`session.py`](../src/glimpse/session.py) | One conversation: questions, approvals, Undo, history, limits |
| [`history.py`](../src/glimpse/history.py) | Saved conversations: the files, the store interface, and saving without holding up answers |
| [`labels.py`](../src/glimpse/labels.py) | Every text the panel shows, and swapping them for `labels=` |
| [`page.py`](../src/glimpse/page.py) | `PageContext`, `ElementSnapshot`, `TableData`, `Series` |
| [`builder.py`](../src/glimpse/builder.py), [`serialize.py`](../src/glimpse/serialize.py), [`summarize.py`](../src/glimpse/summarize.py), [`tokens.py`](../src/glimpse/tokens.py) | The budget, the text format, statistics, token estimates |
| [`prompt.py`](../src/glimpse/prompt.py), [`followups.py`](../src/glimpse/followups.py) | System prompt, fences, follow-up questions |
| [`tools.py`](../src/glimpse/tools.py), [`actions.py`](../src/glimpse/actions.py), [`images.py`](../src/glimpse/images.py) | Read tools, `@glimpse.action`, checked images |
| [`engine.py`](../src/glimpse/engine.py), [`events.py`](../src/glimpse/events.py), [`engines/`](../src/glimpse/engines) | The engine contract, its events, the built-in engines |
| [`sanitize.py`](../src/glimpse/sanitize.py) | Model output to safe blocks |
| [`telemetry.py`](../src/glimpse/telemetry.py) | OpenTelemetry traces and metrics |
