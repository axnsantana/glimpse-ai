"""Hostile page data and a model that repeats it, to see that nothing runs on the scratch pad (#62)."""

from nicegui import ui

import glimpse

BAD = '<img src=x onerror="window.hacked=1"><script>window.hacked=1</script>'
TEXT = f"""{BAD} ![x](https://evil.example/p.png) [click](https://evil.example/?d=1) [js](javascript:window.hacked=1)

# Heading **bold** and *italic* `code`

| a | b |
|---|---|
| {BAD} | 2 |

- one
- two
"""


async def scripted(messages, page):
    tools = {tool.name: tool for tool in page.tools}
    source = {'element_id': next(element.id for element in page.elements if element.table), 'title': BAD}
    for chart in ('bar', 'pie', 'line'):
        await tools['pad_chart'].run({**source, 'chart': chart, 'x': ':formatter', 'y': ['n']})
    await tools['pad_table'].run({**source, 'columns': [':formatter', 'n']})
    await tools['pad_text'].run({'title': BAD, 'text': TEXT})
    yield 'Done.'


@ui.page('/')
def page() -> None:
    ui.table(title='Data', columns=[{'name': ':formatter', 'label': BAD, 'field': ':formatter'},
                                    {'name': 'n', 'label': 'n', 'field': 'n'}],
             rows=[{':formatter': BAD, 'n': 1}, {':formatter': '() => { window.hacked = 1 }', 'n': 2}], row_key='n')
    glimpse.attach(engine=scripted, scratch_pad=ui.card().classes('w-full pad'), open=True)


ui.run()
