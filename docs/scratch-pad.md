# The scratch pad

The chat panel is too narrow for a chart or a long table. With a scratch pad, the assistant puts them in an area of your page:

```python
with ui.card().classes('w-full') as area:
    pass
glimpse.attach(scratch_pad=area)
```

![A page with an orders table and an empty Analysis tab. The user asks to plot sales by month, and the Analysis tab opens with a bar chart. The user asks for a line chart with one line per region, and the same chart changes](images/scratch-pad-demo.gif)

The area starts empty, with a line that says what it is for. When a user asks "Plot sales by month" or "Write a short summary of this page", the assistant fills it, and the answer in the chat stays short and links to it. [Example 20](../examples/20_scratch_pad.py) runs without an API key.

![A chart and a table on the scratch pad](images/scratch-pad.png)

If you call `attach()` once for the whole app, mark the area on each page that should have one:

```python
glimpse.scratch_pad(ui.card().classes('w-full'))
```

Without a marked area, nothing changes and the assistant gets no new tools. A page has one pad.

## What it can make

- **Charts:** bar, line, area, pie and scatter, with one or more series.
- **Tables:** rows of a table or chart on the page, or totals by group.
- **Text:** headings, lists, small tables and paragraphs.

From a table or chart on the page, it can filter, group by one or more columns, group dates by day, month, quarter or year, split into one series per value, sort, and keep the first few. The calculations are sum, average, median, lowest, highest, count and count of different values.

"Make it a line chart" or "Only the top 5" changes the item in its place, because the assistant reads the pad like the rest of the page.

## Where the numbers come from

The model chooses the source, the columns, the calculation and the kind of chart. **Glimpse computes the values from the page**, so a number in a chart or table is never the model's own. It can still choose the wrong column or calculation, so the title of a calculated column says what it is, such as "Amount (sum)", and the caption names the source, its grid filters, the item's own filters and the time.

Text is different: the model writes it, with its numbers, as it does in the chat. The caption then says "Written by the assistant".

The source is what the assistant can read, so filters and zoom apply, and withheld elements and columns cannot be used. With `redact=`, the pad shows the redacted values.

**An item is a snapshot.** When the page's filters change, it stays as it was, and its caption says when it was made. Values from dropdowns and other controls of your app are not in the caption, because Glimpse does not know which controls a table depends on.

## What the user can do

Each item has a remove button, and the pad has Clear. Each change by the assistant has Undo in the chat. If the pad is on another tab, the tab opens when the item is ready.

The pad belongs to the open page. A reload empties it, and [saved conversations](history.md) do not bring it back.

## Limits

12 items, 12 slices in a pie, 200 bars, 2,000 points in other charts and 1,000 rows in a table. A chart over the limit is not drawn with part of the data: the assistant is told to group or filter instead. A table shows the first 1,000 rows and says so.

Each item counts towards `max_actions_per_answer`. The council engine only reads, so it cannot use the pad.

## Security

Text on the page can try to talk the model into writing something on the pad. So everything there sits under the heading "Made by the assistant", with a caption on each item, and:

- The model never writes chart options. NiceGUI runs an option whose name starts with `:` as JavaScript, so Glimpse writes every option name itself.
- Text goes through the same sanitizer as answers, and becomes plain elements. There is no HTML, script or image, and only links to your own site or `allowed_link_hosts=` work.
- Chart tooltips are drawn on the canvas, not as HTML.

Adding to the pad changes only what this user sees, so it does not ask first.
