# Changelog

## Unreleased

- **The assistant can set the page's controls.** With `view_actions=True`, a new `set_control` action sets dropdowns, radio buttons, toggles, switches, checkboxes, sliders, ranges, number and date fields, with Undo. It asks the user first, because your `on_change` runs. `glimpse.describe(element, control="allow")` lets it set a control at once, and `control=False` keeps it off. If you already use `view_actions=True`, check for controls that grant a permission. See [docs/actions.md](docs/actions.md#page-controls).
- **`ui.table` can be searched and sorted.** `sort_table` and `clear_table_filters` now work on `ui.table`, and the new `search_table` shows the rows that contain a text.
- **Copy an answer.** Each answer has a copy button. Tables paste into a spreadsheet as cells, and a cell that would run as a formula is made harmless.
- **Rate an answer.** `attach(on_feedback=...)` adds thumbs up and down with an optional comment, and calls your function with a `glimpse.Feedback`. With `telemetry=` on, the rating also joins the answer's trace, and a `glimpse.feedback` metric counts them. The comment is recorded only when content capture is on.

## 0.8.2 (2026-12-23)

- **Fixed: `zoom_map` said the map did not move when it had.** This happened when the model asked for a zoom the map rounds, such as 6.5, or one outside the map's own limits. The assistant now waits for the zoom the map settles on, and says which one it is.
- **A new example and a clearer README.** [Example 18](examples/18_incident_map.py) finds the region with the most incidents in a table and zooms the map to it. The README now shows filtering, maps and approval in short recordings, each next to its code.

## 0.8.1 (2026-12-23)

- **Fixed: `redact=` did not run on section headings.** The titles of tabs, steps, slides and expansions reached the model as they were, for example an expansion titled with a customer's email address. The hook now runs on them too. If you use `redact=`, update.
- **Fixed: `inspector="full"` did not show the system prompt.** It showed only the developer context. It now shows both, for the direct, council, ADK and LangGraph engines. For your own ADK agent it shows the rules Glimpse adds, not your instruction, and for your own LangGraph graph it shows none. `telemetry=` with `content="full"` records the same prompt for ADK and LangGraph.
- **An architecture document.** [docs/architecture.md](docs/architecture.md) explains how a page is read, how it reaches an agent, how page actions run, and how to plug in your own agent.

## 0.8.0 (2026-12-22)

- **LangGraph and LangChain agents.** `attach(engine=...)` takes a compiled LangGraph graph or an agent from LangChain's `create_agent`. Add `middleware=[glimpse.LangGraphPage()]` to an agent, and it gets the page tools, your page actions with their approval cards, and Glimpse's rules for page data. `glimpse.LangGraphEngine` adds `answer_from=` for teams, and `build=` for graphs that take no middleware. `engine="langgraph"` builds one agent from `model=`. LangSmith gets nothing from these questions unless you pass `langsmith=True`, because its traces hold the page text. Install with `pip install "glimpse-ai[langgraph]"`. See [docs/engines.md](docs/engines.md#langgraph) and example 17.
- **An empty answer says so.** When an engine finishes without any text and without having acted, the panel now shows "The assistant finished without writing an answer. Please try again.", and the server log has a warning. Before, it showed nothing.
- While a page action or your agent's own tool runs, the panel says "Working" rather than "Reading more of the page".

## 0.7.0 (2026-12-22)

- **ADK workflows.** `attach(engine=...)` and `AdkEngine` take an ADK `Workflow`, which ADK recommends in place of `SequentialAgent`, `ParallelAgent` and `LoopAgent`, now deprecated. Every agent in the workflow gets the page tools, Glimpse's rules, the page, the question and the conversation so far. Before, a `Workflow` was refused. See [docs/engines.md](docs/engines.md#adk) for how to move, and what is not supported.
- Glimpse no longer repeats ADK's deprecation warning for `SequentialAgent`, `ParallelAgent` and `LoopAgent` on every question. You still get it once, from your own code, where you create the agent.
- **Fixed: an approved action could be reported as still waiting.** After the user pressed Allow, the model got the action's result but was not told that the user had approved it, so an answer could say that a finished action was still waiting for approval. It is now told.
- Example 16 uses a `Workflow`.

## 0.6.0 (2026-12-21)

- **Follow-up questions.** After each answer, the panel shows up to 3 questions the user might ask next, as buttons like the starter questions of an empty chat. A click asks the question. Only the latest answer has them, and they go away when the next question starts. The model writes them at the end of its answer, in a `<follow_ups>` block that Glimpse takes out before the answer reaches the browser or the history, so they cost a few output tokens and no extra request. On by default: `attach(follow_ups=5)` asks for more, `follow_ups=False` turns them off. With your own `system_prompt=`, add `glimpse.follow_up_rules()` to it to keep them. A custom engine can send its own with `Custom(glimpse.FOLLOW_UPS_EVENT, [...])`. With an ADK agent team and `answer_from=`, only the agents that answer are asked for them. The offline demo engine suggests questions its rules can answer.
- **Resize the panel.** The user can drag the panel's left edge to make it wider or narrower, or use the arrow keys on it. The browser remembers the width, a double-click on the edge goes back to `width=`, and the panel never takes more than 70% of the window. `attach(resizable=False)` turns this off.
- **Move a map.** A new built-in view action, `zoom_map`, centres a `ui.leaflet` map on a latitude and longitude at a zoom level, with Undo. The page state now says where each map is centred and how far it is zoomed.
- **Zoom any chart, by its labels.** `zoom_chart` now works on every `ui.echart` with a horizontal axis and on `ui.plotly`, not only on ECharts charts with a `dataZoom`. It takes a range of axis labels, dates or numbers, such as "Mon 21 Dec" to "Wed 23 Dec", as well as percentages. A chart without a `dataZoom` gets a hidden one for the zoom, which the mouse wheel and dragging do not move, and Undo removes it.
- **Images reach ADK agents.** With `screenshots=`, an ADK agent's `look_at` call now gets the image in the function response, as the direct engine does, instead of a note that it could not be sent. ADK has carried images in tool results since 2.14, the lowest version Glimpse supports. `look_at` is offered when every `LlmAgent` in your agent names a Claude or Gemini model, or when you pass `vision=True`. Images count toward the budget at the rule of the dearest model in the team.
- **Example 16, a decision room.** Three specialist ADK agents read a map, charts and tables in parallel, and a decision lead recommends a stock transfer and schedules it after the user approves it on a card, with Undo. The specialists can read the page but not act on it. It also runs on open models from Neuralwatt, with `NEURALWATT_API_KEY` and `pip install "glimpse-ai[litellm]"`.
- **`glimpse-ai[litellm]`** installs ADK with LiteLlm, for ADK agents on models behind any OpenAI-compatible API.
- **Fixed: areas and routes on a map were in the wrong place in screenshots.** Shapes drawn on a `ui.leaflet` map, such as polygons and lines, were shifted up and to the left in the image `look_at` sends, while tiles, markers and labels were right. A model could then place an area over the wrong city. Versions 0.3.0 to 0.5.0 have this bug.

## 0.5.0 (2026-12-20)

- **Agents through MCP.** `attach(mcp=True)` serves an MCP endpoint at `/_glimpse/mcp` on the app's own server, so Claude Code, Claude Desktop, Cursor and other MCP clients can use a page: `get_page`, the read tools, `look_at`, view actions, your `@glimpse.action` functions and `undo_last_action`. The agent works on a browser tab the user paired by pressing **Agent** in the panel, which shows a ready-to-paste command with a token. Actions beyond the view still wait for **Allow** in that tab, the panel lists everything the agent does, and **Disconnect** ends the pairing. Only clients on the same computer are served unless you pass `mcp_allow_remote=True`. `mcp="dev"` skips the token for local development. `engine=None` gives a panel for agents only, with no model key. Install with `pip install "glimpse-ai[mcp]"`. See [docs/mcp.md](docs/mcp.md) and example 15.
- With `mcp=` on, action names `get_page`, `undo_last_action` and `look_at` are reserved.
- **Keep the conversation across a reload.** `attach(keep_history=True)` shows the conversation again after the user reloads the page, or comes back to it in the same browser tab, and sends it to the model as history. It keeps the last 20 questions, or the number you pass. Each page keeps its own conversation. Only the questions, answers and action results are kept, as text in NiceGUI's per-tab server memory (`app.storage.tab`): no page snapshot, images or Undo. Sources from before the reload are named but no longer open. Session totals are kept too, so `max_session_tokens` and `max_session_cost` survive a reload. With `NICEGUI_REDIS_URL` set, tab storage lives in Redis, so `keep_history` is ignored with a warning. Off by default.
- **Tested behind nginx.** With nginx's default timeouts, answers stream, a model silent for 90 seconds still answers, an idle panel keeps working, and closing a tab stops the model call. [docs/deploying.md](docs/deploying.md) has the config, and what to check with `mcp=`.
- glimpse[mcp] refuses a request that carries a reverse proxy's headers, such as `X-Forwarded-For`, unless you pass `mcp_allow_remote=True`. A proxy on the same computer connects from loopback, so these requests looked local.
- **Clearer message when the model is busy.** An overloaded provider (503, or Anthropic's 529) now shows "The model is busy right now. Please try again in a moment." instead of "The model provider returned an error (503)", and 500, 502 and 504 say the provider had a temporary problem. A 429 from a quota that ran out, such as Gemini's daily free-tier limit or OpenAI's `insufficient_quota`, says the usage limit has been reached rather than "try again shortly". All providers and the ADK engine share these messages, and the status code stays in the server log.

## 0.4.0 (2026-12-19)

- **Screenshots.** `attach(screenshots="unreadable")` lets the assistant look at an image of a widget it cannot read as text, such as a map, a 3D scene, a picture or a bar chart drawn with matplotlib, through a new read-only `look_at` tool. `"all"` also covers charts it can read. It is off by default, offered only for elements on screen and only to models that take images (Claude, Gemini, and OpenAI's GPT-4o and later, or any model with `vision=True`). Images are captured in the user's browser, or rendered on the server for matplotlib, with withheld parts painted over. `describe(element, screenshot=False)` keeps an element out, `redact_image=` can change or withhold an image, `max_screenshots=` and `screenshot_size=` limit them, and images count toward the budget. The inspector shows each image sent. Custom engines can call `await page.capture(element_id)`. See [docs/screenshots.md](docs/screenshots.md) and example 14.
- **Text written before a tool call is no longer part of the answer.** A model that wrote "Let me look at chart-13." before calling a tool had that run into its answer, raw id included. It is kept on the turn as `before_tools`, and used as the answer only when nothing follows the tool call.
- A tool may return `glimpse.ToolResult(text, images)`. Provider conversations that can send images implement `add_tool_images()`.
- **Budget with no limit, or the model's whole window.** `attach(budget=None)` sends the whole page at full detail and the whole conversation, with no trimming. `budget="model"` uses the model's context window, less its output tokens: Glimpse knows Claude, Gemini and OpenAI's GPT-4o and later, and `DirectEngine(context_window=...)` covers any other model. The inspector says when there was no limit. See [docs/models.md](docs/models.md).
- **Page actions.** The assistant can now change the page when the user asks, through functions you mark with `@glimpse.action` and pass to `attach(actions=[...])`. Arguments come from type hints, and the description from the docstring. A `view` action runs at once. A `change` action asks the user on a card in the panel first, and a `consequential` one always does. The panel lists what each answer did, the history and the inspector record it, and `on_action` gets each call for an audit log. The direct, ADK and custom engines all go through the same approval step. The council only reads for now. Without `actions=`, nothing changes. See [docs/actions.md](docs/actions.md) and example 12.
- **Built-in view actions.** `attach(view_actions=True)` lets the assistant filter and sort `ui.aggrid`, zoom `ui.echart`, show or hide a series in `ui.echart` and `ui.plotly`, and open tabs, slides and collapsed sections, with no code of yours. They run at once, and each has an Undo button. An element on a tab never opened is opened first. Your own actions can offer Undo too, by returning `glimpse.Undoable(result, undo)`.
- `Tool` has a `level` and an async `run()`. Custom engines that call `await tool.run(arguments)` work with actions. Calling a read tool directly still works.
- **OpenTelemetry traces and metrics.** `attach(telemetry=True)`, or `GLIMPSE_TELEMETRY=1`, traces each question: the page capture, the budget fit, every model call and tool call, page actions with their approval wait and any later Undo, the council's roles, and your ADK agent's own spans in the same trace. Names follow the OpenTelemetry GenAI semantic conventions, and metrics cover durations, tokens, cost and session limits. Spans hold no page text, questions, prompts or answers unless you pass `glimpse.Telemetry(content="redacted")` or `"full"`. Install with `pip install "glimpse-ai[otel]"` and configure your own provider. See `docs/observability.md` and example 13.
- **Python 3.11 or later is required.** Python 3.10 is no longer supported. On 3.10, pip keeps installing Glimpse 0.3. With 3.11 as the floor, the `vertex`, `gemini` and `adk` extras install everything on every supported version, and NiceGUI 4 is always available.

## 0.3.0 (2026-11-22)

- **Other tabs, slides and collapsed sections are read.** The assistant now reads the content of every `ui.tab_panels` panel, every `ui.carousel` slide and every collapsed `ui.expansion`, not only what is shown, because these usually fold one view to save room. Entries the user cannot see now are marked as such, and the model is told to say where it found an answer. Pass `read_inactive_sections=False` to `attach()` to send only a summary of each, as before. Steppers, dialogs, menus and drawers are unchanged.
- **Filters left there carry over.** Grids and charts in those sections are probed too. A grid the user filtered keeps its filter after they leave its tab or collapse its section, and the assistant sees the filtered rows. A section that is not loaded in the page, such as a tab never opened, is read from the server, which is what it will show.
- **What is on screen keeps its detail.** When the page does not fit the budget, entries off screen give way first. `ContextReport.off_screen_detail_level` reports how far they fell, and `Detail.off_screen` lets a custom serializer do the same.
- **Sources open their section.** Clicking a source on another tab or slide, or in a collapsed section, opens it and scrolls to the element. Before, the click did nothing.

## 0.2.0 (2026-11-10)

- **NiceGUI 4.** Glimpse now supports NiceGUI 3.19 and 4. NiceGUI 4 needs Python 3.11, so on Python 3.10 pip keeps installing 3.19.
- A text input cleared with its clear button now reads as empty (`''`) on every NiceGUI version. On 3.19 the assistant used to see `null`.

## 0.1.0 (2026-11-09)

The first MVP: NiceGUI only, read-only, with direct, council, ADK, offline and custom engines. See `docs/requirements-status.md`.

- **Vertex AI.** `vertex:claude-...` and `vertex:gemini-...` models, configured with `project=` and `location=` or `GOOGLE_CLOUD_PROJECT` and `GOOGLE_CLOUD_LOCATION`, using Google credentials instead of an API key. Gemini also works with an API key, as `gemini:...`. New extras: `vertex`, `gemini` and `adk`.
- **Council engine.** `engine="council"` or `CouncilEngine`: an actor drafts, a critic checks the draft against the page with the same tools, and a mediator settles any disagreement. Not yet measured against the direct engine.
- **ADK engine.** Pass a Google ADK agent as `engine=`, or use `engine="adk"`. Glimpse adds the page tools and its rules for page data to a copy of the agent for each question.
- **Releases.** Publishing a GitHub release publishes to PyPI through trusted publishing. See `docs/releasing.md`.
- The sdist now includes only an explicit list of folders.

The PyPI package is `glimpse-ai`, because the name `glimpse` is taken. It is imported as `glimpse`. The earlier `0.0.1` on PyPI was an empty placeholder that reserved the name.
