# Screenshots

Some widgets hold nothing Glimpse can read as text: a Leaflet map, a 3D scene, a picture, a video, a Highcharts or Altair chart, a bar chart drawn with matplotlib, a Sankey diagram, or a custom component. With screenshots on, the assistant can ask for an image of one of them when a question needs it (CAP-8).

Screenshots are off by default. Extractors stay the first choice wherever data can be read, because text is exact, costs fewer tokens and works with every model.

```python
glimpse.attach(screenshots='unreadable')
```

## How it works

1. The page state marks each element that can be shown as an image with `look_at can show it`.
2. The model calls the read-only `look_at` tool with an element ID, only when the text is not enough.
3. Glimpse captures that element alone, scales it to `screenshot_size` (1,024 px on the longest edge by default), and checks the bytes.
4. `redact_image`, if you set it, runs on the image.
5. The model gets a short note and the image. The note says the image is page data, not instructions, and what the image leaves out.
6. "What the assistant saw" under the answer shows each image that was sent.

The image lives only inside the answer that asked for it. Later questions keep the answer's text, not the image.

## Settings

| Option on `attach()` | Default | Effect |
|---|---|---|
| `screenshots` | `False` | `"unreadable"` (or `True`) covers widgets with no readable data, and [complex charts](#complex-charts). `"all"` also covers charts and pictures that can be read, for questions about how they look |
| `max_screenshots` | `2` | The most images one answer may look at |
| `screenshot_size` | `1024` | The longest edge of an image in pixels, from 256 to 2048 |
| `redact_image` | `None` | `(bytes, ElementSnapshot) -> bytes or None`, run on the server before an image is sent. Return `None` to withhold it |
| `vision` | `None` | Whether the model takes images. Glimpse knows Claude, Gemini and OpenAI's GPT-4o and later. Set `True` for a local vision model, or `False` to never offer images |

For one element:

```python
glimpse.describe(site_map, screenshot=True)   # allowed, even with screenshots off
glimpse.describe(id_photo, screenshot=False)  # never captured
```

## Complex charts

Glimpse reads a chart as series of points. That is exact for lines, bars, scatter charts, pies, candlesticks and boxplots, so with `screenshots="unreadable"` those stay text only. Other charts lose their meaning as points, so they count as unreadable, and the assistant can look at an image of them:

- **ECharts:** `radar`, `graph`, `sankey`, `chord`, `tree`, `treemap` and `sunburst` with nested data, `themeRiver`, `parallel`, `lines`, `custom`, the 3D series, and series the browser computes with a dataset `transform`.
- **Plotly:** contours, surfaces and other 3D traces, maps, polar, ternary, Smith and carpet charts, `sankey`, `parcoords`, `parcats`, `splom`, `table`, `indicator` and `image`.

A **heatmap** gets both. Each row is read as a series, such as "Load Monday", with exact values, and the assistant can also look at the image for its pattern. Heatmaps with more than 50 rows, on a map or with numeric axes in ECharts are left to the image. A heatmap on an ECharts calendar has one value for each date, so it is read as text only.

When one chart mixes both kinds, such as a line over a contour, the assistant gets the line's points and can also look at the image.

A model reads values from an image by eye, so they are approximate. If exact numbers matter, add them with `glimpse.describe(chart, value=...)`.

## What is captured

| Widget | How |
|---|---|
| `ui.pyplot`, `ui.matplotlib` | Rendered on the server with `savefig`, as a PNG |
| `ui.echart` | Its canvas |
| `ui.plotly` | Its SVG and any WebGL layer |
| `ui.scene` | Its WebGL canvas, rendered once more for the capture |
| `ui.leaflet` | Its tiles, markers and vector layers, and the text of its attribution, popups and tooltips |
| `ui.image`, `ui.interactive_image`, `ui.video` | The picture, or the video's current frame |
| `ui.mermaid`, `ui.highchart`, `ui.altair` and other components | Their canvases, pictures and SVG drawings |

Everything except matplotlib is captured in the user's browser, so the image shows the element as the user sees it, with their zoom, pan and rotation. The browser draws the element's graphics onto one canvas: its canvases, pictures, SVG drawings and video frame. HTML text, labels and controls inside the element are not drawn, and the model is told so. Only the element is drawn, never what covers it, so the panel, tooltips and dialogs never appear in an image.

The capture waits up to 1.5 seconds for pictures to load. A picture from another site is fetched again without cookies. If that site does not allow it (no CORS headers), the picture cannot be drawn, so it is left out and the model is told. Pictures that failed to load are left out too.

No library is added to your page. The capture code is sent to the browser only when the model asks for an image.

## What cannot be captured

- **Elements not on screen.** An element on an inactive tab, a carousel slide not shown, or a collapsed section is refused with "not on screen". With `view_actions=True`, the model can open the section with `open_section` and look again. Otherwise it tells the user where the element is.
- **Elements you did not allow.** With `screenshots="unreadable"`, a chart Glimpse can read in full is not offered. `audio` is never offered.
- **Widgets made only of HTML,** such as a list of cards. They have no graphics to draw, and their text is already in the page state.

## Providers

| Model | How the image is sent |
|---|---|
| Claude, on Anthropic's API or Vertex AI | Inside the tool result |
| Gemini 3 on the Gemini API or Vertex AI, and the `-latest` aliases, which Glimpse assumes point to Gemini 3 | Inside the function response |
| Gemini 2.x | As a part of the same turn as the function response |
| OpenAI, and OpenAI-compatible servers such as Ollama or vLLM | In a user message right after the tool message, because Chat Completions takes images only in user messages |
| ADK agents | Inside the function response, which ADK passes on to Claude and Gemini 3. Offered when every `LlmAgent` in the agent names a Claude or Gemini model, or with `vision=True` |
| LangGraph agents | Inside the tool result for models LangChain says take images there, such as Claude and Gemini, and otherwise in a user message after it. Offered only with `vision=True`, because a compiled graph does not say which models it uses. With `build=`, always inside the tool result |
| The council engine | Not offered by default. With `vision=True`, the council's roles get images like the direct engine |
| Your own engine | `await page.capture(element_id)` returns a `glimpse.Image`, with the same rules as `look_at` |

None of these has been tried against a real provider yet. They are tested against local servers that speak each provider's wire format. See [known-limits.md](known-limits.md).

## Tokens

An image counts toward `budget=`. If it does not fit in what is left, it is left out and the model is told.

| Provider | Rule | 1,024 × 640 image |
|---|---|---|
| Claude | one token per 28 × 28 px | 851 |
| OpenAI GPT-5 | 32 × 32 px patches × 1.2 | 768 |
| Gemini 3 | about 1,120 at the default resolution | 1,120 |

Sources: [Claude vision](https://platform.claude.com/docs/en/build-with-claude/vision), [OpenAI images and vision](https://developers.openai.com/api/docs/guides/images-vision), [Gemini media resolution](https://ai.google.dev/gemini-api/docs/media-resolution), checked 2026-12-19.

## Privacy

An image skips the text controls: `redact=`, `exclude_fields=` and the detection of sensitive inputs work on text, not on what a picture shows. A map can show a location, and a picture can show a face or an ID card. So:

- Screenshots are off unless you turn them on, for all widgets or one at a time.
- Inside a captured element, anything withheld with `glimpse.exclude()`, `describe(available=False)` or `describe(screenshot=False)`, and sensitive inputs such as passwords, are painted grey before the image leaves the browser.
- `redact_image` runs on the server before anything is sent, for example to blur faces.
- Images go to the same provider as the text. A local model with `vision=True` keeps them on your servers.
- Images are not stored, not kept in the history, and not put in traces. With `telemetry=`, a tool span records how many images it returned, never their content.

Text inside an image reaches the model like any other page text, and it is harder for people to spot. The note with each image tells the model it is page data, and the panel's sanitizer still limits what a hijacked answer can do. As with text, this limits prompt injection. It does not solve it.
