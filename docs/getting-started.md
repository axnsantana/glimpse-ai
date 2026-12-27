# Getting started

Glimpse adds an assistant in a side panel to a NiceGUI app. It answers questions about what the user sees on the page, including filters, chart zoom, and the content of other tabs and collapsed sections, with no annotations in your code.

## Install

```bash
pip install "glimpse-ai[anthropic]"    # or [vertex] for Vertex AI, [gemini], [openai] for OpenAI and local models, [adk], [litellm] for ADK on OpenAI-compatible APIs, [langgraph]
pip install "glimpse-ai[otel]"         # optional: OpenTelemetry traces and metrics
pip install "glimpse-ai[gcs]"          # optional: saved conversations in Google Cloud Storage
pip install "glimpse-ai[mcp]"          # optional: let agents such as Claude Code use your pages
```

You import it as `glimpse`. Python 3.11 or later and NiceGUI 3.19 or 4 are required.

## Add it to a page

Put one call at the end of a page function:

```python
from nicegui import ui
import glimpse

@ui.page('/')
def dashboard():
    ui.echart({...})
    ui.aggrid({...})
    glimpse.attach()

ui.run()
```

Or call it once at module level to cover every page, including `ui.sub_pages` and script mode:

```python
glimpse.attach(skip_paths=['/login'])
```

## Connect a model

Set `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` on the server, or pass `model=`. See [models.md](models.md). Keep keys in your environment or in a `.env` file that git ignores.

For Vertex AI, use your Google credentials instead of a key, and name the project and location:

```python
glimpse.attach(model='vertex:claude-opus-5-5', project='my-project', location='global')
```

To have answers checked before they are shown, or to use your own Google ADK or LangGraph agent, see [engines.md](engines.md).

With no credentials, Glimpse runs in **offline demo mode**: it answers from simple keyword rules over the page, and the panel shows a banner saying so. This lets you try the examples without a key. It is not a replacement for a model.

## Check what the assistant sees

Under each answer, open **What the assistant saw**. It shows exactly what was sent and how much of the token budget it used. If an answer looks wrong, start here.

## Common options

| Option | What it does |
|---|---|
| `context=` | Facts the screen does not show, as a string or a function. End users can extract this text |
| `exclude_fields=` | Column or input names to withhold, as strings or compiled regular expressions |
| `redact=` | A function run on every string before it can leave the process |
| `budget=` | The most tokens one request may use. The default is 16,000. `"model"` uses the model's whole context window, and `None` sets no limit ([models.md](models.md)) |
| `visibility=` | `"visible"` (the default) or `"reachable"`. See [visibility-policy.md](visibility-policy.md) |
| `read_inactive_sections=False` | Send a summary of each inactive tab, carousel slide and collapsed expansion, instead of its content |
| `suggestions=` | Starter questions shown in an empty conversation |
| `follow_ups=` | Up to 3 questions the user might ask next, shown as buttons under the latest answer. On by default. Pass a number for more or fewer, or `False` for none |
| `keep_history=True` | Keep the conversation when the user reloads the page in the same browser tab, up to 20 questions or the number you pass. It stays in server memory for that tab |
| `history=`, `user=`, `keep_days=` | Save conversations in a folder or a bucket, so that users can reopen them later from any device ([history.md](history.md)) |
| `on_feedback=` | Adds thumbs up and down under each answer, with an optional comment. Your function gets a `glimpse.Feedback` ([below](#collect-feedback)) |
| `on_usage=`, `pricing=`, `max_session_tokens=`, `max_session_cost=` | Track and limit spending |
| `system_prompt=` | Replaces the built-in system prompt exactly. Add `glimpse.follow_up_rules()` to yours to keep follow-up questions |
| `push=False` | Overlay the page instead of making room for the panel |
| `labels=` | The panel's own texts in your words or your language, for everyone or by user ([labels.md](labels.md)) |
| `width=` | The panel's starting width, 400 pixels by default. The user can drag its left edge to resize it, and the browser remembers the width. `resizable=False` turns that off |
| `view_actions=True` | Let the assistant filter and sort tables, set controls, zoom charts, move maps and open tabs, each with Undo ([actions.md](actions.md)) |
| `scratch_pad=` | An empty area of the page where the assistant puts charts, tables and text the user asks for ([scratch-pad.md](scratch-pad.md)) |
| `actions=` | Your own functions marked with `@glimpse.action`. Anything beyond a change to the view waits for the user to approve it ([actions.md](actions.md)) |
| `screenshots=` | `"unreadable"` lets the assistant look at an image of a map, a 3D scene or another widget it cannot read as data ([screenshots.md](screenshots.md)) |
| `telemetry=True` | OpenTelemetry traces and metrics, with no page text by default ([observability.md](observability.md)) |
| `mcp=True` | Let Claude Code, Claude Desktop or Cursor use a tab the user paired from the panel ([mcp.md](mcp.md)) |

`help(glimpse.adapters.nicegui.attach)` lists them all.

## Annotate only if you want to

```python
glimpse.describe(chart, id='nps', description='Q3 used a new vendor.', value=lambda: {'target': 45})
glimpse.describe(region_select, control='allow')  # with view_actions=True, set it without asking
glimpse.exclude(secret_card)
```

## Put a question next to a chart

```python
chart = ui.echart({...})
glimpse.ask_button(chart, 'Explain this chart')
```

![Two charts, each with a small sparkle button. A click on the first opens the assistant, which explains revenue and cost. A click on the second gets an explanation of revenue by product](images/ask-demo.gif)

The small button opens the panel and asks about that element, so the right one is explained even when the page has several like it. The user sees only your question. There are no buttons unless you add them, so pick the few elements that need one. Place it wherever you like, and style it as any `ui.button`. Passing a card or a row asks about everything inside it. The button is off while an answer runs, and it also works when `attach()` is called once for the whole app.

## Collect feedback

Every answer has a copy button. Pass `on_feedback=` to also ask whether the answer was good:

```python
async def save(feedback: glimpse.Feedback) -> None:
    await db.save(feedback.id, feedback.rating, feedback.comment, feedback.question, feedback.answer)

glimpse.attach(on_feedback=save)
```

`rating` is `"up"` or `"down"`. The function runs when the user presses a thumb, and again with the same `id` if they add a comment or change their mind, so save by `id`. If it raises, the panel says the feedback was not saved. Glimpse keeps no copy. With `telemetry=` on, ratings are also in your traces and metrics ([observability.md](observability.md#user-feedback)).

## Next

- The [examples](../examples/README.md) show each feature in a running app
- [actions.md](actions.md) to let the assistant change the page
- [mcp.md](mcp.md) to let your own agents use the page
- [security.md](security.md) before you ship to customers, and [deploying.md](deploying.md) if it runs behind a reverse proxy
- [known-limits.md](known-limits.md) for what does not work yet
