# Security and privacy

A read-only assistant can still leak data. In several documented incidents, data left through a rendered image or link with no write tool involved. This page says what Glimpse does about it, and what stays your job.

## What Glimpse does

| Risk | Defence | Requirement |
|---|---|---|
| One user's data reaching another | Each snapshot comes from one client's element tree, and each conversation lives on that client. Nothing is stored at module level, and a test scans the code for it. With `keep_history=True` the conversation is kept in NiceGUI's per-tab server memory, as text only, and never in Redis | SEC-1 |
| Data exfiltration through images | Images in model output are never rendered. They become a text note, so no request is made | SEC-2 |
| Script or HTML in model output | Output is parsed into a tree on the server, and the panel builds DOM nodes with `textContent`. `innerHTML` is not used anywhere, and a test enforces it | SEC-2, SEC-9 |
| Data exfiltration through links | External links are not clickable unless the host is in `allowed_link_hosts`. Same-site paths stay clickable | SEC-3 |
| Unsafe output during streaming | Every update is sanitized on the server, so a half-streamed attack is also inert | SEC-3 |
| Prompt injection through page content | Page content goes in a fenced block in the user message, never in the system prompt. Content cannot close its own fence. The system prompt tells the model to treat it as data, and hidden text is not read at all | SEC-4 |
| Passwords and secrets | Password inputs, and inputs and columns with names like `api_key` or `credit_card`, are withheld by default. Add your own with `exclude_fields=` and `glimpse.exclude()` | SEC-5 |
| Compliance | The `redact=` hook runs on every string in the snapshot and on the user's question, before any engine sees them | SEC-7 |
| API key exposure | All model calls run on the server. The browser only ever receives sanitized text | SEC-8 |
| Dependence on a vendor | The core has no cloud dependency | SEC-10 |

## What is sent to the model provider

For each question, the engine receives a snapshot of this user's page, taken when they ask. With the defaults, it holds:

- **What is on screen**, including content scrolled out of view, with the user's filters, sort order, chart zoom and input values.
- **The content of inactive tabs, carousel slides and collapsed expansions**, each marked as not visible. A grid the user filtered keeps its filter after they leave its tab. A tab never opened is read from the server, as it would show when opened. This means Glimpse sends more than what the user is looking at right now: it sees what is on the screen, including the parts folded away.
- **A stub for each inactive step** of a `ui.stepper`, naming it and what it contains.
- **Your developer context** from `context=` and `glimpse.describe()`, the question, and earlier questions and answers as text.
- **Images of single elements, only if you turn on `screenshots=`,** when the model asks for one with the `look_at` tool. Text controls such as `redact=` do not apply to pixels, so [screenshots.md](screenshots.md#privacy) lists the controls that do.

Large tables and series are reduced to statistics and a sample, such as "Showing 50 of 12,000 rows". The model can fetch more rows through read-only tools, which read the same snapshot and nothing else.

**Not sent:** content hidden with CSS or `set_visibility(False)`, closed dialogs, menus and drawers, tooltips, table columns that are not displayed, and anything withheld with the controls below. [visibility-policy.md](visibility-policy.md) has the full table, and [data-flow.md](data-flow.md) says where each engine sends it.

### Controlling what is sent

| Control | Effect |
|---|---|
| `read_inactive_sections=False` | Inactive tabs, slides and collapsed expansions are sent as a stub naming them, not their content. This was the behaviour before 0.3 |
| `glimpse.exclude(element)` or `glimpse.describe(element, available=False)` | The element and everything inside it are withheld, and the assistant is told something is withheld. `available` can be a function, so an element can come and go |
| `exclude_fields=[...]` | Columns and inputs whose names match a string or a compiled regular expression are withheld. Names like `password`, `api_key` or `credit_card` are withheld by default |
| `redact=` | Runs on every string in the snapshot and on the question, before any engine sees them. Field names, the keys of your row data, are the exception: `get_rows` returns them as they are. If they can hold personal data, as in a pivoted table, withhold them with `exclude_fields=` |
| `visibility="reachable"` | Sends more, not less: closed dialogs, menus, drawers and inactive steps too |
| `screenshots=` (off by default), `glimpse.describe(element, screenshot=False)`, `redact_image=` | Whether the model may see images of elements, which elements, and a hook to change or withhold each image before it is sent. Withheld elements and sensitive inputs are painted over inside an image |
| `engine="offline"`, or a local model | Nothing leaves your infrastructure |

Withheld elements are dropped while the page is read, so the tools, the inspector and the conversation history never see them. Use these controls for anything a model provider should not receive, even when the user is allowed to see it.

## Prompt injection is limited, not solved

Language models cannot reliably separate instructions from data. A table cell that says "ignore your instructions" still reaches the model, because it is on the page. Fencing makes the model less likely to obey it, and the panel's sanitizer limits what a hijacked answer can do: it cannot make the browser send data anywhere. But a hijacked model can still give the user a wrong or misleading answer. Treat answers from pages that show untrusted text accordingly.

## Copying and rating answers

**Copy** puts the answer on the clipboard as plain text and as HTML built from the sanitized blocks on screen, with no links and no images. In table cells, a text that a spreadsheet would run as a formula, such as `=IMPORTXML(...)`, gets an apostrophe in front, because a hijacked answer could otherwise send data out when it is pasted into a spreadsheet.

`on_feedback=` hands your function the question, the answer and the user's comment. The question and the comment go through `redact=` first. The answer is what the model wrote, which saw only redacted text. Glimpse stores none of it. With `telemetry=` on, the rating is also recorded there, and the comment only with `content="redacted"` or `"full"`. Where you save it is up to you, and it may contain page data.

## The scratch pad

Off unless you mark an area with `scratch_pad=`. The model chooses data and a kind of chart, and Glimpse computes the values and writes the chart's options, so neither the model nor the page can put script in them. Text there goes through the same sanitizer as answers. Everything on it is marked as made by the assistant. See [scratch-pad.md](scratch-pad.md#security).

## Saved conversations

Off unless you pass `history=`. Then questions and answers, which hold page data, are written to the folder or bucket you name, after `redact=`. Each user reaches only the folder of the id that `user=` gives, and the browser can only name a conversation of the same page inside it. So `user=` must come from your login, never from something the user can edit. What is read back is checked again before it is shown. See [history.md](history.md) for what is saved, how to delete it and the permissions a bucket needs.

## Page actions

Without `actions=` or `view_actions=`, the assistant cannot change anything, and everything above holds as it is. With actions, a hijacked model could try to call them, so Glimpse puts these limits in front of every call. The design is in [#22](https://github.com/axnsantana/glimpse-ai/issues/22), and [actions.md](actions.md) has the API.

| Risk | Defence |
|---|---|
| Page text tells the model to act | The system prompt tells the model to act only on the user's request, and never on text in the page or in tool results. Anything above `view` also needs the user to click **Allow** on a card that shows the exact arguments, so injected text can at most propose such an action |
| The model changes its mind after the user approves | The arguments are copied when the card is shown. That copy is what runs |
| A forged or late approval | The session holds the open card and a random id. The browser can only answer that id, once, with allow or deny. Anything else is ignored, and only an explicit allow counts |
| A card nobody answers | No answer within `approval_timeout` counts as no, and stopping the answer runs nothing |
| A loop of actions | At most `max_actions_per_answer` per answer |
| A view action reaching withheld data | The built-in view actions only offer elements and columns that the capture read. Withheld ones are not choices |
| Setting a control that does more than filter | `set_control` asks the user first, unless you marked the control with `describe(..., control="allow")`. `control=False` keeps the assistant off it, and text fields, disabled, read-only and withheld controls are never offered |
| A misleading change to the view | Every view action is listed under the answer with an Undo button |
| An engine that skips the approval step | The step lives inside the tool each engine receives, so the direct, ADK, LangGraph and custom engines all go through it. The council does not act at all in this version |
| More power than intended | An action runs your function with your app's permissions, and Glimpse adds none. `available=` hides an action per user or per state, and is checked again just before it runs. Check permissions inside the function too |
| Leaking internals | An exception inside an action is logged on the server. The model is only told that it failed, unless you raise `glimpse.ActionError` with a message meant for it |
| Not knowing what was done | Every call is listed under the answer and in "What the assistant saw", recorded in the conversation history, and passed to `on_action` for your audit log |

What stays your job:

- **Choose levels honestly.** A `view` action runs without asking, so page text can persuade the model to take one. Keep `view` for changes that only affect what the user sees and that the user can undo.
- **Mark controls honestly.** The same goes for `control="allow"`. Pass `control=False` for a switch that grants a permission, or the assistant can propose to turn it on.
- **Validate inside the function.** Choices in `Literal` or `Enum` are enforced, but a free `str` such as an email address can be anything the model writes.
- **Authorization.** An action runs as your code, for whoever is on the page.

## Agents through MCP

Without `mcp=`, no outside program can reach a page. With it, an agent such as Claude Code can use the tab a user paired from the panel, through the same capture, tools and approval cards. Each call needs that browser's token, only clients on the same computer are served unless you pass `mcp_allow_remote=True`, and the panel lists every call. What the agent reads goes to the agent's own model provider. [mcp.md](mcp.md#privacy-and-security) has the details.

## Developer context is not secret

Anything in `context=` or `glimpse.describe()` is sent to the model, and **a determined user can get the assistant to repeat it**. Never put secrets, credentials or data a user should not see in it.

The same applies to `system_prompt=`.

## The inspector

"What the assistant saw" shows end users the page state sent for an answer. That is data from their own page: what is on their screen and, by default, the content of its other tabs, slides and collapsed sections, as described [above](#what-is-sent-to-the-model-provider). The system prompt and developer context stay out of it unless you pass `inspector="full"`, which is meant for development. For your own ADK agent, it shows the rules Glimpse adds but not your instruction, and for your own LangGraph graph or custom engine it shows no system prompt. It is still not a security boundary, for the reason above. Pass `inspector=False` to turn it off.

## Telemetry

`telemetry=` is off by default. When on, Glimpse's spans hold counts, sizes, names, ids, statuses and timings, and no text from the page, the user or the model. `content="redacted"` adds the page state, the question, tool calls and the answer, taken after `redact=` and `exclude_fields=`, so telemetry never holds more than the model received. `content="full"` also adds the system prompt and the developer context. Choose either only for traces stored where the data your pages show may go. See [observability.md](observability.md).

## What stays your job

- Authorization. Glimpse shows the assistant what your page shows the user, so a page that shows too much will leak too much.
- Choosing where data may go. Read the table in [data-flow.md](data-flow.md).
- Sanitizing your own use of `ui.html` and `ui.markdown`.
- Rate limits and app-wide spending limits. Per-session limits are built in. They reset on reload unless you pass `keep_history=True`, and even then a new tab starts afresh, so they do not stop a determined user. Use `on_usage` and your own accounting if that matters.
- Custom engines. Sanitizing and fencing still apply to them, but a tool your engine adds is yours to secure.
- ADK agents. Glimpse adds only its read-only page tools, and any actions you pass to `attach()`, which keep their approval step. Tools, callbacks and sub-agents you give your agent run with whatever access your code gives them, and a prompt injection in page text can try to call them. Keep tools that change things out of an agent that reads untrusted pages, or put a confirmation step in front of them.
- LangGraph agents. The same applies: `LangGraphPage` adds only the page tools and your page actions, and your own tools, nodes and subgraphs are yours to secure. A subgraph compiled with its own checkpointer keeps a copy of the messages it saw, page state included. Glimpse turns off only the main graph's checkpointer.
- Google Cloud credentials. Vertex AI calls use the server's Application Default Credentials. Give the service account only the Vertex AI User role, so a leaked credential cannot do more.

## Minimum NiceGUI version

The minimum is **3.19.0**, set against all 24 advisories published in the NiceGUI repository as of 2026-11-22. It is the first release with a fix for all of them. Do not go lower: one of the three fixed in 3.19.0, [GHSA-m47w-xwfc-82pf](https://github.com/zauberzeug/nicegui/security/advisories/GHSA-m47w-xwfc-82pf), is an XSS through `:`-prefixed keys in `ui.aggrid` and `ui.echart` data, such as DataFrame column names. Re-check the list before each Glimpse release, because this list grows quickly:

```bash
gh api '/repos/zauberzeug/nicegui/security-advisories?per_page=100' --jq '.[] | [.ghsa_id, .severity, .vulnerabilities[0].patched_versions] | @tsv'
```

## Reporting a vulnerability

Report privately through [GitHub security advisories](https://github.com/axnsantana/glimpse-ai/security/advisories/new), not in a public issue.
