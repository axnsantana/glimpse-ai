"""Scatter charts whose points are in no order, already zoomed in the browser. Each y is the point's place in the data."""

from nicegui import ui

import glimpse

NUMBERS = [10, 50, 20, 7, 33, 21, 90]
TIMES = ['2026-12-03', '2026-12-01', '2026-12-20', '2026-12-04 23:30', '2026-12-02T04:59:00Z', '2026-12-31']
LETTERS = list('cadbacda')


def echart(name: str, axis: dict, x: list, start, end) -> None:
    ui.echart({'xAxis': axis, 'yAxis': {}, 'dataZoom': [{'type': 'inside', 'startValue': start, 'endValue': end}],
               'series': [{'type': 'scatter', 'name': name, 'data': [[value, index] for index, value in enumerate(x)]}],
               }).classes('w-96 h-48')


def framed(name: str, x_axis: dict, y_axis: dict, points: list, x_zoom: list, y_zoom: list, **series) -> None:
    """Zoomed on both axes. The first value of a point after x and y is its place in the data."""
    zooms = [{'type': 'inside', f'{axis}AxisIndex': 0, 'startValue': start, 'endValue': end}
             for axis, (start, end) in (('y', y_zoom), ('x', x_zoom))]
    ui.echart({'xAxis': x_axis, 'yAxis': y_axis, 'dataZoom': zooms, 'series': [
        {'type': 'line', 'name': f'{name} line', 'data': []},
        {'type': 'scatter', 'name': name, ':symbolSize': '(row) => row[2] + 5',
         'data': [[*point, index] for index, point in enumerate(points)], **series}]}).classes('w-96 h-48')


def boxed(name: str, x: list, y: list, x_range: list, y_range: list, **layout) -> None:
    """A box dragged on a Plotly scatter chart sets the range of both axes."""
    place = list(range(len(x)))
    ui.plotly({'data': [{'type': 'scatter', 'mode': 'markers', 'name': name, 'x': x, 'y': y, 'marker': {'size': place}}],
               'layout': {'xaxis': {'range': x_range}, 'yaxis': {'range': y_range, **layout}, 'height': 200},
               }).classes('w-96')


def plotly(name: str, x: list, window: list, **axis) -> None:
    ui.plotly({'data': [{'type': 'scatter', 'mode': 'markers', 'name': name, 'x': x, 'y': list(range(len(x)))}],
               'layout': {'xaxis': {'range': window, **axis}, 'height': 200}}).classes('w-96')


@ui.page('/')
def page() -> None:
    echart('E number', {}, NUMBERS, 9, 25)
    echart('E log', {'type': 'log'}, NUMBERS, 9, 25)
    echart('E time', {'type': 'time'}, TIMES, '2026-12-02', '2026-12-05')
    echart('E category', {'type': 'category', 'data': list('abcd')}, LETTERS, 1, 2)
    echart('E found', {'type': 'category'}, LETTERS, 1, 2)
    plotly('P number', NUMBERS, [9, 25])
    plotly('P log', NUMBERS, [0.9, 1.4], type='log')
    plotly('P time', ['2026-12-03T18:00:00', '2026-12-01T00:00:00', '2026-12-20T00:00:00', '2026-12-03T06:00:00'],
           ['2026-12-01', '2026-12-03 12:00'])
    plotly('P category', LETTERS, [0.5, 2.5], categoryorder='category ascending')
    pairs = [[10, 5], [50, 6], [20, 30], [21, 7], [15, 9], [33, 8], [12, 1]]
    framed('B both', {}, {}, pairs, [9, 25], [4, 9.5])
    framed('B time', {}, {'type': 'time'}, [[10 * i, time] for i, time in enumerate(TIMES)], [0, 35], ['2026-12-02', '2026-12-05'])
    framed('B flat', {}, {'type': 'category', 'data': list('abcd')}, [[i, name] for i, name in enumerate(LETTERS)], [2, 6], [1, 2])
    x, y = map(list, zip(*pairs, strict=True))
    boxed('Q both', x, y, [9, 25], [4, 9.5])
    boxed('Q log', x, y, [9, 25], [0.6, 0.98], type='log')
    boxed('Q category', NUMBERS, LETTERS[:7], [9, 35], [0.5, 2.5])
    glimpse.attach()


ui.run()
