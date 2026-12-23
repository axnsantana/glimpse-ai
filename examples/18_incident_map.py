"""Incident map: the assistant finds the answer in the data and shows it on the map.

Run:    python examples/18_incident_map.py

A map and a table of electrical incidents, with one call to attach(). Glimpse reads the
table, and view_actions=True lets the assistant move the map, filter the grid and more,
always with Undo. No action is written for this page. Glimpse cannot read what is drawn on
a map, so context= says what the dots are.

Try this, with a model connected (see 07_choose_your_model.py):

1. Ask "Which region has the most incidents? Show it on the map." The assistant counts
   the rows by region and zooms the map, where each incident then shows its details.
2. Ask "What is causing them?" The answer covers the same region.
3. Click Undo under the first answer. The map goes back to the whole country.

Without a key, the offline demo mode answers simple questions but does not move the map.
The incidents are made up. The map tiles come from OpenStreetMap, so they need internet access.
"""

from nicegui import ui

import glimpse

# Town, region, latitude, longitude, cause, customers without power
INCIDENTS = [
    ('Seville', 'Andalusia', 37.39, -5.98, 'Storm', 4200), ('Madrid', 'Madrid', 40.42, -3.70, 'Overload', 3100),
    ('Barcelona', 'Catalonia', 41.39, 2.17, 'Overload', 2800), ('Córdoba', 'Andalusia', 37.89, -4.78, 'Storm', 1900),
    ('A Coruña', 'Galicia', 43.36, -8.41, 'Storm', 950), ('Málaga', 'Andalusia', 36.72, -4.42, 'Overload', 2600),
    ('Valencia', 'Valencia', 39.47, -0.38, 'Equipment fault', 1700), ('Granada', 'Andalusia', 37.18, -3.60, 'Storm', 1450),
    ('Girona', 'Catalonia', 41.98, 2.82, 'Storm', 620), ('Jaén', 'Andalusia', 37.77, -3.79, 'Storm', 880),
    ('Alcalá de Henares', 'Madrid', 40.48, -3.36, 'Equipment fault', 740), ('Huelva', 'Andalusia', 37.26, -6.95, 'Storm', 1100),
    ('Zaragoza', 'Aragon', 41.65, -0.88, 'Equipment fault', 1300), ('Almería', 'Andalusia', 36.84, -2.46, 'Equipment fault', 560),
    ('Tarragona', 'Catalonia', 41.12, 1.25, 'Overload', 830), ('Jerez', 'Andalusia', 36.69, -6.14, 'Storm', 1250),
    ('Alicante', 'Valencia', 38.35, -0.48, 'Storm', 1150), ('Vigo', 'Galicia', 42.24, -8.72, 'Storm', 710),
]
ZOOM_FOR_DETAILS = 7


@ui.page('/')
def incidents_page() -> None:
    # Each incident's label is on the map from the start, and shows once the map is close enough to read it.
    ui.add_css('.far .leaflet-tooltip { visibility: hidden }')

    ui.label('Electrical incidents today').classes('text-h5')
    with ui.element().classes('w-full far') as frame:
        incident_map = ui.leaflet(center=(40.0, -3.6), zoom=5).classes('w-full h-72')
    for town, _, latitude, longitude, cause, customers in INCIDENTS:
        incident_map.generic_layer(name='circleMarker', args=[[latitude, longitude], {'radius': 6, 'color': '#c92a2a'}])
        incident_map.generic_layer(name='tooltip', args=[[latitude, longitude], {
            'content': f'<b>{town}</b><br>{cause}: {customers:,} out', 'permanent': True, 'direction': 'top', 'offset': [0, -4]}])
    incident_map.on('map-zoomend', lambda: frame.classes(
        **({'remove': 'far'} if incident_map.zoom >= ZOOM_FOR_DETAILS else {'add': 'far'})))

    ui.aggrid({
        'columnDefs': [
            {'field': 'town', 'headerName': 'Town'},
            {'field': 'region', 'headerName': 'Region', 'filter': True},
            {'field': 'cause', 'headerName': 'Cause', 'filter': True},
            {'field': 'customers', 'headerName': 'Customers out', 'filter': 'agNumberColumnFilter'},
        ],
        'rowData': [{'town': town, 'region': region, 'cause': cause, 'customers': customers}
                    for town, region, _, _, cause, customers in INCIDENTS],
    }).classes('w-full h-64')

    glimpse.attach(
        view_actions=True,
        context='Each dot on the map is a row of the table. Keep answers to one or two short sentences.',
        suggestions=['Which region has the most incidents? Show it on the map.', 'What is causing them?'],
        open=True,
    )


ui.run(title='Glimpse incident map')
