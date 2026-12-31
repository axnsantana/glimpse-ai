# Known limits

This is version 0.9, and these are the limits we know of.

## How far it has been tested

**Tested with a real model.** Claude Opus 5.5 answered all 30 reference questions correctly, with a citation on each, using about 143,000 input and 5,600 output tokens. Four of them are asked from one tab and answered from another. In a separate run it answered 4 of 4 questions from a tab the user had left with a grid filter on it, a carousel slide not shown and a filtered grid in a collapsed expansion, and each answer said where the data was. It also picked the right tools on a 20,000-row table, answered from a filter set only in the browser, flagged a prompt injection in a table cell, and declined an exfiltration request. Treat this as an early sign:

- It was one run, on one dashboard, with questions whose answers are mostly in the context.
- The scorer only checks that the expected values appear in the answer.
- The reference questions run with the browser probe off. Browser filters were checked separately, in a few real-browser questions.
- No pass threshold has been set yet, because spike S1 has not run.

**The features new since 0.8.2** were tried in Chrome on 2026-12-27 with Claude Opus 5.5 and with DeepSeek V4.1 Flash on Neuralwatt, through ADK's `LiteLlm`: page controls with approval and Undo, `ui.table` search and sort, saved conversations in a local folder, the scratch pad, "Ask about this" buttons, `labels=` and ratings with telemetry. They worked with both, in one run of each, and the numbers on the scratch pad were right. Two mistakes in answers came up and are fixed: an old filter described as still on, and a copied internal note.

- **A lost connection reloads the page.** If the browser is offline for longer than NiceGUI's `reconnect_timeout`, NiceGUI reloads the page. A question that had not reached the server returns to the text box for the user to send, but the conversation is gone unless `keep_history=` is on, and so is an answer in progress. Before 0.9.2 the question was lost too. A question also vanished in three simultaneous test runs on a busy computer, and that case was never reproduced, so its cause is not certain ([#70](https://github.com/axnsantana/glimpse-ai/issues/70)).

**Not tested with a real provider:**

- **Screenshots.** Tried by hand on 2026-12-19 with real models in example 14: Claude Opus 5.5 and Gemini (`gemini-flash-latest`, `gemini-3.5-flash-lite`) answered every question about a 3D scene, a matplotlib chart and a map correctly, and looked only when the text could not answer. Gemini billed about 1,080 to 1,100 tokens per image, under the 1,120 Glimpse reserves. OpenAI has not received an image, and no real Gemini 2.x model was available to try the separate-part format, which the Gemini documentation does not cover.
- **OpenAI.** The code runs against the real SDK and a local server that imitates the API, but no request has reached OpenAI. The `gpt-5` default is an assumption.
- **Local models.** `ollama:` was only tested against the same local server, so the quality drop from a cloud model is unknown.
- **Other Claude models.** Only Opus 5.5 was run. The fallback path was never triggered by a real refusal.
- **Claude on Vertex AI.** It runs against the real SDK and a local server, with stand-in Google credentials. No request for Claude has reached Google Cloud, so region availability, quotas and real credential errors are untested for it.
- **Gemini.** Gemini on Vertex AI has answered real questions on a real Google Cloud project, in hand testing by the maintainer. It has not been scored on the reference questions, so how its quality compares with Claude is unknown. The Gemini API (`gemini:`) has not been tried for real. The `gemini-flash-latest` default is still an assumption, and the token estimate was calibrated on Claude.
- **The council engine.** Its flow is tested with scripted models only. Spike S3 has not run, so whether its extra calls give better answers is unknown. An approved draft appears in one piece rather than streaming.
- **The ADK engine.** Tested with the real ADK runner and a scripted model, and with ADK's Gemini class against a local server. The first real run was example 16's four-agent team on `anthropic:claude-opus-5-5`, in a browser, including `look_at` on a map and an approved action. The same example ran on 2026-12-21 on `neuralwatt:deepseek-v4.1-flash` through ADK's `LiteLlm`, with an approved action, a follow-up and Undo, but before map shapes were fixed in screenshots (see below), so the map image it got had the storm area in the wrong place. It has not been scored on the reference questions. No Gemini run has completed. Both of those runs used `SequentialAgent` and `ParallelAgent`. The example has since moved to ADK's `Workflow`, and three complete runs of it on 2026-12-22, on `neuralwatt:deepseek-v4.1-flash` with ADK 2.14, each proposed the right transfer, with an approved action, a follow-up and Undo. In the first, the answers wrongly said that the transfer was still waiting for approval after it had run. In the two after the fix in 0.7.0, they did not. No Claude or Gemini model has run a `Workflow` yet. See [engines.md](engines.md#adk) for what a workflow cannot do.
- **The LangGraph engine.** Tested with the real LangGraph and a scripted model, on LangChain 1.3.9 with LangGraph 1.2.4, the lowest versions supported, and on LangChain 1.7 with LangGraph 1.3. On 2026-12-22, example 17 ran in a browser on `neuralwatt:deepseek-v4.1-flash`. The single agent answered both questions correctly in each of two runs, with an approved action and Undo. The team first gave empty answers, because its lead took the other agents' text for its own. After the fix, three of three team runs were correct, but the lead sometimes mentioned its specialists to the user. The example's prompts now tell it not to. The same day, on `gemini-flash-latest`, the single agent answered both questions correctly, and the team answered the first, without mentioning its specialists. For the second, the team changed the target after approval, but the free daily limit of the Gemini API stopped it before it wrote an answer. With screenshots on example 14's page, DeepSeek read a 3D scene, a matplotlib chart and a map correctly, except that it described one marker as slightly off, and Gemini read the 3D scene from an image inside the tool result. No Claude or OpenAI model has run through this engine. See [engines.md](engines.md#langgraph) for what a graph cannot do.
- **Agents through MCP.** Tested with the MCP Python SDK's own client, in process and against a real server with a real browser, including pairing, approval cards and a reload. Claude Code 2.1 was tried by hand on 2026-12-19 with example 15: it read the page, filtered the grid, flagged an order after Allow, undid its filter, and was refused after Disconnect. Claude Desktop and Cursor have not been tried.

**Not tested in real conditions:**

- **Behind Caddy, Traefik or a cloud load balancer.** nginx with its default timeouts passed every check in [deploying.md](deploying.md), including 90 seconds of model silence and a tab closed mid-answer.
- **Assumption A4 is unchanged.** Direct demand for this product is still unproven.

## Agents through MCP

- **An agent needs a tab open.** It works on a page a person has open in a browser, never on a page of its own. Scripts that should run with no browser open are not covered.
- **HTTP only.** Clients that speak only stdio need a bridge, which Glimpse does not ship yet.
- **One endpoint per app,** and every `attach()` must agree on its options.
- **The tool list can go stale.** Clients read it once, so after the person moves to a page with other actions, a tool may be missing or gone until the client lists tools again.
- **Without `storage_secret=`,** each tab pairs on its own and a reload ends its pairing.

## Capture

- **Client-side edits in AG Grid are not seen.** The server reads its own copy of the rows and uses the browser only for their order and filtering. Call `grid.load_client_data()` to sync edits first.
- **Computed AG Grid columns** (`valueGetter`) and Quasar columns with a function as `field` cannot be read. The assistant is told which ones.
- **`ui.table` filter and sort** are reproduced on the server using Quasar's default rules, so a custom `sort` or `filter-method` on the client will not match.
- **Above 50,000 displayed grid rows**, the probe reports only the first 50,000, and the context says so.
- **Widgets without readable data:** `ui.leaflet`, `ui.scene`, `ui.image`, `ui.video`, `ui.audio`, `ui.highchart`, `ui.altair`, `ui.anywidget`, `ui.xterm` and unknown custom components appear only as "no readable data". With `screenshots=` on, the assistant can look at an image of them instead ([screenshots.md](screenshots.md)). You can add support for a widget with `glimpse.register_extractor()`.
- **Screenshots draw only an element's graphics:** its canvases, pictures, SVG drawings and video frame. HTML text and controls inside it, such as the labels of a `ui.scene`, are left out, and the model is told. Leaflet's attribution, popups and tooltips are the exception: their text is drawn on a plain box. Pictures from a site without CORS headers, and pictures that failed to load, are left out too. Only elements on screen can be captured. In 0.3.0 to 0.5.0, shapes on a `ui.leaflet` map, such as polygons and lines, are drawn away from their place; this is fixed in 0.6.0, and a browser test checks an area's position before and after the map is moved. Firefox and Safari have not been tried.
- **`ui.pyplot`** reads line data and titles only, not bars or scatter plots.
- **Unusual ECharts or Plotly data shapes** may read as empty or partial, for example custom series. Check the inspector. Radar charts, graphs, Sankey diagrams and other [complex charts](screenshots.md#complex-charts) are not read as text. With `screenshots=` on, the assistant can look at an image of them, and reads the values by eye.
- **Colour-based hiding**, such as white text on white, is not detected.
- **Plotly on a tab with `keep_alive=False`, or on a carousel slide.** After the user leaves it, Glimpse reads the chart unzoomed, because it is no longer mounted. Plotly may restore the old zoom when they come back. With the default `keep_alive=True` the zoom is read as it is.
- **Non-Latin text** is read normally, but the offline demo engine only matches ASCII words.

## Page controls

- **A slow `on_change`.** After setting a control, Glimpse waits 0.3 seconds and reads the page again. Work that takes longer is not in what the assistant then sees.
- **Undo sets the old value.** It runs `on_change` again, and does not reverse what your code did outside the page.
- **Not offered:** text fields, date pickers for several separate dates, date masks with month names, and a `ui.table` that loads its pages from the server.

## Scratch pad

- An item does not follow later changes on the page, and a reload empties the pad.
- Glimpse computes the values, but the model chooses the data and the calculation, and can choose wrong. Claude Opus 5.5 and DeepSeek V4.1 Flash each chose right in four of four requests in one run. How often they choose wrong was not measured.
- No stacked or combined charts, maps, percentiles, shares of a total or joins between two tables.

## Conversations

- With `history=`, the list shows the last 50 conversations of the page and has no search. Addresses that differ only in their query, such as `/report?year=2025` and `/report?year=2026`, count as one page. Two tabs that save the same conversation in the same moment can overwrite one another. See [history.md](history.md).
- `gs://` was tested with gcsfs against an emulator, not yet against a real bucket. Other fsspec addresses were not tested.
- Ratings are not kept over a reload, and answers from before the reload cannot be rated.
- A conversation lasts for one page load unless you pass `keep_history=True`. With it, a reload or coming back to the page in the same browser tab shows the conversation again, and the model gets it as history. Sources from before the reload are named but no longer open, and "What the assistant saw" is not kept, because the page it describes is gone. A new browser tab starts a new conversation. With `NICEGUI_REDIS_URL` set, NiceGUI keeps tab storage in Redis, so Glimpse ignores `keep_history` and logs a warning.
- With several server workers, each client stays on the worker that served it, as is usual for NiceGUI. Glimpse adds nothing for shared state.
- Earlier answers go back to the model as text only, so reasoning from earlier turns does not carry over.

## Labels

- `labels=` does not change the language of the answers. The model answers in the language of the question, unless your `system_prompt=` says otherwise.
- Texts from your own code or from a provider, such as an action's result, a model's error or a chart's title, are shown as they are. So are numbers in the inspector.

## Tokens

- The saving from prompt caching in [models.md](models.md) comes from one conversation with Claude Opus 5.5. Cached token counts for Gemini and ADK were only checked with simulated responses.
- `budget=` uses an estimate unless you pass `count_tokens=`. Real requests stayed within budget in every measured case, the closest at 81% of a 6,000-token budget, but this is not a hard guarantee. See [models.md](models.md).
- It limits input per request only. Output is limited separately, by `DirectEngine(max_output_tokens=...)`, and each tool round is its own request.
- The direct engine's prompt and tools take about 2,100 estimated tokens, so `attach()` refuses a budget under about 5,600 for it.
- The estimate was calibrated against Claude. Other models tokenize differently.

## Layout

- Opening the panel with `push=True` changes the page's right edge through a small stylesheet that only applies while the panel is open. Elements positioned with `position: fixed` that are not Quasar headers, footers or drawers may end up under the panel. Pass `push=False` to avoid this.
- The panel uses z-index 5900, under Quasar dialogs (6000) and above drawers. A page using higher values can cover it.

## Python below 3.12

The tests pass on Python 3.11, but stopping the server at the moment an answer finishes can delay shutdown by two seconds and log `Could not cancel ... tasks`. The stuck task is NiceGUI's outbox loop: on these Python versions `asyncio.wait_for` can swallow a cancel that lands in the same tick as its event. It only affects shutdown, not answers. We saw it only in tests that exit right after an answer, and a simple NiceGUI page with no Glimpse did not trigger it, so Glimpse's timing may contribute.

## Not in this version

Actions in the council engine, writing in text fields and filtering a `ui.table` by one column (see [actions.md](actions.md)), a second framework, an AG-UI inbound adapter, and a stdio bridge for MCP clients that cannot speak HTTP. See [requirements-status.md](requirements-status.md).
