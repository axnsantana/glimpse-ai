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
    glimpse.attach()


ui.run()
