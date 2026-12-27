# Examples

These examples are how Glimpse is specified and tested: `tests/test_examples.py` runs each one as it ships, so what you read here works. Every file starts with what to try.

```bash
pip install -e ".[dev]"
python examples/01_quickstart.py
```

No API key is needed. Without one, the panel runs in offline demo mode and says so. It answers from simple rules, so it shows what Glimpse can see but not how well a model reasons. Set `ANTHROPIC_API_KEY` for real answers.

| Example | What it shows | Try this |
|---|---|---|
| [01_quickstart.py](01_quickstart.py) | One line adds an assistant to a page | Ask for the highest month, change the region, ask again |
| [02_sales_dashboard.py](02_sales_dashboard.py) | A full dashboard, read with no annotations, and a button that asks about one chart | Filter the Orders grid, zoom the chart, hide a series, and ask about them, or press the button below a chart |
| [03_large_data.py](03_large_data.py) | 200,000 points inside a 6,000-token budget | Ask for the trend, then open "What the assistant saw" |
| [04_multi_page.py](04_multi_page.py) | One call covers a multi-page app and sub pages | Move between pages and ask what is on each |
| [05_existing_layout.py](05_existing_layout.py) | Sharing a page with drawers and hostile CSS | Open the panel and watch the right drawer move over |
| [06_custom_engine.py](06_custom_engine.py) | Your own agent, in three forms | Visit `/`, `/protocol` and `/adapter` |
| [07_choose_your_model.py](07_choose_your_model.py) | Cloud or local models, prompts, usage and limits | Run with `GLIMPSE_MODEL=ollama:llama3.2` |
| [08_privacy_and_security.py](08_privacy_and_security.py) | Secrets stay out, attacks stay inert | Inspect `/`, then run the attack at `/red-team` |
| [09_developer_context.py](09_developer_context.py) | Adding what the screen cannot show | Flip the switch and ask about the notes |
| [10_two_users.py](10_two_users.py) | Two users on one server stay separate | Open `?user=ana` and `?user=ben` side by side |
| [11_cloud_and_agents.py](11_cloud_and_agents.py) | Vertex AI with a project and region, the council engine, and your own ADK agent | Ask the same question at `/`, `/council` and `/adk` |
| [12_actions.py](12_actions.py) | Page actions: the assistant changes the page, and asks first when it matters | Ask "Show only EMEA", then "Flag SO-1003 for review" |
| [13_observability.py](13_observability.py) | One OpenTelemetry trace per question, with no page text by default | Ask a question, then open `/traces` |
| [14_screenshots.py](14_screenshots.py) | The assistant looks at a map, a 3D scene and a matplotlib chart it cannot read as data | Ask "Which region sold more units?", then open "What the assistant saw" |
| [15_mcp.py](15_mcp.py) | An agent such as Claude Code uses the page through MCP: reads it, filters the grid, and asks before flagging an order | Press "Agent" in the panel, paste the command into Claude Code, and ask "What is on my dashboard?" |
| [16_decision_room.py](16_decision_room.py) | A team of ADK agents reads a map, charts and tables, recommends a stock transfer, and applies it once the user approves | Ask the first suggestion, read the evidence, press Allow, then Undo |
| [17_langgraph.py](17_langgraph.py) | Your own LangGraph agent at `/`, and a team at `/team`, with a page action | Ask "Set the Americas target to 580.", press Allow, then Undo |
| [18_incident_map.py](18_incident_map.py) | The assistant finds the region with the most incidents in a table and zooms the map to it, with `view_actions=True` and no action of its own | Ask "Which region has the most incidents? Show it on the map.", then Undo |
| [19_saved_conversations.py](19_saved_conversations.py) | Past conversations, saved for each user in a folder or a bucket | Ask a question, restart the server, then press "History" and continue |
| [20_scratch_pad.py](20_scratch_pad.py) | The assistant builds charts, tables and reports in an area of the page, with values computed from the page | Ask "Plot sales by month", then "Make it a line chart, one line per region" |

## Why this is useful

Passing data to a chat function by hand works for one chart. It gets harder once users can filter, sort, zoom and switch tabs, because then you have to keep the assistant in sync with every control.

Example 02 has a grid filter that exists only in the browser. Python does not know about it, so a hand-wired assistant would answer from all 240 rows while the user looks at 8. Glimpse reads the filter when the question is asked, and it answers from the same 8 rows.
