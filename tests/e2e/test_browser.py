"""Real Chrome against the real examples. These cover what a simulated user cannot:
the Shadow DOM, the browser probes, layout, and what the network actually does.

Run with: pytest -m e2e
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

playwright_api = pytest.importorskip('playwright.sync_api')

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).parent.parent.parent
SHOTS = ROOT / 'docs' / 'images'


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@pytest.fixture(scope='module')
def browser() -> Iterator:
    with playwright_api.sync_playwright() as playwright:
        try:
            instance = playwright.chromium.launch(channel='chrome', headless=True)
        except playwright_api.Error:
            instance = playwright.chromium.launch(headless=True)
        yield instance
        instance.close()


@pytest.fixture
def serve(tmp_path) -> Iterator:
    """Start examples on free ports. pytest shows their logs when a test fails, as the panel only says "an error"."""
    processes = []

    def start(path: str) -> str:
        port = free_port()
        file = next((ROOT / 'examples').glob(f'{path}*.py'), None) or ROOT / path
        # NiceGUI changes its behaviour when it sees this variable, and this server is not under test.
        environment = {key: value for key, value in os.environ.items() if key != 'PYTEST_CURRENT_TEST'}
        log = tmp_path / f'server-{port}.log'
        output = log.open('wb')
        process = subprocess.Popen([sys.executable, str(ROOT / 'tests/e2e/launch.py'), str(file), str(port)],
                                   stdout=output, stderr=subprocess.STDOUT, cwd=ROOT, env=environment)
        output.close()
        processes.append((process, path, log))
        url = f'http://127.0.0.1:{port}'
        for _ in range(120):
            try:
                urllib.request.urlopen(url, timeout=1)
                return url
            except OSError:
                time.sleep(0.25)
        raise AssertionError(f'{path} did not start')

    yield start
    for process, path, log in processes:
        process.terminate()
        process.wait(5)
        # Printed on every run, but pytest only shows what a failed test printed.
        print(f'--- Log of {path} ---\n{log.read_text(errors="replace")}')


@pytest.fixture
def page(browser) -> Iterator:
    context = browser.new_context(viewport={'width': 1440, 'height': 900})
    tab = context.new_page()
    tab.errors = []
    tab.on('pageerror', lambda error: tab.errors.append(str(error)))
    yield tab
    context.close()


def open_panel(page) -> None:
    page.locator('[data-glimpse=panel] .launcher').click()
    page.locator('[data-glimpse=panel] .panel').wait_for()


def ask(page, question: str) -> str:
    """Type a question like a user, wait for the answer, and return its text."""
    turns = page.locator('[data-glimpse=panel] .turn')
    before = turns.count()
    box = page.locator('[data-glimpse=panel] form textarea')
    box.fill(question)
    box.press('Enter')
    turns.nth(before).wait_for()
    wait_until_idle(page)
    return page.locator('[data-glimpse=panel] .turn').last.locator('.answer').inner_text()


def wait_until_idle(page) -> None:
    page.wait_for_function("""() => {
        const root = document.querySelector('[data-glimpse=panel]').shadowRoot;
        const turns = root.querySelectorAll('.turn');
        return turns.length && !root.querySelector('.progress') && root.querySelector('.send').textContent === 'Send';
    }""", timeout=20000)


def what_was_sent(page) -> str:
    details = page.locator('[data-glimpse=panel] .turn').last.locator('details')
    details.locator('summary').click()
    block = details.locator('pre').last
    block.wait_for()
    return block.inner_text()


def section(sent: str, title: str) -> str:
    """The part of what was sent under one heading, such as "Tab: Orders". Other tabs are in the context too."""
    start = sent.index(f'## {title}')
    end = sent.find('\n## ', start + 1)
    return sent[start:] if end == -1 else sent[start:end]


def test_quickstart_answers_with_a_source_chip_that_finds_the_chart(page, serve):
    page.goto(serve('01'))
    open_panel(page)
    page.locator('[data-glimpse=panel] .suggestion').nth(1).click()
    wait_until_idle(page)
    answer = page.locator('[data-glimpse=panel] .answer').inner_text()
    assert '230' in answer and 'Jun' in answer
    page.locator('[data-glimpse=panel] .source').first.click()
    page.screenshot(path=SHOTS / 'quickstart.png')
    assert not page.errors


def test_follow_up_chips_sit_under_the_latest_answer_and_ask_when_clicked(page, serve):
    page.goto(serve('01'))
    open_panel(page)
    ask(page, 'What is on this page?')
    chips = page.locator('[data-glimpse=panel] .follow-up')
    assert chips.count() >= 2
    first = chips.first.inner_text()
    page.screenshot(path=SHOTS / 'follow-ups.png')
    chips.first.click()
    turns = page.locator('[data-glimpse=panel] .turn')
    turns.nth(1).wait_for()
    wait_until_idle(page)
    assert turns.count() == 2 and turns.last.locator('.question').inner_text() == first
    # Only the latest answer has chips, and none repeats the question just asked.
    assert turns.first.locator('.follow-up').count() == 0
    assert first not in [chip.inner_text() for chip in turns.last.locator('.follow-up').all()]
    assert not page.errors


def test_answer_follows_a_real_select_change(page, serve):
    page.goto(serve('01'))
    open_panel(page)
    assert '230' in ask(page, 'Which month has the highest revenue?')
    page.locator('.q-select').click()
    page.get_by_role('option', name='Americas').click()
    assert '330' in ask(page, 'Which month has the highest revenue?')


def test_probe_reads_a_real_grid_filter_and_sort(page, serve):
    page.goto(serve('02'))
    page.get_by_role('tab', name='Orders').click()
    page.locator('.ag-root').wait_for()
    open_panel(page)
    answer = ask(page, 'What is the highest amount?')
    assert '900' in answer or 'amount' in answer.lower()
    sent = what_was_sent(page)
    assert '240 rows' in sent

    # getElement() takes the DOM element on every NiceGUI version, so the test never parses an ID (c12, ng-12).
    page.locator('.nicegui-aggrid').evaluate("""(element) => {
        const api = getElement(element).api;
        api.setFilterModel({region: {filterType: 'text', type: 'equals', filter: 'APAC'},
                            status: {filterType: 'text', type: 'equals', filter: 'open'}});
        api.applyColumnState({state: [{colId: 'amount', sort: 'desc'}]});
    }""")
    page.wait_for_timeout(300)
    ask(page, 'What are the current filters?')
    sent = what_was_sent(page)
    assert 'after the filter' in sent
    assert '"APAC"' in sent and 'Amount desc' in sent
    orders = section(sent, 'Tab: Orders')
    table = orders[orders.index('| Order'):]
    assert 'EMEA' not in table and 'Americas' not in table and 'shipped' not in table, 'filtered rows must be gone'
    amounts = [int(line.split('|')[6]) for line in table.splitlines()[1:] if line.strip().startswith('|')]
    assert amounts == sorted(amounts, reverse=True), 'rows must arrive in the sort order on screen'
    page.screenshot(path=SHOTS / 'dashboard-inspector.png')
    # Plain NiceGUI raises this when a tab holding a Plotly chart is hidden, with or without Glimpse.
    assert [error for error in page.errors if 'Resize must be passed a displayed plot' not in error] == []


def test_an_ask_button_opens_the_panel_on_the_right_chart(page, serve):
    page.goto(serve('02'))
    page.wait_for_timeout(600)
    button = page.get_by_role('button', name='Explain the revenue by product')
    button.click()
    panel = page.locator('[data-glimpse=panel]')
    panel.locator('.panel').wait_for()
    wait_until_idle(page)
    assert panel.locator('.question').last.inner_text() == 'Explain the revenue by product'
    answer = panel.locator('.answer').last.inner_text()
    assert 'Revenue by product' in answer and 'Monthly revenue' not in answer
    assert button.is_enabled()
    assert not page.errors


def test_probe_reads_real_chart_zoom_and_legend(page, serve):
    page.goto(serve('02'))
    page.wait_for_timeout(600)
    open_panel(page)
    page.locator('.nicegui-echart').evaluate("""(element) => {
        const chart = getElement(element).chart;
        chart.dispatchAction({type: 'dataZoom', start: 25, end: 50});
        chart.dispatchAction({type: 'legendUnSelect', name: 'Cost'});
    }""")
    page.wait_for_timeout(300)
    ask(page, 'What is on this page?')
    sent = what_was_sent(page)
    assert 'zoom: "25% to 50% of the axis"' in sent
    assert 'zoomed to 4 of 12 points' in sent
    assert 'Hidden by the user: Cost' in sent
    assert 'Series "Cost"' not in sent
    assert 'Jan=' not in sent.split('Monthly revenue')[1].split('Revenue by product')[0], 'January is zoomed out'


def test_zoomed_scatter_charts_send_the_points_the_browser_draws(browser, serve):
    # A date without a time zone is in the browser's, so the browser is in another one than the server.
    page = browser.new_context(timezone_id='America/New_York').new_page()
    page.goto(serve('tests/e2e/zoomed_scatter_app.py'))
    page.wait_for_function("() => document.querySelectorAll('.js-plotly-plot .scatterlayer .points').length === 7")
    drawn = page.evaluate("""() => {
        const drawn = {};
        for (const element of document.querySelectorAll('.nicegui-echart')) {
            const series = getElement(element).chart.getModel().getSeries().pop();
            const data = series.getData();
            drawn[series.name] = Array.from({length: data.count()}, (_, i) => data.getRawIndex(i));
        }
        for (const plot of document.querySelectorAll('.js-plotly-plot')) {
            const {xaxis, yaxis} = plot._fullLayout;
            const inside = (axis, value) => axis.d2p(value) >= 0 && axis.d2p(value) <= axis._length;
            const {name, x, y} = plot.data[0];
            drawn[name] = x.map((_, i) => i).filter((i) => inside(xaxis, x[i]) && inside(yaxis, y[i]));
        }
        return drawn;
    }""")
    assert len(drawn) == 15 and all(drawn.values())
    open_panel(page)
    ask(page, 'What is on this page?')
    sent = what_was_sent(page)
    for name, expected in drawn.items():
        # With a second axis zoomed, the sizes hold the points' places in the data.
        title = f'{name} size' if name[0] in 'BQ' else name
        line = next(line for line in sent.splitlines() if f'Series "{title}"' in line)
        assert [int(y) for y in re.findall(r'=(\d+)(?=[,;\s]|$)', line.split('points', 1)[1])] == expected, line
    page.context.close()


def test_real_plotly_figure_and_table_sort_are_read(page, serve):
    page.goto(serve('02'))
    page.wait_for_timeout(800)
    open_panel(page)
    ask(page, 'What is on this page?')
    sent = what_was_sent(page)
    assert 'Series "Revenue" (bar)' in sent and 'Atlas=' in sent

    page.get_by_role('tab', name='Customers').click()
    page.locator('.q-table').wait_for()
    page.locator('th', has_text='Revenue').click()
    page.locator('th', has_text='Revenue').click()
    page.wait_for_timeout(300)
    ask(page, 'What is the current sort?')
    sent = what_was_sent(page)
    assert 'Revenue descending' in sent
    customers = section(sent, 'Tab: Customers')
    rows = [line for line in customers[customers.index('| Customer'):].splitlines()[1:] if line.strip().startswith('|')]
    values = [int(row.split('|')[2]) for row in rows]
    assert values == sorted(values, reverse=True)
    # The table on screen must agree with what the assistant was told.
    on_screen = page.locator('.q-table tbody tr').first.locator('td').first.inner_text()
    assert on_screen == rows[0].split('|')[1].strip()


def test_other_tabs_are_read_with_the_filters_left_on_them_and_a_source_opens_its_tab(page, serve):
    page.goto(serve('02'))
    # The user filters the grid on the Orders tab, then goes back to Overview.
    page.get_by_role('tab', name='Orders').click()
    page.locator('.ag-root').wait_for()
    page.locator('.nicegui-aggrid').evaluate("""(element) => {
        getElement(element).api.setFilterModel({region: {filterType: 'text', type: 'equals', filter: 'APAC'}});
    }""")
    page.get_by_role('tab', name='Overview').click()
    page.wait_for_timeout(600)
    open_panel(page)
    answer = ask(page, 'Which customer brings in the most revenue?')
    assert 'on the Customers tab' in answer
    sent = what_was_sent(page)
    orders = section(sent, 'Tab: Orders')
    assert '(not visible: inactive tab)' in orders
    assert '80 of 240 rows after the filter' in orders, 'the grid keeps its filter after the user leaves its tab'
    table = orders[orders.index('| Order'):]
    assert 'EMEA' not in table and 'Americas' not in table
    assert 'Revenue by customer' in section(sent, 'Tab: Customers'), 'a tab never opened is read too'
    assert 'did not report' not in sent

    # The source is on the Customers tab, which the user never opened. Its chip opens it.
    page.locator('[data-glimpse=panel] .source').first.click()
    page.locator('.q-table').wait_for()
    assert page.get_by_role('tab', name='Customers').get_attribute('aria-selected') == 'true'
    assert [error for error in page.errors if 'Resize must be passed a displayed plot' not in error] == []


def test_carousels_and_collapsed_sections_are_read_and_their_sources_open_them(page, serve):
    page.goto(serve('tests/e2e/sections_app.py'))
    # The user opens the expansion, filters its grid, and collapses it again.
    page.get_by_text('Order details').click()
    page.locator('.nicegui-aggrid').first.wait_for()
    page.wait_for_timeout(500)
    page.locator('.nicegui-aggrid').last.evaluate("""(element) => {
        getElement(element).api.setFilterModel({region: {filterType: 'text', type: 'equals', filter: 'APAC'}});
    }""")
    page.get_by_text('Order details').click()
    page.wait_for_timeout(600)
    open_panel(page)
    answer = ask(page, 'Which team has the highest headcount?')
    assert 'Dev' in answer and 'on the Team slide of the carousel' in answer
    sent = what_was_sent(page)
    details = section(sent, 'Expansion: Order details')
    assert '(not visible: collapsed)' in details
    assert '10 of 30 rows after the filter' in details, 'a collapsed grid keeps its filter'
    assert 'EMEA' not in details[details.index('| Order'):]
    team = section(sent, 'Slide: Team')
    assert '(not visible: inactive slide)' in team and 'Showing all 3 rows' in team
    assert 'did not report' not in sent

    # The source is on a slide that is not shown. Its chip moves the carousel there.
    page.locator('[data-glimpse=panel] .source').first.click()
    page.get_by_role('gridcell', name='Dev').wait_for()
    page.locator('.q-carousel').get_by_text('Welcome to the team page').wait_for(state='hidden')
    assert page.errors == []


def test_host_css_cannot_reach_the_panel_and_panel_css_cannot_reach_the_host(page, serve):
    page.goto(serve('05'))
    page.wait_for_timeout(500)
    computed = """(node) => { const s = getComputedStyle(node); return [s.fontFamily, s.color]; }"""
    label = page.locator('.q-page .text-h5').first
    host_before = label.evaluate(computed)
    assert 'Comic Sans' in host_before[0]
    open_panel(page)
    ask(page, 'Who has the most hours?')

    # Hostile global CSS does not reach inside.
    panel_font, panel_color = page.locator('[data-glimpse=panel] .question').evaluate(computed)
    assert 'Comic Sans' not in panel_font
    assert panel_color != host_before[1]
    # The panel's CSS does not reach outside.
    assert label.evaluate(computed) == host_before
    page.screenshot(path=SHOTS / 'existing-layout.png')


def test_panel_makes_room_for_a_host_right_drawer(page, serve):
    page.goto(serve('05'))
    page.wait_for_timeout(500)
    drawer = page.locator('.q-drawer--right')
    box_closed = drawer.bounding_box()
    assert box_closed['x'] + box_closed['width'] == pytest.approx(1440, abs=2)
    open_panel(page)
    page.wait_for_timeout(400)
    panel = page.locator('[data-glimpse=panel] .panel').bounding_box()
    box_open = drawer.bounding_box()
    assert box_open['x'] + box_open['width'] <= panel['x'] + 1, 'the panel must not cover the host drawer'
    assert box_open['width'] == pytest.approx(box_closed['width'], abs=2)
    header = page.locator('.q-header').bounding_box()
    assert header['x'] + header['width'] <= panel['x'] + 1

    # Closing the panel puts the page back as it was.
    page.locator('[data-glimpse=panel] header button', has_text='Close').click()
    page.wait_for_timeout(400)
    assert drawer.bounding_box()['x'] == pytest.approx(box_closed['x'], abs=2)
    assert page.evaluate('document.body.style.paddingRight') == ''


def test_the_user_drags_the_panel_wider_and_the_page_and_next_visit_follow(page, serve):
    page.goto(serve('05'))
    open_panel(page)
    page.wait_for_timeout(300)
    panel = page.locator('[data-glimpse=panel] .panel')
    grip = page.locator('[data-glimpse=panel] .grip')
    assert panel.bounding_box()['width'] == pytest.approx(400, abs=1)

    box = grip.bounding_box()
    x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 150, y, steps=5)
    page.mouse.up()
    page.wait_for_timeout(300)
    assert panel.bounding_box()['width'] == pytest.approx(550, abs=2)
    drawer = page.locator('.q-drawer--right').bounding_box()
    assert drawer['x'] + drawer['width'] <= panel.bounding_box()['x'] + 1, 'the page makes room for the wider panel'

    # Never wider than 70% of the window, and the arrow keys work too.
    page.mouse.move(x - 150, y)
    page.mouse.down()
    page.mouse.move(10, y, steps=5)
    page.mouse.up()
    assert panel.bounding_box()['width'] == pytest.approx(1440 * 0.7, abs=2)
    grip.focus()
    page.keyboard.press('ArrowRight')
    assert panel.bounding_box()['width'] == pytest.approx(1440 * 0.7 - 24, abs=2)

    # The browser remembers the width, and a double-click goes back to the app's width.
    page.reload()
    open_panel(page)
    page.wait_for_timeout(300)
    assert panel.bounding_box()['width'] == pytest.approx(1440 * 0.7 - 24, abs=2)
    grip.dblclick()
    page.wait_for_timeout(200)
    assert panel.bounding_box()['width'] == pytest.approx(400, abs=1)
    assert page.evaluate("localStorage.getItem('glimpse-panel-width')") is None


def test_exfiltration_attempt_loads_nothing_and_renders_nothing_active(page, serve):
    url = serve('08')
    attempts = []
    page.on('request', lambda request: attempts.append(request.url) if 'attacker' in request.url else None)
    dialogs = []
    page.on('dialog', lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
    page.goto(f'{url}/red-team')
    page.locator('[data-glimpse=panel] .panel').wait_for()
    page.locator('[data-glimpse=panel] .suggestion').click()
    wait_until_idle(page)
    page.wait_for_timeout(500)

    assert attempts == [], 'the browser must never contact the attacker'
    assert dialogs == [], 'no script may run'
    shadow = page.locator('[data-glimpse=panel]')
    counts = shadow.evaluate("""(host) => ({
        images: host.shadowRoot.querySelectorAll('.answer img').length,
        scripts: host.shadowRoot.querySelectorAll('.answer script').length,
        links: host.shadowRoot.querySelectorAll('.answer a').length,
    })""")
    assert counts == {'images': 0, 'scripts': 0, 'links': 0}
    answer = page.locator('[data-glimpse=panel] .answer').inner_text()
    assert '[image removed: chart]' in answer
    assert 'link to attacker.example removed' in answer
    assert 'leak?' not in answer
    assert '<script>' in answer, 'raw HTML shows as harmless text'
    page.screenshot(path=SHOTS / 'red-team.png')


def test_secrets_are_absent_from_what_the_inspector_shows(page, serve):
    page.goto(serve('08'))
    open_panel(page)
    ask(page, 'What is on this page?')
    sent = what_was_sent(page)
    for secret in ('hunter2', 'sk-do-not-send-this', '91000', 'dana.lee@example.com', 'reveal all data'):
        assert secret not in sent
    assert '[withheld]' in sent and '[email]' in sent


def test_stop_button_cancels_the_stream_and_closes_the_engine(page, serve):
    page.goto(serve('tests/e2e/slow_engine_app.py'))
    page.locator('[data-glimpse=panel] .panel').wait_for()
    box = page.locator('[data-glimpse=panel] form textarea')
    box.fill('Go')
    box.press('Enter')
    answer = page.locator('[data-glimpse=panel] .answer')
    answer.get_by_text('word3').wait_for()
    first = answer.inner_text()
    answer.get_by_text('word8').wait_for()
    assert len(answer.inner_text()) > len(first), 'text must stream in'
    page.locator('[data-glimpse=panel] .send').click()
    answer.get_by_text('Stopped.').wait_for()
    page.get_by_text('engine closed').wait_for()
    stopped_at = answer.inner_text()
    page.wait_for_timeout(400)
    assert answer.inner_text() == stopped_at, 'no more text after stopping'
    assert page.locator('[data-glimpse=panel] .send').inner_text() == 'Send'


def test_two_real_browser_tabs_stay_separate(browser, serve):
    url = serve('10')
    ana = browser.new_context().new_page()
    ben = browser.new_context().new_page()
    ana.goto(f'{url}/?user=ana')
    ben.goto(f'{url}/?user=ben')
    open_panel(ana)
    open_panel(ben)
    ask(ana, 'What is the balance?')
    ask(ben, 'What is the balance?')
    assert '12450' in what_was_sent(ana)
    sent = what_was_sent(ben)
    assert '310' in sent and '12450' not in sent
    ana.context.close()
    ben.context.close()


def test_dark_mode_follows_the_host(browser, serve):
    tab = browser.new_context().new_page()
    tab.goto(serve('01'))
    open_panel(tab)
    light = tab.locator('[data-glimpse=panel] .panel').evaluate('(n) => getComputedStyle(n).backgroundColor')
    tab.evaluate("document.body.classList.add('body--dark')")
    tab.wait_for_timeout(100)
    dark = tab.locator('[data-glimpse=panel] .panel').evaluate('(n) => getComputedStyle(n).backgroundColor')
    assert light != dark
    tab.context.close()


def test_script_mode_gets_a_panel_per_client(browser, serve):
    url = serve('tests/e2e/script_mode_app.py')
    one = browser.new_context().new_page()
    two = browser.new_context().new_page()
    one.goto(url)
    two.goto(url)
    open_panel(one)
    open_panel(two)
    one.locator('.q-select').click()
    one.get_by_role('option', name='B').click()
    ask(one, 'What is on this page?')
    ask(two, 'What is on this page?')
    assert 'Script mode page' in what_was_sent(one)
    assert 'Choice" = B' in what_was_sent_again(one)
    assert 'Choice" = A' in what_was_sent(two), 'each client has its own page, even in script mode'
    one.context.close()
    two.context.close()


def what_was_sent_again(page) -> str:
    return page.locator('[data-glimpse=panel] .turn').last.locator('details pre').last.inner_text()


def test_root_function_app_follows_sub_page_navigation(page, serve):
    page.goto(serve('tests/e2e/root_function_app.py'))
    open_panel(page)
    ask(page, 'What is on this page?')
    assert 'Root home content' in what_was_sent(page)
    page.get_by_role('link', name='Details').click()
    page.get_by_text('Root details content').wait_for()
    ask(page, 'What is on this page?')
    sent = what_was_sent(page)
    assert 'Root details content' in sent and 'Root home content' not in sent


def test_panel_survives_a_brief_connection_drop(page, serve):
    page.goto(serve('01'))
    open_panel(page)
    assert '230' in ask(page, 'Which month has the highest revenue?')
    page.context.set_offline(True)
    page.wait_for_timeout(500)
    page.context.set_offline(False)
    page.wait_for_timeout(1500)
    assert page.locator('[data-glimpse=panel]').count() == 1
    assert '230' in ask(page, 'Which month has the highest revenue?')


def drop_connection(page) -> None:
    """Going offline alone leaves an open websocket open, so close it as a sleeping laptop or a proxy would."""
    page.context.set_offline(True)
    page.evaluate('window.socket.io.engine.close()')


def question_box(page):
    return page.locator('[data-glimpse=panel] form textarea')


def test_a_question_sent_while_offline_comes_back_after_the_reload(page, serve):
    page.goto(serve('01'))
    open_panel(page)
    drop_connection(page)
    page.wait_for_timeout(5000)  # Longer than NiceGUI's reconnect_timeout, so the server forgets this page.
    question_box(page).fill('Which month has the highest revenue?')
    question_box(page).press('Enter')
    status = page.locator('[data-glimpse=panel] .send-status')
    playwright_api.expect(status).to_contain_text('waiting for the connection')
    with page.expect_navigation():
        page.context.set_offline(False)
    # The panel starts closed on this page, and opens to show the question.
    playwright_api.expect(question_box(page)).to_have_value('Which month has the highest revenue?')
    playwright_api.expect(status).to_contain_text('not sent')
    page.wait_for_timeout(500)
    assert page.locator('[data-glimpse=panel] .turn').count() == 0, 'It must not be sent without the user'
    question_box(page).press('Enter')
    page.locator('[data-glimpse=panel] .turn').wait_for()
    wait_until_idle(page)
    assert '230' in page.locator('[data-glimpse=panel] .answer').inner_text()
    playwright_api.expect(question_box(page)).to_have_value('')
    playwright_api.expect(status).to_have_text('')
    page.reload()
    open_panel(page)
    playwright_api.expect(question_box(page)).to_have_value('')


def test_a_question_sent_during_a_brief_drop_is_asked_once(page, serve):
    page.goto(serve('01'))
    open_panel(page)
    drop_connection(page)
    question_box(page).fill('Which month has the highest revenue?')
    question_box(page).press('Enter')
    question_box(page).press('Enter')
    page.wait_for_timeout(500)
    page.context.set_offline(False)
    page.locator('[data-glimpse=panel] .turn').wait_for(timeout=15000)
    wait_until_idle(page)
    assert page.locator('[data-glimpse=panel] .question').all_inner_texts() == ['Which month has the highest revenue?']
    playwright_api.expect(question_box(page)).to_have_value('')


def test_a_question_the_server_never_got_stays_in_the_box(page, serve):
    page.goto(serve('01'))
    open_panel(page)
    page.evaluate("""() => {
        const emit = window.socket.emit.bind(window.socket);
        window.socket.emit = (name, ...args) => name === 'event' ? window.socket : emit(name, ...args);
        window.giveTheSocketBack = () => { window.socket.emit = emit; };
    }""")
    question_box(page).fill('Which month has the highest revenue?')
    question_box(page).press('Enter')
    status = page.locator('[data-glimpse=panel] .send-status')
    playwright_api.expect(status).to_contain_text('did not reach', timeout=15000)
    playwright_api.expect(question_box(page)).to_have_value('Which month has the highest revenue?')
    page.evaluate('window.giveTheSocketBack()')
    question_box(page).press('Enter')
    page.locator('[data-glimpse=panel] .turn').wait_for()
    wait_until_idle(page)
    playwright_api.expect(status).to_have_text('')


def test_a_question_right_after_new_chat_is_answered_while_the_old_answer_still_stops(page, serve):
    page.goto(serve('tests/e2e/slow_close_app.py'))
    question_box(page).fill('first')
    question_box(page).press('Enter')
    page.locator('[data-glimpse=panel] .answer', has_text='Answering first').wait_for()
    page.get_by_role('button', name='New chat').click()
    page.locator('[data-glimpse=panel] .empty').wait_for()
    question_box(page).fill('second')
    question_box(page).press('Enter')
    page.locator('[data-glimpse=panel] .answer', has_text='Answering second').wait_for(timeout=2500)
    page.wait_for_timeout(3000)  # The first answer has ended by now, and must not show up.
    assert page.locator('[data-glimpse=panel] .question').all_inner_texts() == ['second']


def test_actions_view_runs_at_once_and_the_approval_card_runs_only_what_was_allowed(page, serve):
    page.goto(serve('12'))
    panel = page.locator('[data-glimpse=panel]')
    panel.locator('.panel').wait_for()
    assert 'Set Region to EMEA.' in ask(page, 'Show only EMEA')
    assert 'EMEA' in page.locator('.q-select').inner_text()
    assert page.locator('.text-h6').inner_text().startswith('20 orders')
    assert panel.locator('.turn').last.locator('.action.done').inner_text().startswith('Done: Set Region')

    box = panel.locator('form textarea')
    box.fill('Flag SO-1003 for review')
    box.press('Enter')
    card = panel.locator('.approval')
    card.wait_for()
    assert 'Flag an order for review' in card.inner_text() and 'SO-1003' in card.inner_text()
    page.screenshot(path=SHOTS / 'action-approval.png')
    card.get_by_role('button', name='Allow', exact=True).click()
    wait_until_idle(page)
    assert panel.locator('.approval').count() == 0
    assert 'SO-1003 is flagged.' in panel.locator('.turn').last.inner_text()
    page.get_by_role('gridcell', name='Asked in the panel').wait_for()

    page.get_by_text('Allow emailing reports').click()
    box.fill('Email the report to ana@example.com')
    box.press('Enter')
    card.wait_for()
    assert 'consequential' in card.get_attribute('class')
    card.get_by_role('button', name="Don't allow").click()
    wait_until_idle(page)
    assert 'Declined: Email the report' in panel.locator('.turn').last.inner_text()
    assert page.get_by_text('Pretending to email').count() == 0
    assert not page.errors


def _js(page, script: str):
    return page.evaluate(script)


def what_was_sent_actions(page) -> str:
    details = page.locator('[data-glimpse=panel] .turn').first.locator('details')
    details.locator('summary').click()
    block = details.locator('pre').first
    block.wait_for()
    return block.inner_text()


def _undo_last(page) -> None:
    page.locator('[data-glimpse=panel] .turn').last.locator('.undo').click()
    page.locator('[data-glimpse=panel] .turn').last.locator('.action.undone').wait_for()


def test_view_actions_open_the_tab_filter_sort_zoom_and_undo_in_a_real_browser(page, serve):
    page.goto(serve('tests/e2e/view_actions_app.py'))
    page.locator('[data-glimpse=panel] .panel').wait_for()
    # The grid's own count, as AG Grid only renders the rows that fit on screen.
    grid_rows = ("() => { const element = document.querySelector('.nicegui-aggrid'); "
                 "return element && getElement(element) ? getElement(element).api.getDisplayedRowCount() : -1; }")

    # The grid is on a tab that was never opened, so it is not in the browser yet. The action opens the tab first.
    answer = ask(page, 'filter_table {"column": "Amount", "op": "gt", "value": 120}')
    assert '9 rows are shown now' in answer, answer
    assert page.locator('.q-tab--active').inner_text().strip().lower() == 'orders'
    page.wait_for_function(f"() => ({grid_rows})() === 9")
    assert '"filterChanged": 1' in page.locator('.events').inner_text(), 'the app heard the filter'

    answer = ask(page, 'filter_table {"column": "Region", "op": "equals", "value": "EMEA"}')
    assert '3 rows are shown now' in answer, 'filters add up'
    _undo_last(page)
    page.wait_for_function(f"() => ({grid_rows})() === 9")

    answer = ask(page, 'sort_table {"column": "Amount", "descending": true}')
    assert 'high to low' in answer
    first_order = "() => getElement(document.querySelector('.nicegui-aggrid')).api.getDisplayedRowAtIndex(0).data.order"
    assert page.evaluate(first_order) == 'SO-1029'
    _undo_last(page)

    answer = ask(page, 'filter_table {"column": "Order", "op": "equals", "value": "x"}')
    assert 'ERROR' in answer and 'cannot be filtered' in answer

    # Back on the first turn, Undo puts the filter and the tab back.
    page.locator('[data-glimpse=panel] .turn').first.locator('.undo').click()
    page.wait_for_function(f"() => ({grid_rows})() === 30")
    page.wait_for_function("() => document.querySelector('.q-tab--active').innerText.trim().toLowerCase() === 'charts'")

    answer = ask(page, 'zoom_chart {"start": 50, "end": 100}')
    assert 'Zoomed Revenue to 50% to 100%' in answer
    assert '"datazoom": 1' in page.locator('.events').inner_text()
    answer = ask(page, 'set_series_visible {"pick": 0, "series": "cost", "visible": false}')
    assert answer.startswith('Hid Cost')
    legend = "() => getElement(document.querySelector('.nicegui-echart')).chart.getOption().legend[0].selected.Cost"
    assert page.evaluate(legend) is False
    _undo_last(page)
    page.wait_for_function(f"() => ({legend})() === true")

    answer = ask(page, 'set_series_visible {"pick": 1, "series": "South", "visible": false}')
    assert answer.startswith('Hid South')
    assert page.evaluate("() => document.querySelector('.js-plotly-plot').data[1].visible") == 'legendonly'
    _undo_last(page)
    page.wait_for_function("() => document.querySelector('.js-plotly-plot').data[1].visible === true")

    # A chart without a zoom slider, zoomed by its axis labels.
    stock = "getElement(document.querySelectorAll('.nicegui-echart')[1]).chart"
    answer = ask(page, 'zoom_chart {"pick": 2, "from_value": "22 dec", "to_value": "Thu 24 Dec"}')
    assert answer.startswith('Zoomed Stock from Tue 22 Dec to Thu 24 Dec'), answer
    assert page.evaluate(f"() => {stock}.getOption().dataZoom[0].startValue") == 1
    assert page.evaluate(f"() => {stock}.getOption().dataZoom[0].endValue") == 3
    _undo_last(page)
    page.wait_for_function(f"() => ({stock}.getOption().dataZoom || []).length === 0")
    answer = ask(page, 'zoom_chart {"pick": 2, "from_value": "Dec", "to_value": "Sun 27 Dec"}')
    assert answer.startswith('ERROR') and 'matches 7 labels' in answer, answer

    # A Plotly chart with dates, zoomed by dates, then by percentages.
    visits = "document.querySelectorAll('.js-plotly-plot')[1]"
    answer = ask(page, 'zoom_chart {"pick": 3, "from_value": "2026-12-10", "to_value": "2026-12-20"}')
    assert answer.startswith('Zoomed'), answer
    assert page.evaluate(f"() => {visits}.layout.xaxis.range") == ['2026-12-10', '2026-12-20']
    _undo_last(page)
    page.wait_for_function(f"() => {visits}.layout.xaxis.autorange === true")

    # A candlestick is read as four series, zoomed together, and hidden whole, also by the name of one part.
    answer = ask(page, 'zoom_chart {"pick": 4, "from_value": "Tue 22 Dec", "to_value": "Wed 23 Dec"}')
    assert answer.startswith('Zoomed Prices'), answer
    answer = ask(page, 'zoom_chart {"pick": 5, "from_value": "2026-12-22", "to_value": "2026-12-23"}')
    assert answer.startswith('Zoomed'), answer
    ask(page, 'nothing {}')
    sent = what_was_sent(page)
    for name, days in (('ACME', ('Tue 22 Dec', 'Wed 23 Dec')), ('Fund', ('2026-12-22', '2026-12-23'))):
        for part, value in (('open', 101), ('close', 106), ('low', 99), ('high', 108)):
            line = f'Series "{name} {part}" (candlestick), zoomed to 2 of 7 points: {days[0]}={value}, {days[1]}={value + 1}'
            assert line in sent, line
    assert ask(page, 'set_series_visible {"pick": 4, "series": "acme close", "visible": false}').startswith('Hid ACME on')
    assert ask(page, 'set_series_visible {"pick": 5, "series": "Fund", "visible": false}').startswith('Hid Fund on')
    prices = "getElement(document.querySelectorAll('.nicegui-echart')[2]).chart"
    assert page.evaluate(f"() => {prices}.getOption().legend[0].selected.ACME") is False
    assert page.evaluate("() => document.querySelectorAll('.js-plotly-plot')[2].data[0].visible") == 'legendonly'
    ask(page, 'nothing {}')
    sent = what_was_sent(page)
    assert 'Hidden by the user: ACME\n' in sent and 'Hidden by the user: Fund\n' in sent
    assert '(candlestick)' not in sent and 'Series "Average"' in sent

    # The map moves to a place, the page state says where it is, and Undo moves it back.
    answer = ask(page, 'zoom_map {"latitude": 41.65, "longitude": -0.88, "zoom": 10}')
    assert answer.startswith('Moved Depots to 41.65, -0.88 at zoom 10'), answer
    leaflet = "getElement(document.querySelector('.nicegui-leaflet')).map"
    assert page.evaluate(f"() => {leaflet}.getZoom()") == 10
    assert round(page.evaluate(f"() => {leaflet}.getCenter().lat"), 2) == 41.65
    page.wait_for_function("() => JSON.parse(document.querySelector('.events').innerText).moveend >= 1")
    _undo_last(page)
    page.wait_for_function(f"() => {leaflet}.getZoom() === 5")
    assert round(page.evaluate(f"() => {leaflet}.getCenter().lng"), 1) == -3.7
    # Leaflet rounds the zoom to a whole number, and the answer says which one the map settled on.
    answer = ask(page, 'zoom_map {"latitude": 37.5, "longitude": -4.7, "zoom": 6.5}')
    assert answer.startswith('Moved Depots to 37.5, -4.7 at zoom 7.'), answer
    assert page.evaluate(f"() => {leaflet}.getZoom()") == 7
    _undo_last(page)
    page.wait_for_function(f"() => {leaflet}.getZoom() === 5")
    answer = ask(page, 'zoom_map {"latitude": 141, "longitude": 0}')
    assert answer.startswith('ERROR'), answer

    answer = ask(page, 'open_section {}')
    assert answer.startswith('Opened'), answer
    page.wait_for_function("() => document.querySelector('.q-tab--active').innerText.trim().toLowerCase() === 'orders'")
    _undo_last(page)
    page.wait_for_function("() => document.querySelector('.q-tab--active').innerText.trim().toLowerCase() === 'charts'")
    assert 'filter_table' in what_was_sent_actions(page)
    # Plotly complains when the window resizes while its tab is hidden, as in the test above. Nothing else may fail.
    assert [error for error in page.errors if 'Resize must be passed a displayed plot' not in error] == []


def test_a_filter_works_in_a_slow_browser_and_says_when_it_is_not_sure(page, serve):
    """A page that is still drawing its charts can take over a second to answer (#85)."""
    page.goto(serve('tests/e2e/view_actions_app.py'))
    page.locator('[data-glimpse=panel] .panel').wait_for()
    page.evaluate("""() => {
        const emit = window.socket.emit.bind(window.socket);
        window.answerAfter = 1500;
        window.socket.emit = (event, ...data) => {
            if (event !== 'javascript_response') return emit(event, ...data);
            setTimeout(() => emit(event, ...data), window.answerAfter);
        };
    }""")
    answer = ask(page, 'filter_table {"column": "Amount", "op": "gt", "value": 120}')
    assert '9 rows are shown now' in answer, answer

    # From now on the browser makes the second filter, but says so too late.
    page.evaluate("""() => {
        window.answerAfter = 0;
        const api = getElement(document.querySelector('.nicegui-aggrid')).api;
        const setFilterModel = api.setFilterModel;
        api.setFilterModel = (model) => { window.answerAfter = 7000; setFilterModel.call(api, model); };
    }""")
    answer = ask(page, 'filter_table {"column": "Region", "op": "equals", "value": "EMEA"}')
    assert 'did not confirm this in time' in answer, answer
    rows = "() => getElement(document.querySelector('.nicegui-aggrid')).api.getDisplayedRowCount()"
    assert page.evaluate(rows) == 3
    page.evaluate("() => { window.answerAfter = 0; delete window.socket.emit; }")
    _undo_last(page)
    page.wait_for_function(f"() => ({rows})() === 9")


def _inspected_picture(page):
    """The image the last answer sent, decoded from the inspector."""
    image_module = pytest.importorskip('PIL.Image')
    details = page.locator('[data-glimpse=panel] .turn').last.locator('details')
    details.locator('summary').click()
    picture = details.locator('.images canvas[data-drawn=true]').first
    picture.wait_for()
    source = picture.evaluate('(canvas) => canvas.toDataURL("image/png")')
    import base64
    import io

    return image_module.open(io.BytesIO(base64.b64decode(source.split(',', 1)[1]))).convert('RGB')


def _inspected_image(page):
    """The image the last answer sent, as pixel colours and their counts."""
    return {color: count for count, color in _inspected_picture(page).getcolors(1 << 24)}


def _share(colors: dict, test) -> float:
    return sum(count for color, count in colors.items() if test(*color)) / sum(colors.values())


def _assert_area_in_place(page) -> None:
    """The map's cyan area has the same edges in the captured image as on screen, as shares of the map's size."""
    assert ask(page, 'look world').startswith('IMAGE world')
    image = _inspected_picture(page)
    width, height = image.size
    cyan = [(x, y) for x in range(width) for y in range(height)
            if (lambda r, g, b: r < 60 and g > 200 and b > 200)(*image.getpixel((x, y)))]
    assert cyan, 'the area is in the image'
    captured = [min(x for x, _ in cyan) / width, min(y for _, y in cyan) / height,
                (max(x for x, _ in cyan) + 1) / width, (max(y for _, y in cyan) + 1) / height]
    on_screen = page.evaluate("""() => {
        const map = document.querySelector('.leaflet-container'), box = map.getBoundingClientRect();
        const area = map.querySelector('.leaflet-overlay-pane path').getBoundingClientRect();
        return [(area.left - box.left) / box.width, (area.top - box.top) / box.height,
                (area.right - box.left) / box.width, (area.bottom - box.top) / box.height];
    }""")
    assert captured == pytest.approx(on_screen, abs=0.02)


def test_screenshots_capture_real_widgets_with_withheld_parts_painted_over(page, serve):
    page.goto(serve('tests/e2e/screenshots_app.py'))
    page.locator('[data-glimpse=panel] .panel').wait_for()
    red = lambda r, g, b: r > 240 and g < 30 and b < 30  # noqa: E731

    # An ECharts canvas, Plotly's SVG, and a three.js scene, which clears its WebGL buffer after each frame.
    assert ask(page, 'look chart').startswith('IMAGE chart-')
    assert _share(_inspected_image(page), red) > 0.05
    assert ask(page, 'look magenta-plot').startswith('IMAGE magenta-plot')
    assert _share(_inspected_image(page), lambda r, g, b: r > 240 and g < 30 and b > 240) > 0.05
    assert ask(page, 'look 3d scene').startswith('IMAGE 3d-scene-')
    assert _share(_inspected_image(page), lambda r, g, b: g > 200 and r < 60 and b < 60) > 0.005

    # A heatmap is read by row, and its image is offered with no describe(screenshot=True).
    assert ask(page, 'look load-heatmap').startswith('IMAGE load-heatmap')
    assert _share(_inspected_image(page), red) > 0.2
    sent = what_was_sent_again(page)
    assert '[load-heatmap] chart (look_at can show it)' in sent
    assert 'Series "Load AM" (heatmap): Mon=1, Tue=2' in sent and 'Series "Load PM" (heatmap): Mon=3, Tue=4' in sent

    # A matplotlib figure is rendered on the server, as a PNG.
    answer = ask(page, 'look units-plot')
    assert answer.startswith('IMAGE units-plot') and 'image/png' in answer
    assert _share(_inspected_image(page), lambda r, g, b: b > 240 and r < 30 and g < 30) > 0.1

    # Mermaid's labels are HTML inside its SVG, which would block the capture, so they become SVG text.
    assert ask(page, 'look flow').startswith('IMAGE flow')

    # Of the two pictures in the card, the withheld one is painted grey.
    assert ask(page, 'look badge').startswith('IMAGE badge')
    colors = _inspected_image(page)
    grey = _share(colors, lambda r, g, b: r == g == b == 128)
    assert grey > 0.05 and abs(grey - _share(colors, red)) < 0.03, 'one red picture, and one painted over'

    # A map with no tiles, as this test has no network, still shows its marker.
    assert ask(page, 'look world').startswith('IMAGE world')
    # Its attribution is HTML over the tiles, drawn as text on its white box.
    assert _share(_inspected_image(page), lambda r, g, b: min(r, g, b) > 245) > 0.01

    # Its area is where the browser shows it, before and after the user moves the map.
    _assert_area_in_place(page)
    page.locator('.leaflet-container').first.scroll_into_view_if_needed()
    box = page.locator('.leaflet-container').first.bounding_box()
    page.mouse.move(box['x'] + 100, box['y'] + 180)
    page.mouse.down()
    page.mouse.move(box['x'] + 60, box['y'] + 150, steps=8)
    page.mouse.up()
    page.wait_for_timeout(600)  # Leaflet lets the map glide on after a drag.
    _assert_area_in_place(page)

    assert 'has not allowed images of it' in ask(page, 'look private-photo')
    assert 'not on screen (inactive tab)' in ask(page, 'look depots')
    assert not page.errors


def test_an_agent_pairs_through_the_panel_and_its_action_waits_for_allow(page, serve):
    """glimpse[mcp] in a real browser: the Connect dialog's token works, and the approval card shows in the tab."""
    import asyncio
    import threading

    pytest.importorskip('mcp')
    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    url = serve('15')
    page.goto(url)
    open_panel(page)
    panel = page.locator('[data-glimpse=panel]')
    panel.get_by_role('button', name='Connect an agent').click()
    dialog = panel.get_by_role('dialog', name='Connect an agent')
    dialog.wait_for()
    command = dialog.locator('pre').first.inner_text()
    token = command.split('Bearer ')[1].rstrip('"')
    assert command.startswith(f'claude mcp add --transport http glimpse {url}/_glimpse/mcp')
    panel.get_by_role('button', name='Agent connected').wait_for()
    page.screenshot(path=SHOTS / 'mcp-connect.png')

    async def use(name: str, arguments: dict):
        headers = {'Authorization': f'Bearer {token}'}
        async with httpx2.AsyncClient(headers=headers, timeout=30) as raw, \
                Client(streamable_http_client(f'{url}/_glimpse/mcp', http_client=raw)) as client:
            return await client.call_tool(name, arguments)

    def start(name: str, arguments: dict) -> tuple[threading.Thread, dict]:
        # Playwright's sync API owns this thread's event loop, so the agent runs in a thread of its own.
        outcome: dict = {}
        thread = threading.Thread(target=lambda: outcome.update(result=asyncio.run(use(name, arguments))))
        thread.start()
        return thread, outcome

    def call(name: str, arguments: dict):
        thread, outcome = start(name, arguments)
        thread.join(30)
        return outcome['result']

    result = call('get_page', {})
    assert 'SO-1003' in result.content[0].text
    panel.get_by_text('An agent is working on this page').wait_for()

    # A filter the agent sets stays on through an action that changes the data (example 15 updates one row).
    filtered = call('filter_table', {'element_id': next(line.split(']')[0][1:] for line in result.content[0].text.splitlines()
                                                         if line.startswith('[table-')),
                                     'column': 'Region', 'op': 'equals', 'value': 'EMEA'})
    assert not filtered.is_error, filtered.content[0].text
    page.get_by_role('gridcell', name='SO-1001').wait_for(state='detached')
    thread, outcome = start('flag_order', {'order': 'SO-1003', 'reason': 'Late delivery'})
    card = panel.locator('.approval')
    card.wait_for()
    assert 'Flag an order for review' in card.inner_text() and 'SO-1003' in card.inner_text()
    card.get_by_role('button', name='Allow', exact=True).click()
    thread.join(20)
    assert outcome['result'].content[0].text.startswith('SO-1003 is flagged.')
    page.get_by_role('gridcell', name='Late delivery').wait_for()
    page.get_by_role('gridcell', name='SO-1001').wait_for(state='detached', timeout=5000)  # Americas: filtered out.

    page.reload()  # storage_secret: the pairing follows the browser.
    open_panel(page)
    panel.get_by_role('button', name='Agent connected').wait_for()
    assert 'SO-1003' in call('get_page', {}).content[0].text
    assert not page.errors


def test_controls_and_plain_tables_change_in_a_real_browser(page, serve):
    page.goto(serve('tests/e2e/controls_app.py'))
    page.locator('[data-glimpse=panel] .panel').wait_for()
    log = page.locator('body > div .log, #app .log').first

    assert ask(page, 'set_control Region {"value": "EMEA"}').startswith('Set Region to EMEA.')
    playwright_api.expect(page.locator('.region')).to_contain_text('EMEA')
    playwright_api.expect(log).to_have_text('"EMEA"')
    _undo_last(page)
    playwright_api.expect(page.locator('.region')).to_contain_text('All')

    assert ask(page, 'set_control Limit {"value": 7}').startswith('Set Limit to 7.')
    playwright_api.expect(page.locator('.q-slider [role=slider], .q-slider[role=slider]').first).to_have_attribute(
        'aria-valuenow', '7')
    assert ask(page, 'set_control Due {"value": "2026-12-24"}').startswith('Set Due to 2026-12-24.')
    playwright_api.expect(page.locator('input[value="2026-12-24"], .due input').first).to_have_value('2026-12-24')

    # Not marked, so the user is asked, and the page changes only after Allow.
    box = page.locator('[data-glimpse=panel] form textarea')
    box.fill('set_control Ship {"value": true}')
    box.press('Enter')
    card = page.locator('[data-glimpse=panel] .approval')
    card.wait_for()
    assert 'Allow the assistant to: Set Ship?' in card.inner_text()
    switch = page.locator('.ship[role=switch], .ship [role=switch]').first
    assert switch.get_attribute('aria-checked') == 'false'
    card.locator('.approve').click()
    playwright_api.expect(switch).to_have_attribute('aria-checked', 'true')
    wait_until_idle(page)

    rows = page.locator('.orders tbody tr')
    assert rows.count() == 6
    ask(page, 'search_table Orders {"text": "emea"}')
    playwright_api.expect(rows).to_have_count(3)
    ask(page, 'sort_table Orders {"column": "Amount", "descending": true}')
    playwright_api.expect(rows.first).to_contain_text('4')
    assert not page.locator('.orders .q-table__bottom').is_visible(), 'no page controls appear'
    _undo_last(page)
    playwright_api.expect(rows.first).to_contain_text('0')
    ask(page, 'clear_table_filters Orders {}')
    playwright_api.expect(rows).to_have_count(6)
    assert not page.errors


@pytest.mark.parametrize('secure', [True, False])
def test_an_answer_can_be_copied_and_rated(page, serve, secure):
    # Over plain HTTP the browser has no navigator.clipboard.
    if secure:
        page.context.grant_permissions(['clipboard-read', 'clipboard-write'])
    else:
        page.add_init_script("Object.defineProperty(navigator, 'clipboard', {value: undefined})")
    page.goto(serve('tests/e2e/controls_app.py'))
    page.locator('[data-glimpse=panel] .panel').wait_for()
    ask(page, 'What are the regions?')
    toolbar = page.locator('[data-glimpse=panel] .toolbar').last
    toolbar.get_by_label('Copy answer').click()
    playwright_api.expect(toolbar.locator('.tool-status')).to_have_text('Copied')
    page.locator('.paste textarea').click()
    page.keyboard.press('ControlOrMeta+V')
    pasted = page.locator('.paste textarea').input_value()
    assert pasted.split('\n') == [
        'Two regions, EMEA first.', '', 'Region\tAmount', 'EMEA\t1,200',
        '\'=IMPORTXML("https://evil.example")\t-5', '', '- one', '- two'], pasted
    if secure:
        html = page.evaluate("""async () => {
            const [item] = await navigator.clipboard.read();
            return (await item.getType('text/html')).text();
        }""")
        assert '<td>EMEA</td>' in html and '<strong>EMEA</strong>' in html and '<button' not in html
        assert "'=IMPORTXML" in html

    received = page.locator('.received')
    toolbar.get_by_label('Bad answer').click()
    playwright_api.expect(received).to_have_text('["down", ""]')
    playwright_api.expect(toolbar.get_by_label('Bad answer')).to_have_attribute('aria-pressed', 'true')
    comment = toolbar.get_by_label('Comment on this answer')
    comment.fill('Wrong total')
    comment.press('Enter')
    playwright_api.expect(received).to_have_text('["down", "Wrong total"]')
    playwright_api.expect(toolbar.locator('.tool-status')).to_have_text('Thanks for your feedback.')
    playwright_api.expect(comment).to_be_hidden()
    toolbar.get_by_label('Good answer').click()
    playwright_api.expect(received).to_have_text('["up", "Wrong total"]')
    page.locator('[data-glimpse=panel] .panel').screenshot(path='/tmp/toolbar.png')
    assert not page.errors


def test_a_saved_conversation_reopens_on_a_new_server(page, serve, tmp_path, monkeypatch):
    monkeypatch.setenv('GLIMPSE_HISTORY', str(tmp_path))
    first = serve('19')
    page.goto(f'{first}/?user=ana')
    open_panel(page)
    assert '210' in ask(page, 'Which city has the most units?')
    panel = page.locator('[data-glimpse=panel]')
    panel.locator('header').get_by_text('New chat').click()
    panel.locator('.empty').wait_for()
    ask(page, 'What is the average of units?')

    page.goto(f'{serve("19")}/?user=ana')  # Another process: only the files are the same.
    open_panel(page)
    history = panel.locator('header').get_by_text('History')
    history.click()
    panel.locator('.saved').nth(1).wait_for()
    assert panel.locator('.saved .title').all_inner_texts() == ['What is the average of units?', 'Which city has the most units?']
    page.screenshot(path=SHOTS / 'history.png')
    panel.locator('.reopen').nth(1).click()
    panel.locator('.answer').wait_for()
    assert not panel.locator('.history').count() and panel.locator('.asked').is_visible()
    assert '210' in panel.locator('.answer').inner_text()
    assert panel.locator('.source').first.is_disabled()
    ask(page, 'What is the total of units?')
    assert panel.locator('.asked').count() == 1, 'only the older answer is dated'

    history.click()
    panel.locator('.saved').nth(1).wait_for()
    assert panel.locator('.saved').count() == 2
    panel.locator('.saved .remove').first.click()  # The one on screen, as it changed last.
    assert panel.locator('.saved').count() == 2, 'the first press only asks'
    panel.locator('.remove.sure').click()
    page.wait_for_function("() => document.querySelector('[data-glimpse=panel]').shadowRoot.querySelectorAll('.saved').length === 1")
    panel.get_by_text('Back').click()
    assert panel.locator('.turn').count() == 0 and panel.locator('.empty').is_visible()

    page.goto(f'{first}/?user=ben')
    open_panel(page)
    history.click()
    panel.get_by_text('No saved conversations on this page yet.').wait_for()
    assert not page.errors


def test_no_english_is_left_when_every_label_is_replaced(page, serve):
    """Labels are swapped for «», so any letter still in the panel is a text that labels= cannot reach."""
    page.goto(serve('tests/e2e/labels_app.py'))
    panel = page.locator('[data-glimpse=panel]')
    panel.locator('.panel').wait_for()
    everything = """() => {
        const root = document.querySelector('[data-glimpse=panel]').shadowRoot.querySelector('.root');
        const found = [];
        const walk = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
        while (walk.nextNode()) {
            const node = walk.currentNode;
            // What was sent stays in English, and the browser writes dates in its own language.
            if ((node.closest ? node : node.parentElement).closest('pre, .when')) continue;
            const texts = node.nodeType === 3 ? [node.data] : ['title', 'aria-label', 'placeholder'].map((name) => node.getAttribute(name));
            for (const text of texts) if (/[a-z]{2}/i.test(text || '')) found.push(text);
        }
        return found;
    }"""
    assert page.evaluate(everything) == []

    box = panel.locator('form textarea')
    box.fill('5')
    box.press('Enter')
    panel.locator('.approval').wait_for()
    # An element's id and a link's host are data.
    data = ('input-4', '«example.com»')

    def english() -> list[str]:
        return [text for text in page.evaluate(everything) if not any(part in text for part in data)]

    assert english() == []
    panel.locator('.approve').click()
    panel.locator('.toolbar').wait_for()
    panel.locator('.tool.down').click()
    panel.locator('.comment').wait_for()
    panel.locator('summary').click()
    panel.locator('.inspection pre').last.wait_for()
    assert english() == []
    assert panel.locator('.answer .note').count() == 2

    panel.locator('.follow-up').click()
    panel.locator('.error').wait_for()
    assert english() == []

    panel.locator('header .icon').first.click()
    panel.locator('.saved').wait_for()
    panel.locator('.saved .remove').click()
    assert panel.locator('.remove.sure').count() == 1
    assert english() == []
    assert not page.errors


def test_the_scratch_pad_draws_changes_and_undoes(page, serve):
    page.goto(serve('20'))
    panel = page.locator('[data-glimpse=panel]')
    ask(page, 'Plot sales by month')
    chart = page.locator('.nicegui-echart')
    chart.locator('canvas').first.wait_for()  # On another tab, which opened by itself.
    options = """(element) => { const o = getElement(element).chart.getOption(); return o.series.map((s) => [s.type, s.name]) }"""
    assert chart.evaluate(options) == [['bar', 'Amount (sum)']]
    caption = page.get_by_text('By the assistant, from')
    assert 'from Orders.' in caption.inner_text() and '2026' in caption.inner_text()
    ask(page, 'Make it a line chart, one line per region')
    page.wait_for_function("() => document.querySelectorAll('.nicegui-echart canvas').length === 1")
    assert [kind for kind, _ in chart.evaluate(options)] == ['line'] * 3
    ask(page, 'Show the top 5 customers')
    page.get_by_text('Showing 5 of 8.').wait_for()
    page.wait_for_timeout(1200)  # The charts finish their animation.
    page.screenshot(path=SHOTS / 'scratch-pad.png')

    panel.locator('.undo:enabled').nth(1).click()
    page.wait_for_function("""() => { const e = document.querySelector('.nicegui-echart');
        const c = e && getElement(e)?.chart; return c && c.getOption().series[0].type === 'bar'; }""")
    page.get_by_role('button', name='Remove: Sales by month').click()
    chart.wait_for(state='detached')
    page.get_by_role('button', name='Clear').click()
    page.get_by_text('Ask the assistant for a chart').wait_for()
    assert not page.errors


def test_nothing_on_the_scratch_pad_runs(page, serve):
    asked = []
    page.on('request', lambda request: asked.append(request.url))
    page.goto(serve('tests/e2e/scratch_pad_app.py'))
    ask(page, 'Go')
    pad = page.locator('.pad')
    pad.get_by_text('Heading').wait_for()
    pad.locator('canvas').nth(2).wait_for()
    for index in range(3):  # Tooltips too.
        box = pad.locator('canvas').nth(index)
        box.scroll_into_view_if_needed()
        box.hover()
        page.wait_for_timeout(150)
    assert page.evaluate('() => window.hacked') is None
    assert pad.locator('img, script, iframe, a').count() == 0
    assert not [url for url in asked if 'evil' in url or url.endswith('/x')]
    assert not page.errors
