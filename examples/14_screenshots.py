"""Screenshots: let the assistant look at widgets it cannot read as data.

Run:    python examples/14_screenshots.py

A map, a 3D scene and a bar chart drawn with matplotlib have no data Glimpse can read as text.
With screenshots="unreadable", the assistant can ask for an image of one of them, with the
look_at tool, when a question needs it. Nothing is captured for questions the text answers.

- Only the element is captured, never what covers it, such as the panel or a dialog.
- Elements withheld with glimpse.exclude() are painted grey in the image.
- glimpse.describe(element, screenshot=False) keeps one element out of images entirely.
- Images go to the same provider as the text, and "What the assistant saw" shows each one.

Try this:

1. Ask "What shape is in the 3D scene, and what colour is it?"
2. Ask "Which region sold more units?" The bar chart is drawn by matplotlib, which Glimpse
   reads as an image, rendered on the server.
3. Open "What the assistant saw" under the answer to see the image that was sent.

With an API key for Claude, Gemini or GPT-4o and later, a model decides when to look. Without
one, a small demo engine captures the element you name, with page.capture(), so you can still
see what would be sent.
"""

import matplotlib
from nicegui import ui

import glimpse
from glimpse.engines import detect_model

matplotlib.use('Agg')

AVATAR = ('data:image/svg+xml;utf8,<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
          '<rect width="10" height="10" fill="%23dee2e6"/><circle cx="5" cy="4" r="2" fill="%23868e96"/>'
          '<rect x="2" y="7" width="6" height="3" rx="1.5" fill="%23868e96"/></svg>')


async def demo_engine(messages: list[glimpse.Message], page: glimpse.PageContext):
    """Captures the element the question names, as a model would with look_at, and says what it got."""
    question = messages[-1].content.split('The user asks:')[-1].lower()
    words = {'3d': '3d scene', 'scene': '3d scene', 'map': 'map', 'chart': 'chart', 'region': 'chart', 'units': 'chart'}
    kind = next((kind for word, kind in words.items() if word in question), None)
    element = next((element for element in page.elements if element.kind == kind and element.can_look), None)
    if element is None:
        yield 'This demo looks at the map, the 3D scene or the units chart. Name one of them in your question.'
        return
    try:
        image = await page.capture(element.id)
    except glimpse.ImageError as error:
        yield str(error)
        return
    yield (f'With a model, I would now look at a {image.width} by {image.height} pixel image of {element.label or element.kind} '
           f'[ref:{element.id}]. Open "What the assistant saw" below to see it.')


@ui.page('/')
def index() -> None:
    ui.label('Field sites').classes('text-xl')
    with ui.row():
        with ui.card():
            ui.label('Sites')
            sites = ui.leaflet(center=(40.42, -3.70), zoom=6).classes('w-96 h-64')
            sites.marker(latlng=(40.42, -3.70))
            sites.marker(latlng=(41.39, 2.17))
        with ui.card():
            ui.label('Prototype')
            with ui.scene(width=384, height=256) as scene:
                scene.box().material('#e8590c').move(z=0.5)
        with ui.card():
            with ui.pyplot(figsize=(4, 2.7)):
                import matplotlib.pyplot as plt

                plt.bar(['North', 'South', 'East'], [42, 77, 30], color='#3b5bdb')
                plt.title('Units sold')
    with ui.card():
        ui.label('Site manager')
        badge = ui.image(AVATAR).classes('w-24 h-24')
        glimpse.describe(badge, label='Manager photo', screenshot=False)

    glimpse.attach(
        engine='auto' if detect_model() else demo_engine,
        screenshots='unreadable',
        suggestions=['What shape is in the 3D scene, and what colour is it?', 'Which region sold more units?'],
        open=True,
    )


ui.run(title='Glimpse screenshots')
