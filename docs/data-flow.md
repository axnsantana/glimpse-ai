# Data flow

```text
User asks a question
   |
   v
Framework adapter (NiceGUI)    walks this client's element tree, and probes the browser
   |                           for grid filters, chart zoom and hidden series
   v
PageContext                    a framework-neutral snapshot, built at the moment of asking
   |
   v
Context builder                drops fields not on screen, runs your redact hook, computes
   |                           statistics, and fits everything into the token budget
   v
Engine                         direct, council, ADK, LangGraph, offline or your own, given messages and the snapshot
   |
   v
Model provider                 only if the engine calls one
   |
   v
Sanitizer                      on the server, for every chunk: no HTML, images or unsafe links
   |
   v
Panel                          in a Shadow DOM, building DOM nodes with textContent only
```

## Where page data goes

| Engine | Where page data goes |
|---|---|
| `offline` | Nowhere. It stays in your process |
| `direct` with `anthropic:` | Anthropic's API |
| `direct` with `vertex:` | Google Cloud Vertex AI, in the project and location you set |
| `direct` with `gemini:` | Google's Gemini API |
| `direct` with `openai:` | OpenAI's API |
| `direct` with `ollama:` or a `base_url` | That server |
| `council` | The same place as `direct` with its model strings. Each role may use a different model |
| `adk` or your ADK agent | Wherever the agent's models and tools send it. Your own tools receive the arguments the model gives them |
| `langgraph` or your LangGraph agent | Wherever the graph's models and tools send it. LangSmith gets nothing unless you pass `langsmith=True` |
| Your own engine | Wherever your code sends it |
| An agent through [MCP](mcp.md) | The agent's own model provider, whatever `engine=` says. Only with `mcp=` on and a browser the user paired |

Glimpse has no hosted service, and sends nothing to telemetry unless you pass `telemetry=`. Then it emits OpenTelemetry spans to the provider your app configures. By default they hold no page text, questions, prompts or answers. See [observability.md](observability.md).

**Other tracing libraries can copy page data.** Glimpse controls only its own spans, but other libraries in your app may record model requests, and the page state is part of each request. Google ADK traces every run whenever your app sets up OpenTelemetry, for example Cloud Trace on Cloud Run. By default its spans hold only names, ids and token counts, and a test checks that no page text reaches them. With `telemetry=` on, Glimpse sets ADK's content capture for each question to match its own `content=`. Setting `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT` changes that, for ADK and for the official OpenAI and Google GenAI instrumentations: they then record the page state, the question and the answer. LangSmith records whole model requests when an app turns it on, for example with `LANGSMITH_TRACING=true`, so Glimpse turns it off for the questions it runs through a LangGraph graph, and a test checks that. `LangGraphEngine(graph, langsmith=True)` turns it back on. A tracer you attach to the graph yourself, as a callback, still runs. OpenLLMetry's provider instrumentations record content unless `TRACELOOP_TRACE_CONTENT=false`. Turn content capture on only where your traces may hold the data your pages show.

With [`history=`](history.md), the questions and answers are also written to the folder, bucket or store you name, after each answer. Nothing is written without it.

## What is sent for each question

- **System prompt:** static instructions, with no page data in it
- **Tool definitions:** four read-only tools, a fifth, `look_at`, when [screenshots](screenshots.md) are on and the model takes images, and any actions you declared
- **Images,** only when the model calls `look_at`: one element, captured in the user's browser or rendered on the server, inside that answer's tool results and never in the history
- **History:** earlier questions and answers as text, newest first until the budget runs out
- **The latest user message:** the developer context and page state, fenced as data, then the question. By default, the page state holds what is on screen and the content of inactive tabs, slides and collapsed expansions, marked as not visible. [security.md](security.md#what-is-sent-to-the-model-provider) lists what is and is not sent, and how to control it

The page state goes only in the latest message. Earlier messages keep only the question, so history stays small and the model always answers from the page as it is now, not as it was at an earlier question.

## What runs where

| Step | Where |
|---|---|
| Tree walk | The event loop. It is quick, because it only references the data |
| Browser probe | The browser. It returns row indices and state rather than row data, with a 1 second timeout |
| Projection, filtering, sorting, statistics, redaction | A worker thread, so one large table cannot freeze other users |
| Tools | A worker thread |
| Plain sync engines | A worker thread |

## Conversation lifetime

A conversation lives on the NiceGUI client, which means one page load in one tab. A reload or a navigation to another page starts a new conversation. Nothing is written to disk on the server. Closing the tab cancels any answer in progress.

The browser keeps a question in the tab's `sessionStorage` from the moment it is sent until the server confirms it, usually a few milliseconds. If the connection is lost and the page reloads in between, the question is back in the text box, and the user decides whether to send it.

## Swapping the serializer

`serializer=` takes a function `(page, detail) -> str`, and `glimpse.json_serializer` is included as an alternative to the default plain text. The builder calls it with less and less detail until the result fits the budget.
