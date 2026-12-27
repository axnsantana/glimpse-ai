# Glimpse

[![PyPI](https://img.shields.io/pypi/v/glimpse-ai)](https://pypi.org/project/glimpse-ai/)
[![Python](https://img.shields.io/pypi/pyversions/glimpse-ai)](https://pypi.org/project/glimpse-ai/)
[![CI](https://github.com/axnsantana/glimpse-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/axnsantana/glimpse-ai/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/axnsantana/glimpse-ai/blob/main/LICENSE)

Add an AI assistant that can see the page to your [NiceGUI](https://nicegui.io) app, in one line.

![Glimpse beside a sales dashboard. The user asks how many orders are shown, and the assistant answers 240. The user then filters the grid's Region column to EMEA and asks again, and the assistant answers 80 of the 240 orders](https://raw.githubusercontent.com/axnsantana/glimpse-ai/main/docs/images/glimpse-demo.gif)

```python
from nicegui import ui
import glimpse

@ui.page('/')
def dashboard():
    ui.echart({...})
    ui.aggrid({...})
    glimpse.attach()    # That's it

ui.run()
```

Users get a side panel where they can ask about what is on their screen. The assistant reads the live page when they ask, including their filters, sort order and chart zoom, and what is on other tabs or in collapsed sections. You do not annotate anything or pass it any data.

### Let it show the answer

One argument lets the assistant filter, sort, zoom charts and move maps. These only change the view, so they run at once, with Undo. Here it finds the region with the most incidents in the table, then zooms the map to it.

```python
@ui.page('/')
def incidents():
    ui.leaflet(center=(40.0, -3.6), zoom=5)
    ui.aggrid({...})
    glimpse.attach(view_actions=True, context='Each dot on the map is a row of the table.')
```

![A map and a table of electrical incidents in Spain. The user asks which region has the most incidents and to show it on the map. The assistant answers Andalusia, with 8 of the 18, and the map zooms there and shows the details of each incident. Asked for the cause, it answers that most are storms](https://raw.githubusercontent.com/axnsantana/glimpse-ai/main/docs/images/map-demo.gif)

Glimpse cannot read what is drawn on a map, so `context=` says what the dots are. The whole page is in [example 18](https://github.com/axnsantana/glimpse-ai/blob/main/examples/18_incident_map.py).

### Let it act, with approval

Give it your own functions too. Anything beyond a change to the view waits until the user presses Allow.

```python
@glimpse.action(level='consequential', label='Switch an order to express')
def expedite_order(order: str) -> str:
    """Ship one order by express. The warehouse is told at once."""
    ...  # Your code
    return f'{order} now ships by express.'

glimpse.attach(actions=[expedite_order], view_actions=True)
```

![The user asks to see only the delayed orders, and the assistant filters the table to 4. The user asks to ship SO-1003 by express, and a card asks for approval first. After Allow, the order turns to Express, and Undo then removes the filter](https://raw.githubusercontent.com/axnsantana/glimpse-ai/main/docs/images/approval-demo.gif)

### Let it set the page's controls

`view_actions=True` also covers your dropdowns, toggles, switches, sliders and date fields. Setting one runs your `on_change`, so the user is asked first, unless you say that the control only changes the view.

```python
region = ui.select(['All', 'EMEA', 'Americas', 'APAC'], value='All', label='Region', on_change=refresh)
glimpse.describe(region, control='allow')                  # Set it at once

ui.switch('Daily email report', on_change=schedule_email)  # Ask the user first

glimpse.attach(view_actions=True)
```

![A sales page with a Region dropdown, period buttons and a daily email switch. The user asks to show EMEA in Q4, and the assistant sets both controls, so the chart and the total change. The user asks to turn on the daily email report, and a card asks for approval first. After Allow, the switch turns on](https://raw.githubusercontent.com/axnsantana/glimpse-ai/main/docs/images/controls-demo.gif)

`control=False` keeps the assistant off a control. More in [page controls](https://github.com/axnsantana/glimpse-ai/blob/main/docs/actions.md#page-controls).

### Let it build charts

The chat is too narrow for a chart, so give the assistant an area of your page. It fills this scratch pad with charts, tables and text when the user asks. Glimpse computes the values from the page, so the numbers in a chart or a table are never the model's own.

```python
area = ui.card().classes('w-full')
glimpse.attach(scratch_pad=area)
```

![A page with an orders table and an empty Analysis tab. The user asks to plot sales by month, and the Analysis tab opens with a bar chart. The user asks for a line chart with one line per region, and the same chart changes](https://raw.githubusercontent.com/axnsantana/glimpse-ai/main/docs/images/scratch-pad-demo.gif)

The whole page is in [example 20](https://github.com/axnsantana/glimpse-ai/blob/main/examples/20_scratch_pad.py), and the details are in [the scratch pad](https://github.com/axnsantana/glimpse-ai/blob/main/docs/scratch-pad.md).

### Ask about one chart

Put a small button next to a chart, a table or a card, and one click asks about exactly that element. There are no buttons unless you add them.

```python
chart = ui.echart({...})
glimpse.ask_button(chart, 'Explain revenue and cost')
```

![Two charts, each with a small sparkle button. A click on the first opens the assistant, which explains revenue and cost. A click on the second gets an explanation of revenue by product](https://raw.githubusercontent.com/axnsantana/glimpse-ai/main/docs/images/ask-demo.gif)

<sub>Recorded with DeepSeek V4.1 Flash. Waiting times are shortened, and the answers are unedited.</sub>

> **Status: young, and tested in a real browser.** Claude Opus 5.5 answered all 30 reference questions about a dashboard correctly, in one run with a simple scorer. That is a good early sign, not a full evaluation. See [known limits](https://github.com/axnsantana/glimpse-ai/blob/main/docs/known-limits.md).

## Install

```bash
pip install "glimpse-ai[anthropic]"
```

Pick the extra for your model: `anthropic`, `vertex` for Google Cloud Vertex AI, `gemini`, `openai` for OpenAI and local models, `adk` for Google ADK agents, or `langgraph` for LangGraph and LangChain agents. Add `otel` for OpenTelemetry traces and metrics, and `mcp` to let agents such as Claude Code use your pages. The package is `glimpse-ai`, and you import it as `glimpse`. Python 3.11 or later and NiceGUI 3.19 or 4 are required.

## Try it

No API key is needed. Without one, the panel runs in a clearly labelled offline demo mode that answers from simple rules over the page.

```bash
git clone https://github.com/axnsantana/glimpse-ai && cd glimpse-ai
conda env create -f environment.yml && conda activate glimpse
python examples/02_sales_dashboard.py
```

For real answers, set `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` on the server, point it at a Google Cloud project for Vertex AI, or run a local model. See [Choosing a model](https://github.com/axnsantana/glimpse-ai/blob/main/docs/models.md).

## Examples

Each one is a small runnable app, and each one runs in the test suite as it ships.

| | Example | Shows |
|---|---|---|
| 01 | [Quickstart](https://github.com/axnsantana/glimpse-ai/blob/main/examples/01_quickstart.py) | One line, and answers that follow the screen |
| 02 | [Sales dashboard](https://github.com/axnsantana/glimpse-ai/blob/main/examples/02_sales_dashboard.py) | `ui.echart`, `ui.plotly`, `ui.aggrid`, `ui.table`, inputs and tabs, with no annotations |
| 03 | [Large data](https://github.com/axnsantana/glimpse-ai/blob/main/examples/03_large_data.py) | 200,000 points inside a 6,000-token budget |
| 04 | [Multi-page apps](https://github.com/axnsantana/glimpse-ai/blob/main/examples/04_multi_page.py) | One call for a whole app, including sub pages |
| 05 | [Existing layouts](https://github.com/axnsantana/glimpse-ai/blob/main/examples/05_existing_layout.py) | Sharing a page with drawers and hostile CSS |
| 06 | [Custom engines](https://github.com/axnsantana/glimpse-ai/blob/main/examples/06_custom_engine.py) | Your own agent, in as little as one async generator |
| 07 | [Choosing a model](https://github.com/axnsantana/glimpse-ai/blob/main/examples/07_choose_your_model.py) | Cloud or local models, prompts, usage and limits |
| 08 | [Privacy and security](https://github.com/axnsantana/glimpse-ai/blob/main/examples/08_privacy_and_security.py) | Secrets stay out, and a compromised model cannot exfiltrate data |
| 09 | [Developer context](https://github.com/axnsantana/glimpse-ai/blob/main/examples/09_developer_context.py) | Adding what the screen cannot show |
| 10 | [Two users](https://github.com/axnsantana/glimpse-ai/blob/main/examples/10_two_users.py) | Sessions that never see each other |
| 11 | [Cloud and agents](https://github.com/axnsantana/glimpse-ai/blob/main/examples/11_cloud_and_agents.py) | Vertex AI with a project and region, the council engine, and your own ADK agent |
| 12 | [Page actions](https://github.com/axnsantana/glimpse-ai/blob/main/examples/12_actions.py) | Letting the assistant change the page, with approval for anything beyond the view |
| 13 | [Observability](https://github.com/axnsantana/glimpse-ai/blob/main/examples/13_observability.py) | One OpenTelemetry trace per question, with no page text in it by default |
| 14 | [Screenshots](https://github.com/axnsantana/glimpse-ai/blob/main/examples/14_screenshots.py) | Looking at a map, a 3D scene and a matplotlib chart it cannot read as data |
| 15 | [Agents through MCP](https://github.com/axnsantana/glimpse-ai/blob/main/examples/15_mcp.py) | Claude Code or another agent uses the page, with the same tools and approval cards |
| 16 | [Decision room](https://github.com/axnsantana/glimpse-ai/blob/main/examples/16_decision_room.py) | A team of Google ADK agents reads a map, charts and tables, recommends a decision, and applies it once the user approves |
| 17 | [LangGraph](https://github.com/axnsantana/glimpse-ai/blob/main/examples/17_langgraph.py) | Your own LangGraph agent, and a team of them, on a page they can read and change |
| 18 | [Incident map](https://github.com/axnsantana/glimpse-ai/blob/main/examples/18_incident_map.py) | The assistant finds the answer in a table and zooms the map to it, with one call to `attach()` |
| 19 | [Saved conversations](https://github.com/axnsantana/glimpse-ai/blob/main/examples/19_saved_conversations.py) | Users reopen and continue past conversations after a restart, from a folder or a bucket |
| 20 | [Scratch pad](https://github.com/axnsantana/glimpse-ai/blob/main/examples/20_scratch_pad.py) | The assistant builds charts, tables and reports in an area of the page |

## What makes it different

Passing data to a chat function by hand works until users start filtering. Then a hand-wired assistant answers from all the rows while the user looks at a few. Glimpse reads the view the user actually has, on each question.

| | |
|---|---|
| **Sees the applied view** | Grid filters and sort, chart zoom and hidden series, table sort and inputs, on the current tab and in other tabs, slides and collapsed sections |
| **Stays inside a budget** | Large tables and series become statistics computed in Python, plus a visible "Showing 50 of 12,000 rows" and read-only tools to fetch more |
| **Shows its work** | "What the assistant saw" under each answer, and sources that scroll to the element used |
| **Safe by default** | Passwords withheld, hidden text ignored, images and external links in answers disabled, sessions isolated. See [what is sent to the model](https://github.com/axnsantana/glimpse-ai/blob/main/docs/security.md#what-is-sent-to-the-model-provider) and how to withhold more |
| **Your model** | Claude and Gemini, on their APIs or on Vertex AI, OpenAI, local models, a council of models that checks its answers, a Google ADK or LangGraph agent, or your own. No cloud service of ours, and no agent framework required |
| **Acts when you allow it** | Optional: `view_actions=True` lets it filter, sort, set the page's controls, zoom charts, move maps and open tabs, with Undo. Mark your own functions with `@glimpse.action`, and anything beyond a change to the view waits for the user to approve it. See [page actions](https://github.com/axnsantana/glimpse-ai/blob/main/docs/actions.md) |
| **Builds charts when you allow it** | Optional: `scratch_pad=area` gives it an area of your page for charts, tables and reports. The values are computed from the page, not by the model. See [the scratch pad](https://github.com/axnsantana/glimpse-ai/blob/main/docs/scratch-pad.md) |
| **Looks when you allow it** | Optional: `screenshots="unreadable"` lets it look at an image of a map, a 3D scene or another widget it cannot read as data, when a question needs it. See [screenshots](https://github.com/axnsantana/glimpse-ai/blob/main/docs/screenshots.md) |
| **Open to your agents** | Optional: `mcp=True` lets Claude Code, Claude Desktop or Cursor use a page the user paired from the panel, with the same tools, approval cards and Undo. See [agents through MCP](https://github.com/axnsantana/glimpse-ai/blob/main/docs/mcp.md) |
| **Suggests what to ask next** | Up to 3 follow-up questions as buttons under each answer, written in the same answer at no extra request. `follow_ups=False` turns them off. The user can also drag the panel wider, and the browser remembers it |
| **Answers you can use** | A copy button under each answer, which pastes tables into a spreadsheet as cells. Optional: `on_feedback=` adds thumbs up and down with a comment, and hands them to your function |
| **Fits your app** | `glimpse.ask_button(chart, 'Explain this chart')` puts a question next to any element, and `labels=` puts the panel in your words or your language |
| **Remembers when you allow it** | Optional: `keep_history=True` keeps the conversation when the user reloads the page in the same browser tab. `history='gs://my-bucket/glimpse'` saves conversations in a folder or a bucket, so that users can reopen them later. See [saved conversations](https://github.com/axnsantana/glimpse-ai/blob/main/docs/history.md) |
| **Small** | NiceGUI is the only required dependency |

![The panel beside a host app with its own drawers and hostile CSS](https://raw.githubusercontent.com/axnsantana/glimpse-ai/main/docs/images/existing-layout.png)

## How it works

```text
Page (NiceGUI) -> Adapter -> PageContext -> Context builder -> Engine -> Model -> Sanitizer -> Panel
```

Everything runs in your NiceGUI process. Read [Architecture](https://github.com/axnsantana/glimpse-ai/blob/main/docs/architecture.md) to see how the page is read, how actions work and how to plug in your own agent, and [Data flow](https://github.com/axnsantana/glimpse-ai/blob/main/docs/data-flow.md) to see what goes where.

## Docs

- [Getting started](https://github.com/axnsantana/glimpse-ai/blob/main/docs/getting-started.md)
- [Choosing a model](https://github.com/axnsantana/glimpse-ai/blob/main/docs/models.md)
- [Engines: direct, council, ADK, LangGraph and your own](https://github.com/axnsantana/glimpse-ai/blob/main/docs/engines.md)
- [Page actions](https://github.com/axnsantana/glimpse-ai/blob/main/docs/actions.md)
- [Screenshots](https://github.com/axnsantana/glimpse-ai/blob/main/docs/screenshots.md): images of widgets with no readable data
- [Agents through MCP](https://github.com/axnsantana/glimpse-ai/blob/main/docs/mcp.md): Claude Code and other agents on your pages
- [Architecture](https://github.com/axnsantana/glimpse-ai/blob/main/docs/architecture.md): how Glimpse is built, and where your code plugs in
- [Data flow](https://github.com/axnsantana/glimpse-ai/blob/main/docs/data-flow.md)
- [Observability](https://github.com/axnsantana/glimpse-ai/blob/main/docs/observability.md): OpenTelemetry traces and metrics
- [Visibility policy](https://github.com/axnsantana/glimpse-ai/blob/main/docs/visibility-policy.md): what counts as "seen"
- [Security and privacy](https://github.com/axnsantana/glimpse-ai/blob/main/docs/security.md)
- [Deploying behind a reverse proxy](https://github.com/axnsantana/glimpse-ai/blob/main/docs/deploying.md)
- [Known limits](https://github.com/axnsantana/glimpse-ai/blob/main/docs/known-limits.md)
- [Releasing](https://github.com/axnsantana/glimpse-ai/blob/main/docs/releasing.md)
- [Versioning](https://github.com/axnsantana/glimpse-ai/blob/main/docs/versioning.md)
- [NiceGUI internals](https://github.com/axnsantana/glimpse-ai/blob/main/docs/nicegui-internals.md)
- [Requirements status](https://github.com/axnsantana/glimpse-ai/blob/main/docs/requirements-status.md): each SRS requirement and its evidence
- [Going public](https://github.com/axnsantana/glimpse-ai/blob/main/docs/going-public.md): the steps to release the code and publish the presentation page in `site/`

## Development

Contributions are welcome. Start with [CONTRIBUTING.md](https://github.com/axnsantana/glimpse-ai/blob/main/CONTRIBUTING.md).

```bash
conda env create -f environment.yml && conda activate glimpse
pytest                # Fast tests, including every example
pytest -m e2e         # Real Chrome against the real examples
ruff check src tests examples
```

`pytest -m live` scores a real model on the reference question set (about 143,000 input and 5,600 output tokens on Claude Opus 5.5) and checks real requests against the budget with the free token counting endpoint. See [tests/test_fidelity.py](https://github.com/axnsantana/glimpse-ai/blob/main/tests/test_fidelity.py).

## License

[MIT](https://github.com/axnsantana/glimpse-ai/blob/main/LICENSE)
