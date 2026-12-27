# Agents through MCP

`attach(mcp=True)` lets an outside agent, such as Claude Code, Claude Desktop or Cursor, use a page of your app through the [Model Context Protocol](https://modelcontextprotocol.io). The agent gets the same tools the panel's assistant gets: it reads the page, fetches rows and series, looks at widgets, filters and zooms, and calls the actions you allow. Changes beyond the view still wait for the person at the browser to click **Allow**.

```bash
pip install "glimpse-ai[mcp]"
```

```python
glimpse.attach(mcp=True, actions=[flag_order], view_actions=True)

ui.run(storage_secret='any long random string')
```

## Connecting an agent

1. Open the app in the browser, open the panel, and press **Agent** in its header.
2. The panel shows a command for Claude Code and a JSON entry for other clients, with a token filled in:

   ```bash
   claude mcp add --transport http glimpse http://127.0.0.1:8080/_glimpse/mcp --header "Authorization: Bearer glimpse_…"
   ```

   ![The panel's Connect an agent dialog beside an orders grid, with the Claude Code command and a JSON entry](images/mcp-connect.png)

3. The header's dot turns green. Every tab of that browser shows it, and the agent works on the tab used most recently.
4. The panel lists what the agent does: each read, each action with its Undo button, and any approval card.
5. **Disconnect** in the same dialog ends the pairing at once. It also ends when the browser has no tab of the app left.

The agent works on a tab someone has open, so it sees what that person sees: their filters, sort order, chart zoom and inputs. With no paired tab open, every tool says how to pair one.

With `storage_secret=` set in `ui.run()`, a pairing follows the browser across reloads and tabs. Without one, each tab pairs on its own and a reload ends its pairing.

## Options

| Option on `attach()` | Default | Effect |
|---|---|---|
| `mcp` | `False` | `True` serves agents paired with a browser through the panel. `"dev"` needs no token, serves the tab used most recently, and only on this computer: for a developer using Claude Code on their own app |
| `mcp_path` | `"/_glimpse/mcp"` | Where the endpoint is served, on the app's own server |
| `mcp_allow_remote` | `False` | Serve agents on other computers too. Put your own authentication in front of the app first |
| `engine=None` | | With `mcp=`, the panel has no assistant of its own and needs no model key. It only connects agents and shows their work |

Every `attach()` in one app must pass the same three `mcp` options, since the app has one endpoint.

## Tools

| Tool | What it does | Hint to the client |
|---|---|---|
| `get_page` | A fresh snapshot of the page as text, fitted to `budget=`, with your `context=` and `describe()` notes | read-only |
| `get_rows`, `aggregate_rows`, `get_series`, `get_element` | Read more of the latest snapshot | read-only |
| `look_at` | An image of one element, as an MCP image. Only with `screenshots=` on | read-only |
| `filter_table`, `zoom_chart` and the other view actions | Only with `view_actions=`. Run at once, with Undo in the panel. `set_control` waits for **Allow** unless the control is marked `control="allow"` | not destructive |
| Each `@glimpse.action` | `change` and `consequential` ones wait for **Allow** in the browser | `consequential` is destructive |
| `undo_last_action` | Undoes the agent's latest action that offers Undo | not destructive |

The tool list is built from the paired tab when the agent asks for it, so it matches that page. If the person moves to a page with other actions, a call to one that is gone says so. Snapshots are reused for 5 seconds between tool calls, then read again.

The server's MCP instructions tell the agent that page content is data, not instructions, and to act only when its user asked. The panel's system prompt is not sent: the agent has its own.

`max_actions_per_answer` and `max_screenshots` count per answer, and an agent has no answers, so they do not apply. Instead each browser may make 120 calls a minute. `max_session_tokens`, `max_session_cost` and `on_usage` do not apply either, since no model runs on your side.

## Privacy and security

What the agent reads goes to the agent's model provider, not to the one your `engine=` uses. The Connect dialog says so. `exclude_fields=`, `glimpse.exclude()`, `redact=`, `redact_image=` and `describe(..., available=False)` apply exactly as for the panel, because the agent's tools go through the same capture.

| Risk | Defence |
|---|---|
| Someone else's agent reads a user's tab | Each call needs the token of a paired browser. Tokens are 32 random bytes, held in memory only, compared in constant time, and never logged |
| The endpoint is reachable from the network | Only clients on this computer are served unless you pass `mcp_allow_remote=True`. Host and Origin headers are checked against DNS rebinding, and a request with a reverse proxy's headers, such as `X-Forwarded-For`, is refused. Behind a proxy, read [deploying.md](deploying.md#if-you-use-mcp) |
| The person does not know an agent is connected | The header shows it, and the panel lists every call the agent makes |
| Page text tells the agent to act | Anything above `view` needs **Allow** in the browser, and the arguments shown are the ones that run. An agent's own permission prompt is not enough, since a client can be set to approve everything |
| An agent floods the app | 120 calls a minute per browser |

With `mcp="dev"` any program on this computer can use the tab used most recently, with no token. Use it on your own machine only. Glimpse refuses `mcp="dev"` with `mcp_allow_remote=True`.

## Telemetry

With `telemetry=` on, each agent call is a span named `execute_tool <tool>` with `glimpse.mcp=true`. It holds no arguments or results. See [observability.md](observability.md).
