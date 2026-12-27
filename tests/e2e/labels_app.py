"""Every text of the panel replaced, to see that no English is left (#64)."""

import re
import tempfile

from nicegui import ui

import glimpse
from glimpse.tools import ToolInputError

MARKED = {name: '«' + ''.join(re.findall(r'\{\w+\}', text)) + '»' for name, text in glimpse.LABELS.items()}

HISTORY = tempfile.mkdtemp()


async def scripted(messages, page):
    if messages[-1].content.startswith('9'):
        raise glimpse.EngineError('The model is busy right now. Please try again in a moment.')
    tools = {tool.name: tool for tool in page.tools}
    region = next(element for element in page.elements if element.kind != 'text')
    try:
        await tools['set_control'].run({'element_id': region.id, 'value': '2'})
    except ToolInputError:
        pass
    yield f'42 [ref:{region.id}] ![7](https://example.com/7.png) [8](https://example.com/8)'
    yield glimpse.events.Custom(glimpse.FOLLOW_UPS_EVENT, ['9'])


@ui.page('/')
def page() -> None:
    ui.select(['1', '2'], value='1', label='0')
    glimpse.attach(engine=scripted, view_actions=True, open=True, title='#', labels=MARKED, suggestions=['3'],
                   on_feedback=lambda feedback: None, history=HISTORY, user='1')


ui.run()
