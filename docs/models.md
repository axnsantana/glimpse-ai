# Choosing a model

You choose the model, and Glimpse does not depend on any cloud service of its own. Model calls always run on your server, so API keys never reach the browser.

## Model strings

| `model=` | Provider | Needs | Credentials |
|---|---|---|---|
| `anthropic:claude-opus-5-5` | Anthropic | The `anthropic` package | `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` or an `ant auth login` profile |
| `vertex:claude-opus-5-5` | Claude on Google Cloud Vertex AI | `anthropic[vertex]` | A Google Cloud project and Application Default Credentials |
| `vertex:gemini-flash-latest` | Gemini on Google Cloud Vertex AI | `google-genai` | A Google Cloud project and Application Default Credentials |
| `gemini:gemini-flash-latest` | Gemini API | `google-genai` | `GEMINI_API_KEY` or `GOOGLE_API_KEY` |
| `openai:gpt-5` | OpenAI | The `openai` package | `OPENAI_API_KEY` |
| `ollama:llama3.2` | A local Ollama server | The `openai` package | None |

The extras install the right packages: `.[anthropic]`, `.[vertex]`, `.[gemini]`, `.[openai]`, `.[adk]` for the [ADK engine](engines.md#adk), `.[litellm]` for ADK agents that use ADK's `LiteLlm`, and `.[langgraph]` for the [LangGraph engine](engines.md#langgraph), next to the LangChain package for your model, such as `langchain-anthropic`.

Any other OpenAI-compatible server (vLLM, LM Studio, a gateway) works with no special handling:

```python
glimpse.attach(engine=glimpse.DirectEngine('openai:my-model', base_url='http://localhost:8000/v1'))
```

## Google Cloud Vertex AI

Vertex AI calls use a Google Cloud project and a location, and your Google credentials instead of an API key. Set them up once:

```bash
pip install "glimpse-ai[vertex]"
gcloud auth application-default login       # or set GOOGLE_APPLICATION_CREDENTIALS to a service account key
```

Then pass the project and location to `attach()`:

```python
glimpse.attach(model='vertex:claude-opus-5-5', project='my-project', location='global')
glimpse.attach(model='vertex:gemini-flash-latest', project='my-project', location='europe-west4')
```

Or leave them out and set them in the environment:

| Setting | Argument | Environment, first match wins | Default |
|---|---|---|---|
| Project | `project=` | `GOOGLE_CLOUD_PROJECT`, `ANTHROPIC_VERTEX_PROJECT_ID`, `GCLOUD_PROJECT` | None, and the panel says it is missing |
| Location | `location=` | `GOOGLE_CLOUD_LOCATION`, `CLOUD_ML_REGION` | `global` |

The same arguments work for `DirectEngine`, `CouncilEngine` and `AdkEngine`. `global` routes each request to a region with capacity. Pick a specific region such as `europe-west4` if your data must stay in one place. Not every model is served in every region.

Claude on Vertex AI uses the same model names as Anthropic's API. Gemini names come from Google, and `gemini-flash-latest` is an alias for the newest Flash model. Pin a specific version if answers must not change under you.

Keys and credentials still work for the other providers, so one app can use an API key on one page and Vertex AI on another.

## How the model is picked

With the default `engine="auto"`, Glimpse uses the first of these that applies:

1. The `model=` argument
2. The `GLIMPSE_MODEL` environment variable
3. `anthropic:claude-opus-5-5`, if Anthropic credentials are found
4. `openai:gpt-5`, if `OPENAI_API_KEY` is set
5. `gemini:gemini-flash-latest`, if `GEMINI_API_KEY` is set
6. `vertex:gemini-flash-latest`, if `GOOGLE_GENAI_USE_VERTEXAI=true` and `GOOGLE_CLOUD_PROJECT` are both set
7. The offline demo engine, with a banner in the panel and a warning in the server log

`GOOGLE_API_KEY` and `GOOGLE_CLOUD_PROJECT` alone are not enough. They are often set for other Google services, and page data should not start going to Gemini because of that. For Claude on Vertex AI, set `GLIMPSE_MODEL=vertex:claude-opus-5-5` or pass `model=`.

Pass `engine="direct"` if you would rather see an error than fall back to the demo.

## What Glimpse sends to Claude

For current Claude models the direct engine turns on adaptive thinking and sets `effort` (default `medium`, which you can change with `DirectEngine(effort=...)`). For Fable 5.1, Opus 5.5, Opus 5 and Sonnet 5.5 on the first-party API, it also enables server-side refusal fallback, so a declined request can retry on another model. It handles refusals and cut-off answers by telling the user, and it never runs a tool call from a cut-off response.

A custom `base_url` is treated as a proxy, so first-party-only fields are left out.

On Vertex AI, Claude gets the same adaptive thinking, effort and eager tool streaming. Server-side refusal fallback is an Anthropic API feature only, so on Vertex AI a declined request tells the user it was declined.

### Prompt caching

Every question, and every tool round within one, sends the instructions and the tools again. Claude can keep them for 5 minutes and read them back at a lower price, so the direct and council engines ask it to. `DirectEngine(prompt_cache=...)` chooses how much:

| `prompt_cache=` | Claude keeps | Costs less when |
|---|---|---|
| `"instructions"` (default) | The system prompt and the tools | Any question or tool round follows within 5 minutes |
| `"conversation"` | Also the page and the conversation | Questions usually need tools. One answered in a single round costs more |
| `None` | Nothing | Questions are rare |

On Opus 5.5, storing costs 1.25 times the input price and reading costs 0.05 times ([Claude's prices](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)). So for the part it covers, one round costs 25% more than no caching, two rounds cost 35% less and three cost 55% less.

We measured it on 2026-12-27 with Opus 5.5: the same conversation of four questions on example 02, six rounds in all, twice with each setting. Costs include the output.

| `prompt_cache=` | Stored tokens | Read tokens | Cost | Saving |
|---|---|---|---|---|
| `None` | 0 | 0 | $0.170 | |
| `"instructions"` | 1,867 | 9,335 | $0.139 | 19% |
| `"conversation"` | 16,549 | 16,662 | $0.123 | 28% |

The first question alone cost about 5% more with `"instructions"`. Treat this as an early sign: it is one page and few runs. Run `GLIMPSE_EVAL_CACHE=conversation pytest -m live -s` to measure it with your model.

Only text that has not changed can be read back. The tools list the elements of the page, so a page that gains or loses an element stores them again. Instructions shorter than the model's minimum are not kept, and cost nothing extra. Your own agents, and Gemini and OpenAI models, are not affected by this setting.

### Gemini's own caching

Gemini 2.5 and later [cache by themselves](https://ai.google.dev/gemini-api/docs/caching), with nothing to turn on, when requests start with the same text and are long enough: 2,048 tokens on Gemini 2.5, and 4,096 on the Gemini 3 and 4 models Google lists. The rounds of one question profit most, because each repeats the page and the question. `usage.cache_read_tokens` says how much was read from the cache, with the direct engine and with ADK. It is 0 when Google cached nothing.

## What Glimpse sends to Gemini

The same system prompt, tools and fenced page state as for Claude. `effort=` does not apply to Gemini, which uses its own default thinking. Gemini's thought signatures go back unchanged within a question's tool rounds, as the API requires.

## Cost

Prices change, so Glimpse has no price table. Supply your own:

```python
glimpse.attach(
    pricing={'input': 4.00, 'output': 20.00},   # USD per million tokens
    on_usage=lambda usage: log(usage.total_tokens, usage.cost),
    max_session_cost=0.50,
)
```

With [prompt caching](#prompt-caching), `usage.cache_read_tokens` and `usage.cache_write_tokens` say how much of `usage.input_tokens` was read from the cache or stored in it. `pricing=` counts reading as 0.1 times your input price and storing as 1.25 times. Models differ, so for exact costs add your model's own prices, such as `'cache_read': 0.20, 'cache_write': 5.00` for Opus 5.5.

`max_session_tokens` and `max_session_cost` apply per session, and a session is one page load. Use `on_usage` to build an app-wide budget.

`budget=` limits **input** per request. Glimpse has no tokenizer dependency, so it estimates tokens from words, digits and symbols, and plans to use 75% of the budget to allow for error. On the real requests we measured, the estimate was 0.97 to 1.12 times Claude's count, and on deliberately awkward text it ranged from about 0.75 to 1.4. Pass `count_tokens=` for your own counts, which also turns off the margin.

Two values lift the limit:

- `budget="model"` uses the model's whole context window, less the room kept for its answer (`max_output_tokens`, 16,000 by default). Glimpse knows the windows of Claude, Gemini and OpenAI's GPT-4o and later (checked 2026-12-19). For any other model, pass `DirectEngine(context_window=...)`, or `attach()` refuses it.
- `budget=None` sends the whole page at full detail and the whole conversation, with no trimming. Only the model's own limit applies, so a page or conversation larger than the window fails with a provider error, and every question pays for everything on the page. Pair it with `max_session_tokens=` or `max_session_cost=`.

The inspector shows the tokens used, and with `budget=None` it says there was no limit.

The default prompt and tools take about 2,100 estimated tokens, so the direct engine needs a budget of at least about 5,600. `attach()` tells you if yours is too small. Each tool round is a separate request and is billed separately, so a two-round answer costs more than the budget of one request suggests.

## Using your own agent

See [example 06](../examples/06_custom_engine.py). An engine can be an async generator of strings:

```python
async def my_engine(messages, page):
    yield await my_agent.run(page.to_prompt() + '\n\n' + messages[-1].content)

glimpse.attach(engine=my_engine)
```

`page.to_prompt()` gives you the fenced, budgeted page state, and `page.tools` gives you the read-only tools as plain Python callables with JSON schemas. One engine object serves every session, so keep no conversation state on it.
