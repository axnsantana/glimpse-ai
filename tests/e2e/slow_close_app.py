"""An engine that takes a while to stop, as an agent framework closing its model connection can."""

import asyncio

from nicegui import ui

import glimpse


async def slow_to_close(messages, page):
    await asyncio.sleep(0.1)  # Text right after "Thinking" is held back until the next update.
    try:
        yield f'Answering {messages[-1].content}'
        if 'first' in messages[-1].content:
            await asyncio.sleep(60)
    finally:
        if 'first' in messages[-1].content:
            await asyncio.sleep(3)


@ui.page('/')
def page() -> None:
    glimpse.attach(engine=slow_to_close, open=True, probe=False)


ui.run()
