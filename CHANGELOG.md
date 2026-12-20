# Changelog

## Unreleased

- **Agents through MCP.** `attach(mcp=True)` serves an MCP endpoint at `/_glimpse/mcp` on the app's own server, so Claude Code, Claude Desktop, Cursor and other MCP clients can use a page: `get_page`, the read tools, `look_at`, view actions, your `@glimpse.action` functions and `undo_last_action`. The agent works on a browser tab the user paired by pressing **Agent** in the panel, which shows a ready-to-paste command with a token. Actions beyond the view still wait for **Allow** in that tab, the panel lists everything the agent does, and **Disconnect** ends the pairing. Only clients on the same computer are served unless you pass `mcp_allow_remote=True`. `mcp="dev"` skips the token for local development. `engine=None` gives a panel for agents only, with no model key. Install with `pip install "glimpse-ai[mcp]"`. See [docs/mcp.md](docs/mcp.md) and example 15.
- With `mcp=` on, action names `get_page`, `undo_last_action` and `look_at` are reserved.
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
