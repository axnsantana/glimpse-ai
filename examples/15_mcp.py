"""glimpse[mcp]: let an agent such as Claude Code use this page, through MCP.

Run:    pip install "glimpse-ai[mcp]"
        python examples/15_mcp.py

attach(mcp=True) serves an MCP endpoint on the app's own server, at /_glimpse/mcp. An agent
connects to it and gets the same tools the panel's assistant gets: it reads the page, fetches
rows, filters the grid, and calls the actions you allow. Changes beyond the view still wait for
the person at the browser to click Allow.

This example has no assistant of its own (engine=None): the panel only connects agents and
shows what they do. Drop engine=None to keep the panel's own assistant as well.

Try this:

1. Open http://127.0.0.1:8080, open the panel, and press "Agent" in its header. Copy the
   Claude Code command, run it in a terminal, and start Claude Code.
2. Ask Claude Code "What is on my dashboard?". It calls get_page, and the panel lists it.
3. Ask "Filter the grid to EMEA orders over 500". The grid changes at once, and the panel
   offers Undo.
4. Ask "Flag SO-1003 for review". A card in the panel asks you first. Allow or decline it,
   and Claude Code is told which.
5. Press "Agent", then Disconnect. Claude Code's next call is refused.

storage_secret lets a pairing follow your browser across reloads and tabs. The agent works on
the tab you used last. Without a storage secret, each tab pairs on its own.
"""

from nicegui import ui

import glimpse

REGIONS = ['EMEA', 'Americas', 'APAC']


def make_orders() -> list[dict]:
    return [{'order': f'SO-{1000 + i}', 'region': REGIONS[i % 3], 'amount': 50 + (i * 37) % 850, 'flagged': ''}
            for i in range(60)]


@ui.page('/')
def dashboard() -> None:
    orders = make_orders()
    ui.label('Orders').classes('text-h6')
    grid = ui.aggrid({
        'columnDefs': [{'field': 'order', 'headerName': 'Order'},
                       {'field': 'region', 'headerName': 'Region', 'filter': 'agTextColumnFilter'},
                       {'field': 'amount', 'headerName': 'Amount', 'filter': 'agNumberColumnFilter'},
                       {'field': 'flagged', 'headerName': 'Flagged'}],
        'defaultColDef': {'flex': 1, 'minWidth': 100},
        'rowData': orders,
    }).classes('h-96')
    kept: dict = {}

    def restore_view() -> None:
        """Put back the filters and sort a redraw cleared. AG Grid fires gridReady once the new grid exists."""
        if kept:
            grid.run_grid_method('setFilterModel', kept.pop('filters'))
            grid.run_grid_method('applyColumnState', {'state': kept.pop('columns'), 'applyOrder': True})

    grid.on('gridReady', restore_view)

    @glimpse.action(label='Flag an order for review')
    async def flag_order(order: str, reason: str) -> str:
        """Flag one order for review by the finance team."""
        row = next((row for row in orders if row['order'] == order), None)
        if row is None:
            raise glimpse.ActionError(f'There is no order {order}.')
        # Changing the grid's options redraws it, which clears its filters and sort, so keep them for restore_view.
        try:
            kept.update(filters=await grid.run_grid_method('getFilterModel'),
                        columns=await grid.run_grid_method('getColumnState'))
        except TimeoutError:
            kept.clear()  # No browser answered, so there is no view to keep.
        row['flagged'] = reason
        grid.options['rowData'] = orders
        grid.update()
        return f'{order} is flagged.'

    glimpse.attach(engine=None, mcp=True, actions=[flag_order], view_actions=True, title='Agent activity')


ui.run(title='Glimpse MCP', storage_secret='change me: any long random string')
