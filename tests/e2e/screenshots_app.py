"""Screenshots in a real browser. A scripted engine captures elements with page.capture(), as a custom engine can.

Ask "look <kind or id>" to capture the first element of that kind, or that ID, for example "look 3d scene".
The answer gives the image's size and type, and the inspector shows the image itself.
"""

import base64

import matplotlib
from nicegui import ui

import glimpse
from glimpse import ImageError

matplotlib.use('Agg')

# A 40 x 40 red square, served from this app, so no network is needed.
RED_PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAACgAAAAoCAIAAAADnC86AAAALUlEQVR4nO3NAQ0AAAgDILV/Z43xzUEBeitjQq9Y'
                           'LBaLxWKxWCwWi8VisfhlfNx8AU/2fBdLAAAAAElFTkSuQmCC')


async def scripted(messages, page):
    kind = messages[-1].content.split('The user asks: ')[-1].removeprefix('look ').strip()
    element = next((element for element in page.elements if element.kind == kind or element.id == kind), None)
    if element is None:
        yield f'NO ELEMENT {kind}'
        return
    try:
        image = await page.capture(element.id)
    except ImageError as error:
        yield f'ERROR {error}'
        return
    yield f'IMAGE {element.id} {image.width}x{image.height} {image.mime}'


@ui.page('/')
def index() -> None:
    with ui.row():
        chart = ui.echart({
            'animation': False,
            'xAxis': {'type': 'category', 'data': ['A', 'B']},
            'yAxis': {'type': 'value'},
            'series': [{'type': 'bar', 'data': [3, 5], 'itemStyle': {'color': '#ff0000'}}],
        }).classes('w-80 h-60')
        glimpse.describe(chart, screenshot=True)
        with ui.pyplot(figsize=(4, 3)) as plot:
            import matplotlib.pyplot as plt

            plt.bar(['North', 'South'], [4, 7], color='blue')
            plt.title('Units')
        glimpse.describe(plot, id='units-plot')
        with ui.scene(width=320, height=240) as scene:
            scene.box().material('#00ff00')
        app_image = ui.image(f'data:image/png;base64,{base64.b64encode(RED_PNG).decode()}').classes('w-40 h-40')
        glimpse.describe(app_image, id='logo')
    with ui.card().classes('w-80') as card:
        ui.label('Badge')
        visible = ui.image(f'data:image/png;base64,{base64.b64encode(RED_PNG).decode()}').classes('w-20 h-20')
        secret = ui.image(f'data:image/png;base64,{base64.b64encode(RED_PNG).decode()}').classes('w-20 h-20')
        glimpse.exclude(secret)
    glimpse.describe(card, id='badge', screenshot=True)
    _ = visible
    with ui.row():
        figure = ui.plotly({'data': [{'type': 'bar', 'x': ['X', 'Y'], 'y': [2, 6], 'marker': {'color': '#ff00ff'}}],
                            'layout': {'width': 320, 'height': 240, 'margin': {'l': 30, 'r': 10, 't': 10, 'b': 30}}})
        glimpse.describe(figure, id='magenta-plot', screenshot=True)
        diagram = ui.mermaid('graph LR; Start --> Finish')
        glimpse.describe(diagram, id='flow', screenshot=True)
    # No screenshot=True here: text cannot hold a heatmap, so screenshots='unreadable' covers it.
    heatmap = ui.echart({
        'animation': False, 'xAxis': {'type': 'category', 'data': ['Mon', 'Tue']},
        'yAxis': {'type': 'category', 'data': ['AM', 'PM']},
        'series': [{'type': 'heatmap', 'name': 'Load', 'itemStyle': {'color': '#ff0000'},
                    'data': [[0, 0, 1], [1, 0, 2], [0, 1, 3], [1, 1, 4]]}],
        'visualMap': {'show': False, 'min': 0, 'max': 4, 'inRange': {'color': ['#ff0000', '#ff0000']}},
    }).classes('w-80 h-60')
    glimpse.describe(heatmap, id='load-heatmap')
    world = ui.leaflet(center=(40.4, -3.7), zoom=5).classes('w-80 h-60')
    world.marker(latlng=(40.4, -3.7))
    # An area east of the marker. Leaflet draws it in an SVG that it moves with a CSS transform.
    world.generic_layer(name='polygon', args=[[(41.4, 0.0), (41.4, 2.0), (39.4, 2.0), (39.4, 0.0)],
                                              {'color': '#00ffff', 'fillColor': '#00ffff', 'fillOpacity': 1}])
    glimpse.describe(world, id='world')
    private = ui.image(f'data:image/png;base64,{base64.b64encode(RED_PNG).decode()}').classes('w-10 h-10')
    glimpse.describe(private, id='private-photo', screenshot=False)
    with ui.tabs() as tabs:
        ui.tab('Main')
        other = ui.tab('Other')
    with ui.tab_panels(tabs, value='Main'):
        with ui.tab_panel('Main'):
            ui.label('Main tab')
        with ui.tab_panel(other):
            glimpse.describe(ui.leaflet(center=(40.4, -3.7)).classes('w-80 h-60'), id='depots')

    glimpse.attach(engine=scripted, screenshots='unreadable', open=True)


ui.run(title='Glimpse screenshots')
