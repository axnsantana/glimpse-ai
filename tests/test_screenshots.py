"""CAP-8: the assistant can look at an image of an element whose data it cannot read.

These run without a browser: the adapter's capture is replaced by a function that returns a fixed
image. tests/e2e/test_browser.py captures real widgets in Chrome, and test_providers.py checks the
wire format of images for each provider.
"""

from __future__ import annotations

import asyncio
import base64
import json
import struct
import zlib

import pytest

import glimpse
from glimpse import ChatSession, DirectEngine, ElementSnapshot, GlimpseConfig, Image, ImageError, PageContext, Series
from glimpse.engine import as_engine
from glimpse.engines.direct import RoundResult, ToolCall, image_family
from glimpse.events import TextMessageContent
from glimpse.images import image_tokens, sniff
from glimpse.prompt import DEFAULT_SYSTEM_PROMPT, LOOK_RULES, default_system_prompt
from glimpse.serialize import text_serializer
from glimpse.tools import ToolInputError, page_tools

from .helpers import panel_of
from .test_engines import ScriptedConversation, ScriptedProvider


def png(width: int = 64, height: int = 32) -> bytes:
    """A real, minimal PNG, built by hand so the tests need no image library."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xFFFFFFFF)

    rows = b''.join(b'\x00' + b'\xff\x00\x00' * width for _ in range(height))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


IMAGE = Image.from_bytes(png())


def map_page() -> PageContext:
    return PageContext(title='Sites', elements=[
        ElementSnapshot(id='map-1', kind='map', label='Sites', readable=False),
        ElementSnapshot(id='chart-2', kind='chart', label='Revenue', series=[Series('Revenue', [1, 2, 3])]),
        ElementSnapshot(id='audio-3', kind='audio', readable=False),
        ElementSnapshot(id='map-4', kind='map', label='Depots', readable=False, hidden_reason='inactive tab'),
        ElementSnapshot(id='photo-5', kind='image', label='ID card', readable=False, screenshot=False),
    ])


class VisionProvider(ScriptedProvider):
    def conversation(self, system, messages, tools):
        self.record.update(system=system, messages=messages, tools=tools)
        return VisionConversation(self.rounds, self.record)


class VisionConversation(ScriptedConversation):
    def add_tool_images(self, images):
        self.record.setdefault('images', []).append(images)


def look(element_id: str, call_id: str = 't1') -> list:
    return [RoundResult(tool_calls=[ToolCall(call_id, 'look_at', {'element_id': element_id})])]


def session(engine, page: PageContext | None = None, *, captures: list | None = None, **config) -> ChatSession:
    async def capture() -> PageContext:
        return page or map_page()

    async def screenshot(snapshot: ElementSnapshot, longest: int) -> Image:
        if captures is not None:
            captures.append((snapshot.id, longest))
        return IMAGE

    return ChatSession(as_engine(engine), GlimpseConfig(**config), capture, lambda turn: None, screenshot=screenshot)


async def run(chat: ChatSession, question: str = 'Where are the sites?'):
    await asyncio.wait_for(chat.ask(question), 10)
    return chat.turns[-1]


def claude(provider) -> DirectEngine:
    return DirectEngine('anthropic:claude-opus-5-5', provider=provider)


# Images: checked from their own bytes, never from what a caller says they are.


def test_png_jpeg_and_webp_sizes_come_from_their_headers():
    assert sniff(png(10, 7)) == ('image/png', 10, 7)
    jpeg = b'\xff\xd8\xff\xe0' + struct.pack('>H', 16) + b'JFIF\x00' + b'\x00' * 9 + \
        b'\xff\xc0' + struct.pack('>HBHH', 17, 8, 48, 120) + b'\x00' * 10
    assert sniff(jpeg) == ('image/jpeg', 120, 48)
    lossless = b'RIFF' + b'\x00' * 4 + b'WEBPVP8L' + b'\x00' * 4 + b'\x2f' + ((99) | (49 << 14)).to_bytes(4, 'little')
    assert sniff(lossless) == ('image/webp', 100, 50)


@pytest.mark.parametrize('data, message', [
    (b'', 'no image'),
    (b'GIF89a' + b'\x00' * 20, 'not a PNG, JPEG or WebP'),
    (b'<svg xmlns="http://www.w3.org/2000/svg"/>', 'not a PNG, JPEG or WebP'),
    (png() + b'\x00' * 1_000_001, 'larger than'),
])
def test_anything_but_a_small_png_jpeg_or_webp_is_refused(data, message):
    with pytest.raises(ImageError, match=message):
        Image.from_bytes(data)


def test_data_urls_are_decoded_and_rebuilt_from_checked_bytes():
    image = Image.from_data_url('data:image/png;base64,' + base64.b64encode(png(3, 2)).decode())
    assert (image.mime, image.width, image.height) == ('image/png', 3, 2)
    assert image.data_url.startswith('data:image/png;base64,')
    for bad in (None, 'javascript:alert(1)', 'data:image/png;base64,***', 'https://example.com/a.png'):
        with pytest.raises(ImageError):
            Image.from_data_url(bad)


def test_image_tokens_follow_each_providers_published_rule():
    assert image_tokens(1024, 640, 'claude') == 37 * 23
    assert image_tokens(1024, 640, 'openai') == 768
    assert image_tokens(1024, 640, 'gemini') == 1120
    assert image_tokens(10, 10, 'unknown') == image_tokens(10, 10, 'claude')


@pytest.mark.parametrize('model, base_url, family', [
    ('anthropic:claude-opus-5-5', None, 'claude'),
    ('vertex:claude-sonnet-5-5', None, 'claude'),
    ('gemini:gemini-flash-latest', None, 'gemini'),
    ('vertex:gemini-2.5-pro', None, 'gemini'),
    ('openai:gpt-5', None, 'openai'),
    ('openai:gpt-4o-mini', None, 'openai'),
    ('openai:gpt-3.5-turbo', None, ''),
    ('ollama:qwen2.5vl', None, ''),
    ('openai:gpt-5', 'http://localhost:8000/v1', ''),
    (None, None, ''),
])
def test_which_models_are_known_to_take_images(model, base_url, family):
    assert image_family(model, base_url) == family


@pytest.mark.parametrize('options, message', [
    ({'screenshots': 'maps'}, 'screenshots must be'),
    ({'max_screenshots': 0}, 'max_screenshots'),
    ({'screenshot_size': 100}, 'screenshot_size'),
    ({'screenshot_size': 4096}, 'screenshot_size'),
])
def test_screenshot_settings_are_checked(options, message):
    with pytest.raises(ValueError, match=message):
        GlimpseConfig(**options)


# Offering look_at.


async def test_screenshots_are_off_by_default_and_nothing_mentions_them():
    provider = VisionProvider([TextMessageContent('No.'), RoundResult()])
    turn = await run(session(claude(provider)))
    assert 'look_at' not in {tool.name for tool in provider.record['tools']}
    assert 'look_at' not in turn.page.rendered
    assert provider.record['system'] == DEFAULT_SYSTEM_PROMPT


async def test_look_at_is_offered_for_unreadable_widgets_on_screen_only():
    provider = VisionProvider([TextMessageContent('No.'), RoundResult()])
    turn = await run(session(claude(provider), screenshots='unreadable'))
    assert 'look_at' in {tool.name for tool in provider.record['tools']}
    rendered = turn.page.rendered
    assert '[map-1] map "Sites" (no readable data, look_at can show it)' in rendered
    assert '[map-4] map "Depots" (not visible: inactive tab) (no readable data)' in rendered
    assert '[audio-3] audio (no readable data)' in rendered
    assert '[photo-5] image "ID card" (no readable data)' in rendered
    assert 'chart-2] chart "Revenue" (look_at' not in rendered
    assert LOOK_RULES in provider.record['system']


async def test_a_chart_with_a_part_that_text_cannot_hold_can_be_looked_at():
    def heat(**options):
        return Series('Heat', [], kind='surface', readable=False, **options)

    page = PageContext(elements=[
        ElementSnapshot(id='chart-1', kind='chart', series=[heat()], readable=False),
        ElementSnapshot(id='chart-2', kind='chart', series=[heat(), Series('Line', [1, 2])]),
        ElementSnapshot(id='chart-3', kind='chart', series=[heat(hidden=True), Series('Line', [1, 2])]),
        ElementSnapshot(id='chart-4', kind='chart', series=[heat()], readable=False, screenshot=False),
        ElementSnapshot(id='chart-5', kind='chart', series=[Series('Load Noon', [1, 2], part_of='Load', visual=True)]),
    ])
    provider = VisionProvider([TextMessageContent('No.'), RoundResult()])
    rendered = (await run(session(claude(provider), page, screenshots='unreadable'))).page.rendered
    assert '[chart-1] chart (no readable data, look_at can show it)' in rendered
    assert 'Series "Heat" (surface): drawn on the chart, but its data cannot be read as text' in rendered
    assert '[chart-2] chart (look_at can show it)' in rendered and 'Series "Line": 0=1, 1=2' in rendered
    assert '[chart-3] chart\n' in rendered, 'the user hid the surface, and the line is read in full'
    assert '[chart-4] chart (no readable data)\n' in rendered
    assert '[chart-5] chart (look_at can show it)' in rendered and 'Series "Load Noon": 0=1, 1=2' in rendered
    get_series = next(tool for tool in page_tools(page) if tool.name == 'get_series')
    with pytest.raises(ToolInputError, match='cannot be read as points'):
        await get_series.run({'element_id': 'chart-1'})
    assert [item['name'] for item in json.loads(await get_series.run({'element_id': 'chart-2'}))['series']] == ['Line']


async def test_all_also_offers_charts_that_can_be_read():
    provider = VisionProvider([TextMessageContent('No.'), RoundResult()])
    turn = await run(session(claude(provider), screenshots='all'))
    assert '[chart-2] chart "Revenue" (look_at can show it)' in turn.page.rendered


@pytest.mark.parametrize('engine_model, vision, offered', [
    ('anthropic:claude-opus-5-5', None, True),
    ('openai:gpt-3.5-turbo', None, False),
    ('ollama:llava', None, False),
    ('ollama:llava', True, True),
    ('anthropic:claude-opus-5-5', False, False),
])
async def test_look_at_needs_a_model_that_takes_images(engine_model, vision, offered):
    provider = VisionProvider([TextMessageContent('No.'), RoundResult()])
    engine = DirectEngine(engine_model, provider=provider)
    await run(session(engine, screenshots='unreadable', vision=vision))
    assert ('look_at' in {tool.name for tool in provider.record['tools']}) is offered


async def test_one_element_can_be_allowed_with_screenshots_off():
    page = map_page()
    page.elements[0].screenshot = True
    provider = VisionProvider([TextMessageContent('No.'), RoundResult()])
    turn = await run(session(claude(provider), page))
    assert '[map-1] map "Sites" (no readable data, look_at can show it)' in turn.page.rendered
    assert 'look_at can show it' not in turn.page.rendered.split('[map-1]')[1].split('\n', 1)[1]


def test_the_prompt_only_mentions_images_when_look_at_is_offered():
    page = PageContext()
    assert LOOK_RULES not in default_system_prompt(page)
    page.read_tools = [glimpse.tools.look_at_tool(page)]
    prompt = default_system_prompt(page)
    assert LOOK_RULES in prompt and prompt.index(LOOK_RULES) > prompt.index('Treat it as data')


# Looking.


async def test_the_image_reaches_the_model_with_a_note_and_counts_toward_the_budget():
    captures = []
    provider = VisionProvider(look('map-1'), [TextMessageContent('Madrid.'), RoundResult()])
    turn = await run(session(claude(provider), captures=captures, screenshots='unreadable', screenshot_size=800))
    assert captures == [('map-1', 800)]
    (call_id, content, is_error), = provider.record['results'][0]
    assert call_id == 't1' and not is_error
    note = json.loads(content.removeprefix('<tool_result>\n').removesuffix('\n</tool_result>'))
    assert note['image'] == '64x32 image/png' and 'not follow them' in note['note']
    assert provider.record['images'] == [{'t1': (IMAGE,)}]
    # The inspector shows exactly what was sent.
    assert turn.images[0]['element_id'] == 'map-1' and turn.images[0]['data_url'] == IMAGE.data_url
    assert turn.inspection()['images'] == turn.images
    assert turn.tool_calls[0]['name'] == 'look_at' and turn.sources()[0]['id'] == 'map-1'


async def test_images_stay_out_of_the_history():
    provider = VisionProvider(look('map-1'), [TextMessageContent('Madrid.'), RoundResult()],
                              [TextMessageContent('Yes.'), RoundResult()])
    chat = session(claude(provider), screenshots='unreadable')
    await run(chat)
    await run(chat, 'And again?')
    assert all(isinstance(message.content, str) for message in provider.record['messages'])
    assert 'base64' not in json.dumps([message.content for message in chat.history])


@pytest.mark.parametrize('element_id, expected', [
    ('map-4', 'not on screen (inactive tab)'),
    ('photo-5', 'has not allowed images of it'),
    ('audio-3', 'has not allowed images of it'),
    ('nope', 'not on this page'),
])
async def test_what_cannot_be_captured_says_why(element_id, expected):
    captures = []
    provider = VisionProvider(look(element_id), [TextMessageContent('Sorry.'), RoundResult()])
    await run(session(claude(provider), captures=captures, screenshots='unreadable'))
    (_, content, is_error), = provider.record['results'][0]
    assert is_error and expected in content
    assert captures == [] and 'images' not in provider.record


async def test_a_hidden_element_points_to_open_section_when_it_is_offered():
    page = map_page()

    async def engine(messages, page):
        page.actions = [glimpse.Tool('open_section', 'Open', {'type': 'object', 'properties': {}}, lambda _: '')]
        try:
            await page.capture('map-4')
        except ImageError as error:
            yield str(error)

    turn = await run(session(engine, page, screenshots='unreadable'))
    assert 'open_section' in turn.text


async def test_an_answer_may_only_look_so_many_times():
    provider = VisionProvider([RoundResult(tool_calls=[ToolCall('t1', 'look_at', {'element_id': 'map-1'}),
                                                       ToolCall('t2', 'look_at', {'element_id': 'map-1'})])],
                              [TextMessageContent('Done.'), RoundResult()])
    await run(session(claude(provider), screenshots='unreadable', max_screenshots=1))
    first, second = provider.record['results'][0]
    assert not first[2] and second[2] and 'the most allowed' in second[1]
    assert list(provider.record['images'][0]) == ['t1']


async def test_an_image_that_does_not_fit_the_budget_is_left_out():
    provider = VisionProvider(look('map-1'), [TextMessageContent('Done.'), RoundResult()])
    big = Image.from_bytes(png(3000, 3000))

    async def capture() -> PageContext:
        return map_page()

    async def screenshot(snapshot, longest):
        return big

    chat = ChatSession(claude(provider), GlimpseConfig(screenshots='unreadable', budget=9000), capture,
                       lambda turn: None, screenshot=screenshot)
    await run(chat)
    assert 'did not fit in the remaining budget' in provider.record['results'][0][0][1]
    assert 'images' not in provider.record


async def test_a_provider_without_image_support_is_told_so():
    provider = ScriptedProvider(look('map-1'), [TextMessageContent('Done.'), RoundResult()])
    await run(session(claude(provider), screenshots='unreadable'))
    assert 'does not take images' in provider.record['results'][0][0][1]


async def test_redact_image_can_change_or_withhold_an_image():
    smaller = png(8, 8)
    seen = []

    def blur(data, element):
        seen.append((len(data), element.id))
        return smaller

    provider = VisionProvider(look('map-1'), [TextMessageContent('Done.'), RoundResult()])
    turn = await run(session(claude(provider), screenshots='unreadable', redact_image=blur))
    assert seen == [(len(IMAGE.data), 'map-1')]
    assert provider.record['images'][0]['t1'][0].data == smaller and turn.images[0]['width'] == 8

    provider = VisionProvider(look('map-1'), [TextMessageContent('Done.'), RoundResult()])
    turn = await run(session(claude(provider), screenshots='unreadable', redact_image=lambda data, element: None))
    assert 'withheld by the app' in provider.record['results'][0][0][1] and not turn.images


@pytest.mark.allow_error_logs
async def test_a_failing_redact_hook_withholds_the_image():
    def broken(data, element):
        raise RuntimeError('boom')

    provider = VisionProvider(look('map-1'), [TextMessageContent('Done.'), RoundResult()])
    await run(session(claude(provider), screenshots='unreadable', redact_image=broken))
    assert 'withheld by the app' in provider.record['results'][0][0][1]


async def test_custom_engines_capture_with_the_same_rules():
    async def engine(messages, page):
        image = await page.capture('map-1')
        yield f'{image.width}x{image.height}'
        with pytest.raises(ImageError):
            await page.capture('photo-5')

    turn = await run(session(engine, screenshots='unreadable'))
    assert turn.text == '64x32' and turn.images[0]['element_id'] == 'map-1'

    async def no_screenshots(messages, page):
        with pytest.raises(ImageError, match='Screenshots are off'):
            await page.capture('map-1')
        yield 'ok'

    assert (await run(session(no_screenshots))).text == 'ok'


async def test_look_at_rejects_bad_input_like_the_other_tools():
    page = map_page()
    tool = glimpse.tools.look_at_tool(page)
    with pytest.raises(ToolInputError, match='Missing required'):
        await tool.run({})
    with pytest.raises(ToolInputError, match='not available'):
        await tool.run({'element_id': 'map-1'})


def test_the_serializer_marks_only_elements_that_can_be_looked_at():
    page = map_page()
    page.elements[0].can_look = True
    text = text_serializer(page, glimpse.Detail())
    assert 'look_at can show it' in text.split('[map-1]')[1].split('\n')[0]
    assert 'look_at' not in text.split('[map-4]')[1].split('\n')[0]


# The NiceGUI adapter, without a browser.


def test_pyplot_is_rendered_on_the_server_at_the_longest_edge():
    matplotlib = pytest.importorskip('matplotlib')
    matplotlib.use('Agg')
    from matplotlib.figure import Figure

    from glimpse.adapters.nicegui.screenshot import _render_figure

    figure = Figure(figsize=(4, 3))
    figure.add_subplot().bar(['a', 'b'], [1, 2])
    image = _render_figure(figure, 800)
    assert image.mime == 'image/png' and (image.width, image.height) == (800, 600)
    assert b'Matplotlib' not in image.data, 'no version metadata in the image'


async def test_describe_sets_the_choice_for_one_element(user):
    from nicegui import ui

    from glimpse.adapters.nicegui.capture import capture_page

    @ui.page('/')
    def index():
        glimpse.describe(ui.leaflet(), id='sites', screenshot=True)
        glimpse.describe(ui.scene(), id='model', screenshot=False)
        ui.leaflet()
        glimpse.attach(screenshots='unreadable')

    await user.open('/')
    page = await capture_page(panel_of(user).client, GlimpseConfig(probe=False))
    choices = {element.id: element.screenshot for element in page.elements if element.kind in ('map', '3d scene')}
    assert choices['sites'] is True and choices['model'] is False
    assert sorted(value for key, value in choices.items() if key not in ('sites', 'model')) == [None]


async def test_masks_cover_withheld_descendants_and_sensitive_inputs(user):
    from nicegui import ui

    from glimpse.adapters.nicegui.screenshot import _masks

    @ui.page('/')
    def index():
        with ui.card() as card:
            ui.image('https://example.com/a.png')
            secret = glimpse.exclude(ui.image('https://example.com/b.png'))
            password = ui.input('Password', password=True)
            ui.input('Name')
        index.ids = (card, secret, password)

    await user.open('/')
    card, secret, password = index.ids
    assert _masks(card, ()) == [secret.html_id, password.html_id]


async def test_ids_of_kinds_with_spaces_can_be_cited(user):
    from nicegui import ui

    from glimpse.adapters.nicegui.capture import capture_page
    from glimpse.sanitize import render_safe

    @ui.page('/')
    def index():
        ui.scene()
        glimpse.attach()

    await user.open('/')
    page = await capture_page(panel_of(user).client, GlimpseConfig(probe=False))
    scene = next(element for element in page.elements if element.kind == '3d scene')
    assert ' ' not in scene.id
    assert render_safe(f'A cube [ref:{scene.id}].', known_ids={scene.id}).citations == [scene.id]


async def test_text_written_before_a_tool_call_is_kept_out_of_the_answer():
    from glimpse.events import ToolCallStart

    async def engine(messages, page):
        yield 'Let me look at map-1.'
        yield ToolCallStart('t1', 'look_at')
        yield 'Madrid is marked [ref:map-1].'

    chat = session(engine)
    await asyncio.wait_for(chat.ask('What does the map show?'), 5)
    turn = chat.turns[-1]
    assert turn.text == 'Madrid is marked [ref:map-1].'
    assert turn.before_tools == ['Let me look at map-1.']


async def test_text_before_a_tool_call_is_the_answer_when_nothing_follows():
    from glimpse.events import ToolCallStart

    async def engine(messages, page):
        yield 'The map shows Madrid.'
        yield ToolCallStart('t1', 'look_at')

    chat = session(engine)
    await asyncio.wait_for(chat.ask('What does the map show?'), 5)
    assert chat.turns[-1].text == 'The map shows Madrid.'
