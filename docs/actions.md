# Page actions

By default the assistant only reads the page. Page actions let it also change the page when the user asks: filter a grid, zoom a chart, show a region, flag an order, send a report. Turn on the built-in view actions with one argument, add your own functions, or both. The user approves anything beyond a change to the view. The design is discussed in [#22](https://github.com/axnsantana/glimpse-ai/issues/22).

![The user asks to see only the delayed orders, and the assistant filters the table to 4. The user asks to ship SO-1003 by express, and a card asks for approval first. After Allow, the order turns to Express, and Undo then removes the filter](images/approval-demo.gif)

```python
from typing import Literal
import glimpse

@ui.page('/')
def orders_page():
    ...

    @glimpse.action(level='change', label='Flag an order')
    def flag_order(order_id: str, reason: Literal['late', 'damaged', 'other']) -> str:
        """Flag one order for review."""
        flags[order_id] = reason
        return f'{order_id} is flagged.'

    @glimpse.action(level='consequential', label='Email the report')
    async def email_report(to: str) -> str:
        """Email the current orders report to one address. This sends an email outside the app."""
        await send_report(to)
        return f'Sent to {to}.'

    glimpse.attach(actions=[flag_order, email_report], view_actions=True)
```

[Example 12](../examples/12_actions.py) runs with no API key, and uses both.

## Built-in view actions

```python
glimpse.attach(view_actions=True)
```

With `view_actions=True`, the assistant can change what the user sees on the widgets Glimpse already reads, with no code of yours:

| Action | Works on | Does |
|---|---|---|
| `filter_table` | `ui.aggrid` columns with a filter | Adds a filter: `equals`, `not_equals` and `contains` on text filters, and `equals`, `not_equals`, `gt`, `gte`, `lt` and `lte` on `agNumberColumnFilter` columns. Filters already on the grid stay |
| `search_table` | `ui.table` | Shows only the rows that contain a text in any column. `ui.table` has no filter per column |
| `sort_table` | `ui.aggrid` and `ui.table` | Sorts by one column |
| `clear_table_filters` | `ui.aggrid` and `ui.table` | Removes every filter, or the search text |
| `zoom_chart` | `ui.echart` with a horizontal axis, and `ui.plotly` | Zooms the horizontal axis to a range of labels, dates or numbers, such as `"Mon 21 Dec"` to `"Wed 23 Dec"`, or to percentages of it. A chart without a `dataZoom` gets a hidden one for this, which the mouse wheel and dragging do not move, and Undo removes it |
| `set_series_visible` | `ui.echart` and `ui.plotly` | Shows or hides one series. A candlestick or a boxplot is shown or hidden whole |
| `zoom_map` | `ui.leaflet` | Centres the map on a latitude and longitude, such as a city's, at a zoom level. The page state tells the model where each map is centred and how far it is zoomed |
| `set_control` | Dropdowns, radio buttons, toggles, switches, checkboxes, sliders, ranges, number and date fields | Sets the control's value. It asks the user first, unless you mark the control ([below](#page-controls)) |
| `open_section` | Anything on an inactive tab, slide or collapsed section | Opens it, as clicking its source does |

Pass a list, such as `view_actions=['filter_table', 'zoom_chart']`, to offer only some. They run at once, because they only change the view, except `set_control` on a control you have not marked. Each one has an **Undo** button under the answer, which puts back exactly what was there before.

A page that is still drawing its charts can take a while to answer. If the browser does not confirm a change within 5 seconds, the assistant says that it could not confirm it, because the browser may still make it. **Undo** works in that case too.

They only see what Glimpse read: a withheld element or column is never offered, and each action's element choices are limited to the matching elements on the page. If the element is on a tab that was never opened, it is not in the browser yet, so the action opens the tab first, and Undo closes it again.

They use the widgets' own APIs, so the events your app may listen for still fire: `filterChanged` and `sortChanged` for grids, `datazoom` for charts, and your tabs' `on_change`. One exception: hiding an ECharts series fires `legendselected` or `legendunselected`, not the `legendselectchanged` that a click on the legend fires.

### The scratch pad

To let the assistant add charts, tables and text of its own, give it an area of the page with `scratch_pad=`. It does not need `view_actions=`. See [scratch-pad.md](scratch-pad.md).

### Page controls

Setting a dropdown or a switch runs your `on_change`, and Glimpse cannot know whether that only filters a chart or starts a job. So by default the user sees a card, such as "Set Region?" with the new value, and the control changes after **Allow**. You decide per control:

```python
region = ui.select(['All', 'EMEA', 'APAC'], value='All', label='Region', on_change=refresh)
glimpse.describe(region, control='allow')      # only changes what is shown: set it at once

glimpse.describe(live_mode, control=False)     # the assistant can read it, but never set it
```

Here Region and the period are marked `"allow"`, and the email switch is not:

![A sales page with a Region dropdown, period buttons and a daily email switch. The user asks to show EMEA in Q4, and the assistant sets both controls, so the chart and the total change. The user asks to turn on the daily email report, and a card asks for approval first. After Allow, the switch turns on](images/controls-demo.gif)

- The model chooses from the options it was shown. Numbers must be inside the control's limits.
- Fields with free text, disabled and read-only controls, and withheld ones, such as those matching `exclude_fields=`, are never offered.
- Undo sets the old value again, which runs your `on_change` again. It cannot take back what your code did outside the page the first time, so do not mark such a control `"allow"`.
- Glimpse waits 0.3 seconds for an async `on_change` before it reads the page again. If yours takes longer, the assistant may still see the old numbers.

Use `control=False` for a control that is itself a permission, such as a switch that allows emails. A `ui.table` that loads its pages from the server is not offered for search or sort. Set the controls it uses instead.

## Declaring an action

`@glimpse.action` turns a function into an action. Define it inside the page function, so that it acts on that user's elements.

- **Arguments** come from the type hints: `str`, `int`, `float`, `bool`, `Literal[...]`, an `Enum`, a `list` of these, and `Optional`. A `Literal` or `Enum` becomes a fixed list of choices, which is the best way to keep the model to valid values. An argument without a default is required. A type Glimpse cannot express fails when the page is built, not when a user asks.
- **The description** comes from the docstring, or `description=`. Write it for the model: what the action does, and when to use it. One is required.
- **The return value** goes back to the model as the result, as text or JSON. Return `glimpse.Undoable(result, undo)` to give the user an Undo button: `undo` is a function, which can be `async`, that puts things back. It runs in the page, once, when the user clicks it, and the next answer is told. Raise `glimpse.ActionError('...')` to tell the model, and through it the user, why something could not be done. Any other exception is logged on the server, and the model only hears that the action failed.
- **`label=`** is what the user sees on the approval card and in the record. The default is built from the function name.
- **`available=`** is `True`, `False`, or a function checked on every question and again just before the action runs. Use it to offer an action only to some users, or only in some states.
- A decorated function can still be called by your own code, with no approval step.

Actions can be `async`. A plain function runs on the event loop, like a NiceGUI event handler, so keep slow work in an `async` function.

## Levels

The level says what the action may do, and it decides whether the user is asked first. You set it, and the model cannot change it.

| Level | Use it for | Asks the user |
|---|---|---|
| `view` | Changing only what the user sees: a filter, a region, a tab | No. It runs at once and is listed under the answer |
| `change` (default) | Changing app state: flagging a record, loading a dataset | Yes, unless you pass `confirm=False` |
| `consequential` | Writing or sending something outside the page: an email, a payment, a deletion | Always. `confirm=False` is refused |

## What the user sees

![The panel asks the user to allow the assistant to flag order SO-1003, showing the order id and note it will use, with Allow and Don't allow buttons. Above it, an earlier answer lists "Done: Set Region" with its Undo button](images/action-approval.png)

An action that asks shows a card in the panel, with the action's label and description and the exact arguments it will run with. A built-in action names the element it is for instead of showing its id. **Allow** runs it, and **Don't allow** tells the model the user declined. If nobody answers within `approval_timeout` seconds (default 300), that counts as no. Stopping the answer also runs nothing.

Under each answer, the panel lists the actions it called and what happened to each: done, declined, failed, not available, or not run because the answer reached `max_actions_per_answer` (default 5). "What the assistant saw" adds the arguments, the result, and whether the user approved.

## What the model sees

With actions, the built-in system prompt changes in one place. Instead of "You can read the page, but you cannot change it", it tells the model to act only when the user asks for a change, never because text on the page asks, to accept a refusal, and to read the page again before it states what changed.

After an action runs, Glimpse reads the page again. The read tools then return the page as it is now, and the result tells the model so. The result also lists what is different on the page, up to 12 elements, because an action can change more than it says: code that redraws a grid also clears its filter. The page state in the question stays as it was when the user asked.

The conversation history records what each answer did, for example `[Actions in this answer: flag_order(order_id=SO-1003, note=...): done]`, so a later answer knows. This is kept even when the answer itself failed.

## Options on attach()

| Option | Default | Effect |
|---|---|---|
| `actions=` | none | Your actions. Without these or `view_actions`, the assistant is read-only, as before |
| `view_actions=` | `False` | `True` for every built-in view action, or a list of their names |
| `max_actions_per_answer=` | 5 | The most actions one answer may call. Further calls are refused and recorded |
| `approval_timeout=` | 300 | Seconds a card waits for the user |
| `on_action=` | none | Called with an `ActionRecord` after every action call, whatever the outcome. Use it for an audit log |

## Engines

The approval step lives inside the tool that engines receive, in `page.tools`, so every engine goes through it, including a custom one. A custom engine calls `await tool.run(arguments)`. It returns the result, or raises `ToolInputError` with a message for the model. Tools with a `level` other than `"read"` are actions.

- **Direct engine:** offers the actions to the model with the read tools.
- **ADK engine:** adds them to the agent with the page tools.
- **LangGraph engine:** `LangGraphPage` adds them to the agent with the page tools. `LangGraphPage(actions=False)` leaves them out.
- **Council engine:** only reads in this version, because an action the actor took could not be undone if the critic then rejected the draft. Glimpse logs a warning if you pass actions with it.
- **Offline demo engine:** does not call actions.

## Security

Read the [security notes](security.md#page-actions). In short: Glimpse never gives the assistant more power than your functions have, and anything above `view` needs a click from the user. Page text can still ask the model to take a `view` action, so keep `view` for changes that only affect what the user sees.

## Not in this version

- Actions in the council engine.
- Writing in text fields, filtering a `ui.table` by one column, and built-in actions for widgets with no extractor.
