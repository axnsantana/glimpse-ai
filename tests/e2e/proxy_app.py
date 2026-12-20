"""A page for testing Glimpse behind a reverse proxy (#14). See docs/deploying.md.

The engine answers by the question: "silent N" waits N seconds before a word, "long N" streams for N
seconds, anything else answers at once and cites the revenue label. The log says when an answer ends
and why, so a closed tab shows as a cancelled engine.
"""

import asyncio
import logging
import sys
import time

from nicegui import ui

import glimpse

log = logging.getLogger('proxy_app')
logging.basicConfig(level=logging.INFO, stream=sys.stdout, format='%(asctime)s %(name)s %(message)s')


async def engine(messages, page):
    question = messages[-1].content.split()
    started = time.monotonic()
    log.info('engine started: %s', ' '.join(question))
    try:
        seconds = int(question[1]) if len(question) > 1 and question[1].isdigit() else 0
        if question[0] == 'silent':
            await asyncio.sleep(seconds)
            yield f'Answered after {seconds} seconds of silence.'
        elif question[0] == 'long':
            index = 0
            while time.monotonic() - started < seconds:
                yield f'word{index} '
                index += 1
                await asyncio.sleep(0.5)
            yield f'\n\nStreamed {index} words over {seconds} seconds.'
        else:
            yield f'Revenue is 1,200 [ref:{page.elements[0].id}].'
        log.info('engine finished after %.0fs', time.monotonic() - started)
    except (asyncio.CancelledError, GeneratorExit):
        log.info('engine cancelled after %.0fs', time.monotonic() - started)
        raise


@ui.page('/')
def index() -> None:
    ui.label('Revenue: 1,200')
    glimpse.attach(engine=engine, open=True, probe=False, keep_history=True)


ui.run(port=int(sys.argv[1]) if len(sys.argv) > 1 else 8082, show=False, reload=False, show_welcome_message=False)
