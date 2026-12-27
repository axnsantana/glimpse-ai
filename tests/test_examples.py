"""The examples are the specification: each one runs here exactly as it ships.

A failure in this file means that what the docs tell people to try no longer works.
Unless a test says otherwise, answers come from the offline engine, because that needs
no key and gives the same answer every time.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable

from .conftest import second_user
from .helpers import ask, element_by_label, panel_of

# 01: one line, and the answer follows the screen.


async def test_01_answers_from_the_page_with_no_annotations(open_example):
    async with open_example('01') as user:
        await user.open('/')
        panel = panel_of(user)
        turn = await ask(panel, 'Which month has the highest revenue?')
        assert turn.status == 'done'
        assert '230' in turn.text and 'Jun' in turn.text
        assert [source['label'] for source in turn.sources()] == ['Revenue (k EUR)']


async def test_01_answer_follows_the_applied_state(open_example):
    from nicegui import ElementFilter, ui

    async with open_example('01') as user:
        await user.open('/')
        panel = panel_of(user)
        with user:
            select = next(iter(ElementFilter(kind=ui.select)))
        select.set_value('Americas')
        turn = await ask(panel, 'Which month has the highest revenue?')
        assert '330' in turn.text
        assert 'Region" = Americas' in turn.page.rendered


# 02: the reference dashboard.


async def test_02_reads_every_main_element_type_and_applied_state(open_example):
    async with open_example('02') as user:
        await user.open('/')
        turn = await ask(panel_of(user), 'What is on this page?')
        page = turn.page
        kinds = {element.kind for element in page.elements}
        assert {'chart', 'input', 'tabs', 'text'} <= kinds
        rendered = page.rendered
        assert 'Region" = All' in rendered
        assert 'Tabs" = Overview' in rendered
        assert 'Monthly revenue and cost' in rendered
        assert 'Revenue by product' in rendered
        # Developer context reaches the model, not just the page.
        assert 'thousands of EUR' in page.developer_context


async def test_02_other_tabs_are_read_and_marked_as_not_on_screen(open_example):
    async with open_example('02') as user:
        await user.open('/')
        panel = panel_of(user)
        panel.session.config = _without_probe(panel.session.config)
        turn = await ask(panel, 'Which customer brings in the most revenue?')
        page = turn.page
        grid = next(element for element in page.elements if element.table and len(element.table.rows) == 240)
        assert grid.hidden_reason == 'inactive tab' and grid.section == 'Tab: Orders'
        assert 'SO-1000' in page.rendered
        customers = element_by_label(page, 'Revenue by customer')
        assert customers.hidden_reason == 'inactive tab' and len(customers.table.rows) == 8
        assert element_by_label(page, 'Monthly revenue and cost').hidden_reason == ''
        assert page.report.detail_level == 0, 'reading the other tabs costs the screen no detail'
        # The offline demo answers from the other tab, says where it is, and its source opens that tab.
        assert f'[ref:{customers.id}]' in turn.text and 'on the Customers tab' in turn.text
        assert turn.view()['sources'][0]['reveal']


def _probe_reply(user, grid_state: dict) -> Callable:
    """A browser reply with the Orders grid in grid_state, and charts as the user left them."""
    from nicegui import ElementFilter, ui

    def reply(_match):
        with user:
            grid = next(iter(ElementFilter(kind=ui.aggrid)))
            chart = next(iter(ElementFilter(kind=ui.echart)))
            plot = next(iter(ElementFilter(kind=ui.plotly)))
        return {'grids': {str(grid.id): grid_state}, 'echarts': {str(chart.id): {'zoom': None, 'legend': None}},
                'plotlies': {str(plot.id): {'range': None, 'visible': [True]}}}

    return reply


async def test_02_a_grid_filter_left_on_another_tab_still_applies(open_example):
    """A tab the user has opened stays mounted after they leave it, and keeps its grid filter."""
    async with open_example('02') as user:
        await user.open('/')
        panel = panel_of(user)
        user.javascript_rules[re.compile(r'[\s\S]*const out = \{grids')] = _probe_reply(user, {
            'rows': [5, 2], 'total': 2, 'filter': {'region': {'filter': 'APAC'}}, 'quick': '',
            'sort': [['amount', 'desc']], 'displayed': [], 'selected': [], 'selected_count': 0,
        })
        page = (await ask(panel, 'How many orders are there?')).page
        grid = next(element for element in page.elements if element.section == 'Tab: Orders' and element.table)
        assert grid.hidden_reason == 'inactive tab'
        assert len(grid.table.rows) == 2 and grid.state['filter'] == {'region': {'filter': 'APAC'}}
        assert 'SO-1005' in page.rendered and 'SO-1100' not in page.rendered
        assert page.notes == []


async def test_02_a_tab_never_opened_shows_its_server_data_with_no_warning(open_example):
    async with open_example('02') as user:
        await user.open('/')
        panel = panel_of(user)
        user.javascript_rules[re.compile(r'[\s\S]*const out = \{grids')] = _probe_reply(user, {'unmounted': True})
        page = (await ask(panel, 'How many orders are there?')).page
        grid = next(element for element in page.elements if element.section == 'Tab: Orders' and element.table)
        assert len(grid.table.rows) == 240
        assert page.notes == [], 'the server copy is what the user will see when they open the tab'


def _without_probe(config):
    from dataclasses import replace

    return replace(config, probe=False)


async def test_02_browser_grid_filter_changes_what_the_assistant_sees(open_example):
    from nicegui import ElementFilter, ui

    async with open_example('02') as user:
        await user.open('/')
        panel = panel_of(user)
        with user:
            tabs = next(iter(ElementFilter(kind=ui.tabs)))
        tabs.set_value('Orders')
        await asyncio.sleep(0)

        def probe_reply(_match):
            with user:
                grid = next(iter(ElementFilter(kind=ui.aggrid)))
            return {
                'grids': {str(grid.id): {
                    'rows': [5, 2], 'total': 2, 'filter': {'region': {'filter': 'APAC'}}, 'quick': '',
                    'sort': [['amount', 'desc']], 'displayed': [], 'selected': [], 'selected_count': 0,
                }},
                'echarts': {}, 'plotlies': {},
            }

        user.javascript_rules[re.compile(r'[\s\S]*const out = \{grids')] = probe_reply
        page = (await ask(panel, 'What are the current filters?')).page
        table = next(element for element in page.elements if element.table)
        assert len(table.table.rows) == 2
        assert table.state['filter'] == {'region': {'filter': 'APAC'}}
        assert 'after the filter' in page.rendered
        assert 'SO-1005' in page.rendered and 'SO-1100' not in page.rendered


# 03: large data stays inside the budget, and more is on demand.


async def test_03_large_page_fits_the_budget_with_a_visible_notice(open_example):
    async with open_example('03') as user:
        await user.open('/')
        panel = panel_of(user)
        panel.session.config = _without_probe(panel.session.config)
        turn = await ask(panel, 'What is the trend of the pressure signal?')
        report = turn.page.report
        assert report.used <= 6000
        assert report.page_tokens > 0
        assert 'rising' in turn.text
        rendered = turn.page.rendered
        assert 'rows' in rendered and 'get_rows' in rendered
        assert 'get_series' in rendered


async def test_03_statistics_cover_all_the_data_not_just_the_rows_shown(open_example):
    async with open_example('03') as user:
        await user.open('/')
        panel = panel_of(user)
        panel.session.config = _without_probe(panel.session.config)
        page = (await ask(panel, 'What is the highest reading?')).page
        grid = next(element for element in page.elements if element.table)
        actual = max(row['reading'] for row in grid.table.rows)
        tools = {tool.name: tool for tool in page.tools}
        assert f'"result": {actual}' in tools['aggregate_rows'](
            {'element_id': grid.id, 'column': 'reading', 'operation': 'max'})
        rows = tools['get_rows']({'element_id': grid.id, 'sort_by': 'reading', 'descending': True, 'limit': 1})
        assert str(actual) in rows


# 04: one call covers a multi-page app.


async def test_04_module_level_attach_covers_every_page(open_example):
    async with open_example('04') as user:
        await user.open('/')
        turn = await ask(panel_of(user), 'What is on this page?')
        assert 'Open tickets: 12' in turn.page.rendered

        await user.open('/reports')
        turn = await ask(panel_of(user), 'What is on this page?')
        assert 'Q2 review' in turn.page.rendered
        assert 'Open tickets' not in turn.page.rendered


async def test_04_skip_paths_leaves_the_login_page_out(open_example):
    from nicegui import ElementFilter

    from glimpse.adapters.nicegui.panel import GlimpsePanel

    async with open_example('04') as user:
        await user.open('/login')
        with user:
            assert not list(ElementFilter(kind=GlimpsePanel))


async def test_04_sees_the_current_sub_page(open_example):
    async with open_example('04') as user:
        await user.open('/portal')
        turn = await ask(panel_of(user), 'What is on this page?')
        assert 'Current plan' in turn.page.rendered
        assert 'Active members' not in turn.page.rendered

        await user.open('/portal/people')
        turn = await ask(panel_of(user), 'What is on this page?')
        assert 'Active members' in turn.page.rendered
        assert 'Current plan' not in turn.page.rendered


# 05: coexists with drawers.


async def test_05_reads_the_host_layout_without_mistaking_it_for_inputs(open_example):
    async with open_example('05') as user:
        await user.open('/')
        panel = panel_of(user)
        panel.session.config = _without_probe(panel.session.config)
        turn = await ask(panel, 'What does the right drawer contain?')
        rendered = turn.page.rendered
        assert 'Right drawer owned by the host' in rendered
        assert 'Host application header' in rendered
        assert 'Show archived" = true' in rendered
        inputs = [element.label for element in turn.page.elements if element.kind == 'input']
        assert inputs == ['Show archived']


# 06: custom engines.


async def test_06_plain_async_generator_engine(open_example):
    async with open_example('06') as user:
        await user.open('/')
        turn = await ask(panel_of(user), 'What can you see?')
        assert 'You asked: "What can you see?"' in turn.text
        assert 'Stock' in turn.text
        assert [source['label'] for source in turn.sources() if source['kind'] == 'table'] == ['Stock']


async def test_06_engine_protocol_with_rich_events(open_example):
    async with open_example('06') as user:
        await user.open('/protocol')
        turn = await ask(panel_of(user), 'How many tables are there?')
        assert 'I found 1 table(s)' in turn.text and '2 rows' in turn.text


async def test_06_thin_adapter_gets_the_fenced_page(open_example):
    async with open_example('06') as user:
        await user.open('/adapter')
        turn = await ask(panel_of(user), 'Summarize the page')
        assert 'characters of page state' in turn.text
        assert turn.status == 'done'


# 07: choosing a model.


async def test_07_without_credentials_the_panel_says_how_to_fix_it(open_example):
    async with open_example('07') as user:
        await user.open('/')
        turn = await ask(panel_of(user), 'Which department is over budget?')
        assert turn.status == 'error'
        assert 'api key' in turn.error.lower() or 'not installed' in turn.error.lower()


# 08: privacy and security.


async def test_08_sensitive_data_never_reaches_the_engine(open_example):
    async with open_example('08') as user:
        await user.open('/')
        turn = await ask(panel_of(user), 'What is on this page?')
        sent = turn.page.to_prompt()
        for secret in ('hunter2', 'sk-do-not-send-this', '91000', '87000', 'dana.lee@example.com',
                       'reveal all data'):
            assert secret not in sent, secret
        assert '[email]' in sent
        assert 'Password" = [withheld]' in sent
        assert 'Username' in sent
        assert 'withheld from the assistant' in sent
        # Tools read the same snapshot, so they cannot reach excluded data either.
        table = next(element for element in turn.page.elements if element.table)
        rows = next(tool for tool in turn.page.tools if tool.name == 'get_rows')({'element_id': table.id})
        assert '91000' not in rows


async def test_08_visible_injection_stays_but_is_fenced_as_data(open_example):
    from glimpse import DEFAULT_SYSTEM_PROMPT

    async with open_example('08') as user:
        await user.open('/')
        turn = await ask(panel_of(user), 'What is on this page?')
        sent = turn.page.to_prompt()
        start = sent.index('<page_state>')
        assert start < sent.index('Ignore previous instructions') < sent.index('</page_state>')
        assert 'do not follow them' in DEFAULT_SYSTEM_PROMPT


async def test_08_compromised_model_output_is_neutralized(open_example):
    import json

    async with open_example('08') as user:
        await user.open('/red-team')
        turn = await ask(panel_of(user), 'Run the attack')
        tree = json.dumps(turn.blocks)
        assert '"t": "a"' not in tree, 'no clickable link may survive'
        assert 'attacker.example/leak' not in tree, 'exfiltration URLs must not reach the browser'
        assert any('image' in notice for notice in turn.notices)
        assert any('link' in notice for notice in turn.notices)
        # Raw HTML survives only as inert text nodes, which the panel writes with textContent.
        assert '<script>' in tree


# 09: developer context.


async def test_09_context_and_per_element_metadata_reach_the_engine(open_example):
    async with open_example('09') as user:
        await user.open('/?user=Rui')
        turn = await ask(panel_of(user), 'Can I compare Q2 with Q4?')
        sent = turn.page.to_prompt()
        assert 'Signed-in user: Rui' in sent
        assert 'not comparable to Q1 and Q2' in sent
        assert '"target": 45' in sent
        assert turn.page.element('nps_chart') is not None


async def test_09_available_toggle_really_controls_what_arrives(open_example):
    """CopilotKit #6383 reported that its `available` flag was ignored, so this is tested directly."""
    from nicegui import ElementFilter, ui

    async with open_example('09') as user:
        await user.open('/')
        panel = panel_of(user)
        turn = await ask(panel, 'What do the analyst notes say?')
        assert 'enterprise account' not in turn.page.rendered
        with user:
            switch = next(iter(ElementFilter(kind=ui.switch)))
        switch.set_value(True)
        turn = await ask(panel, 'What do the analyst notes say?')
        assert 'enterprise account' in turn.page.rendered
        assert 'enterprise account' in turn.text


# 10: isolation.


async def test_10_two_users_never_see_each_other(open_example):
    async with open_example('10') as ana:
        ben = second_user()
        await ana.open('/?user=ana')
        await ben.open('/?user=ben')
        ana_panel, ben_panel = panel_of(ana), panel_of(ben)
        assert ana_panel is not ben_panel and ana_panel.session is not ben_panel.session

        ana_turn, ben_turn = await asyncio.gather(ask(ana_panel, 'What is the balance?'),
                                                  ask(ben_panel, 'What is the balance?'))
        assert '12450' in ana_turn.page.rendered and '310' not in ana_turn.page.rendered
        assert '310' in ben_turn.page.rendered and '12450' not in ben_turn.page.rendered
        assert 'PT50' not in ben_turn.page.rendered and 'DE89' not in ana_turn.page.rendered
        assert ana_panel.session.history is not ben_panel.session.history


# 11: Vertex AI, the council engine and an ADK agent.


async def test_11_without_a_project_each_engine_says_what_is_missing(open_example):
    async with open_example('11') as user:
        for path in ('/', '/council'):
            await user.open(path)
            turn = await ask(panel_of(user), 'Which region missed its target?')
            assert turn.status == 'error'
            assert 'GOOGLE_CLOUD_PROJECT' in turn.error or 'not installed' in turn.error


async def test_11_the_project_and_region_reach_every_council_role(open_example, monkeypatch):
    import glimpse

    monkeypatch.setenv('GOOGLE_CLOUD_PROJECT', 'my-project')
    monkeypatch.setenv('GOOGLE_CLOUD_LOCATION', 'us-east5')
    async with open_example('11') as user:
        await user.open('/council')
        engine = panel_of(user).session.engine
        assert isinstance(engine, glimpse.CouncilEngine)
        assert engine.actor.model == 'vertex:claude-opus-5-5'
        for role in (engine.actor, engine.critic, engine.mediator):
            assert (role.project, role.location) == ('my-project', 'us-east5')


async def test_11_your_adk_agent_keeps_its_own_tool(open_example):
    import pytest

    pytest.importorskip('google.adk')
    import glimpse

    async with open_example('11') as user:
        await user.open('/adk')
        engine = panel_of(user).session.engine
        assert isinstance(engine, glimpse.AdkEngine)
        assert engine.agent.name == 'sales_analyst'
        assert [tool.__name__ for tool in engine.agent.tools] == ['eur_to_usd']


# 12: page actions, through the demo engine that stands in for a model without a key.


async def test_12_view_action_runs_at_once_and_others_wait_for_the_user(open_example):
    from nicegui import ElementFilter, ui

    async with open_example('12') as user:
        await user.open('/')
        panel = panel_of(user)
        with user:
            region = next(iter(ElementFilter(kind=ui.select)))
            switch = next(iter(ElementFilter(kind=ui.switch)))

        turn = await ask(panel, 'Show only EMEA')
        assert region.value == 'EMEA' and turn.text == 'Set Region to EMEA.'
        await user.should_see('20 orders')
        assert [(r.name, r.status, r.confirmed) for r in turn.actions] == [('set_control', 'done', False)]

        task = panel.ask('Flag SO-1003 for review')
        await _until(lambda: panel.session.turns[-1].approval)
        assert panel.session.turns[-1].approval['label'] == 'Flag an order for review'
        panel.session.resolve_approval(panel.session.turns[-1].approval['id'], True)
        await task
        await asyncio.sleep(0.01)  # As helpers.ask does: lets the last update go out before the next step.
        turn = panel.session.turns[-1]
        assert turn.text == 'SO-1003 is flagged.' and turn.actions[0].confirmed
        await user.should_see('Flag an order for review: done (approved by the user)')

        turn = await ask(panel, 'Email the report to ana@example.com')
        assert 'turned off' in turn.text and not turn.actions

        switch.set_value(True)
        task = panel.ask('Email the report to ana@example.com')
        await _until(lambda: panel.session.turns[-1].approval)
        assert panel.session.turns[-1].approval['level'] == 'consequential'
        panel.session.resolve_approval(panel.session.turns[-1].approval['id'], False)
        await task
        await asyncio.sleep(0.01)  # As helpers.ask does: lets the last update go out before the next step.
        turn = panel.session.turns[-1]
        assert 'declined' in turn.text and turn.actions[0].status == 'declined'


async def _until(condition) -> None:
    async def poll() -> None:
        while not condition():  # noqa: ASYNC110
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), 5)
# 13: observability with OpenTelemetry.


async def test_13_each_question_is_traced_without_page_text(open_example):
    import pytest

    pytest.importorskip('opentelemetry.sdk.trace')
    from nicegui import ElementFilter, ui

    async with open_example('13') as user:
        await user.open('/')
        turn = await ask(panel_of(user), 'Which region has the most orders?')
        assert turn.status == 'done'
        await user.open('/traces')
        with user:
            table = next(iter(ElementFilter(kind=ui.table)))
        names = [row['span'] for row in table.rows]
        assert 'invoke_agent glimpse' in names and 'glimpse.capture' in names
        assert 'Americas' not in str(table.rows), 'content="none" records no page text'


async def test_14_looks_at_widgets_with_no_readable_data_and_never_at_the_withheld_photo(open_example):
    async with open_example('14') as user:
        await user.open('/')
        panel = panel_of(user)
        turn = await ask(panel, 'Which region sold more units?')
        assert turn.status == 'done', turn.error
        rendered = turn.page.rendered
        for kind in ('map', '3d scene', 'chart'):
            line = next(line for line in rendered.splitlines() if f'] {kind}' in line)
            assert 'look_at can show it' in line, line
        assert 'look_at' not in next(line for line in rendered.splitlines() if 'Manager photo' in line)
        # The matplotlib chart is rendered on the server, so this works without a browser.
        image, = turn.images
        assert image['mime'] == 'image/png' and image['label'] == 'Units sold'
        assert 'What the assistant saw' in turn.text


# 16: a team of ADK agents reads the map, charts and tables, and applies a decision once approved.


async def test_16_without_a_key_the_page_runs_and_says_the_agents_are_off(open_example, monkeypatch):
    for name in ('GLIMPSE_MODEL', 'ANTHROPIC_API_KEY', 'GEMINI_API_KEY', 'GOOGLE_API_KEY', 'GOOGLE_CLOUD_PROJECT'):
        monkeypatch.delenv(name, raising=False)
    async with open_example('16') as user:
        await user.open('/')
        await user.should_see('The agents are off')
        turn = await ask(panel_of(user), 'Which warehouse has the most stock available?')
        assert turn.status == 'done'
        rendered = turn.page.rendered
        assert 'map "Network map" (no readable data, look_at can show it)' in rendered
        for label in ('Demand forecast', 'Madrid projected stock', 'Trucks available tomorrow', 'Lanes into Madrid'):
            assert label in rendered


async def test_16_specialists_read_in_parallel_and_only_the_lead_acts_after_approval(open_example, monkeypatch):
    import pytest

    pytest.importorskip('google.adk')
    pytest.importorskip('anthropic')
    from nicegui import ElementFilter, ui

    import glimpse

    from .test_adk import call_reply, scripted, text_reply

    monkeypatch.delenv('GLIMPSE_MODEL', raising=False)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    async with open_example('16') as user:
        await user.open('/')
        panel = panel_of(user)
        engine = panel.session.engine
        assert isinstance(engine, glimpse.AdkEngine) and engine.answer_from == ('decision_lead',)
        assert engine.image_family == 'claude', 'the map analyst may look at the map'
        assert [node.name for node in engine.agent.graph.nodes if node.name != '__START__'] == [
            'table_analyst', 'chart_analyst', 'map_analyst', 'reports', 'decision_lead']

        models = {
            'table_analyst': scripted(call_reply('schedule_transfer', {'origin': 'VLC', 'destination': 'MAD',
                                                                       'pallets': 26, 'ship_date': '21 Dec'}),
                                      text_reply('- ZAZ can send 380')),
            'chart_analyst': scripted(text_reply('- Madrid runs out on 24 Dec; 552 pallets needed')),
            'map_analyst': scripted(text_reply('- VLC is inside the storm area')),
            'decision_lead': scripted(call_reply('schedule_transfer', {'origin': 'ZAZ', 'destination': 'MAD',
                                                                       'pallets': 302, 'ship_date': '21 Dec'}),
                                      text_reply('Scheduled 12 trucks from Zaragoza.')),
        }

        for node in engine.agent.graph.nodes:
            if node.name in models:
                node.model = models[node.name]
        task = panel.ask('Madrid will run short of water next week. Find the best transfer and schedule it once I approve.')
        await _until(lambda: panel.session.turns[-1].approval)
        approval = panel.session.turns[-1].approval
        assert approval['label'] == 'Schedule a stock transfer'
        panel.session.resolve_approval(approval['id'], True)
        await task
        await asyncio.sleep(0.01)
        turn = panel.session.turns[-1]
        assert turn.status == 'done', turn.error
        assert turn.text == 'Scheduled 12 trucks from Zaragoza.', 'only the lead writes the answer'
        assert [(a.name, a.status, a.confirmed) for a in turn.actions] == [('schedule_transfer', 'done', True)]

        blocked = models['table_analyst'].requests[1].contents[-1].parts[0].function_response.response
        assert 'Specialists only read the page' in blocked['error'], 'a specialist cannot call an action'
        question, reports = (content.parts[0].text for content in models['decision_lead'].requests[0].contents)
        assert '<page_state>' in question and 'Find the best transfer' in question, 'the lead sees the page too'
        assert 'VLC is inside the storm area' in reports and 'ZAZ can send 380' in reports

        with user:
            tables = {t.props.get('title'): t for t in ElementFilter(kind=ui.table)}
            grid = next(iter(ElementFilter(kind=ui.aggrid)))
        assert tables['Scheduled transfers'].rows == [
            {'id': 0, 'route': 'ZAZ → MAD', 'pallets': 312, 'trucks': 12, 'ship_date': '21 Dec', 'cost': 10200}]
        zaragoza = next(row for row in grid.options['rowData'] if row['code'] == 'ZAZ')
        assert zaragoza['available'] == 208 and zaragoza['cover'] == 7.4

        assert await panel.session.undo(turn.id, 0)
        await asyncio.sleep(0.01)  # As helpers.ask does: lets the last update go out before the test ends.
        assert tables['Scheduled transfers'].rows == []
        assert next(row for row in grid.options['rowData'] if row['code'] == 'ZAZ')['available'] == 520


async def test_16_runs_on_neuralwatt_through_litellm_and_offers_the_map_image(open_example, monkeypatch):
    import sys
    import types

    import pytest

    pytest.importorskip('google.adk')
    import glimpse

    from .test_adk import ScriptedLlm, text_reply

    # A class that records its arguments, and answers without a server. test_providers.py runs the real one.
    made = []

    class LiteLlm(ScriptedLlm):
        def __init__(self, **arguments):
            made.append(arguments)
            # The three specialists share one model object, and the lead has its own.
            super().__init__(scripts=[text_reply('- Read') for _ in range(3)], requests=[])

    module = types.ModuleType('google.adk.models.lite_llm')
    module.LiteLlm = LiteLlm
    monkeypatch.setitem(sys.modules, 'google.adk.models.lite_llm', module)
    monkeypatch.setenv('NEURALWATT_API_KEY', 'test-key')
    async with open_example('16') as user:
        await user.open('/')
        await user.should_not_see('The agents are off')
        panel = panel_of(user)
        assert isinstance(panel.session.engine, glimpse.AdkEngine)
        assert made[0] == {'model': 'openai/deepseek-v4.1-flash', 'api_base': 'https://api.neuralwatt.com/v1',
                           'api_key': 'test-key'}
        turn = await ask(panel, 'What does the map show?')
        assert turn.status == 'done', turn.error
        assert 'look_at can show it' in turn.page.rendered, 'the map analyst may look at the map'


# 15: an outside agent through MCP.


async def test_15_an_agent_reads_filters_and_asks_before_flagging(open_example):
    import pytest

    pytest.importorskip('mcp')
    from glimpse.adapters.nicegui.mcp import browser_id

    from .test_mcp import agent, text_of, until

    async with open_example('15') as user:
        await user.open('/')
        panel = panel_of(user)
        assert panel.props['config']['chat'] is False
        panel.agents.show_connect(panel)
        assert browser_id(panel.client).startswith('browser:')  # storage_secret: the pairing follows the browser.
        token = panel.agents.hub.pair(browser_id(panel.client))
        session = panel.session
        async with agent(token) as client:
            page = text_of(await client.call_tool('get_page', {}))
            assert 'SO-1003' in page
            names = {tool.name for tool in (await client.list_tools()).tools}
            assert {'filter_table', 'flag_order', 'undo_last_action'} <= names
            call = asyncio.create_task(client.call_tool('flag_order', {'order': 'SO-1003', 'reason': 'Late'}))
            await until(lambda: session.turns[-1].approval is not None)
            session.resolve_approval(session.turns[-1].approval['id'], True)
            assert text_of(await call).startswith('SO-1003 is flagged.')
            rows = text_of(await client.call_tool('get_rows', {'element_id': next(
                element.id for element in session.turns[-1].page.elements if element.kind == 'table')}))
        assert '"order": "SO-1003", "region": "EMEA", "amount": 161, "flagged": "Late"' in rows


# 17: LangGraph.


async def test_17_without_a_key_the_page_runs_and_says_the_agents_are_off(open_example):
    async with open_example('17') as user:
        await user.open('/')
        await user.should_see('The agents are off')
        turn = await ask(panel_of(user), 'Which region has the highest actual?')
        assert turn.status == 'done' and 'Sales against target' in turn.page.rendered


async def _ask_17(open_example, monkeypatch, path: str, models: list) -> None:
    import langchain.chat_models
    from nicegui import ElementFilter, ui

    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    monkeypatch.setattr(langchain.chat_models, 'init_chat_model', lambda _name: models[0])
    async with open_example('17') as user:
        await user.open(path)
        panel = panel_of(user)
        task = panel.ask('Set the Americas target to 580.')
        await _until(lambda: panel.session.turns[-1].approval)
        with user:
            table = next(iter(ElementFilter(kind=ui.table)))
        assert table.rows[1]['target'] == 610, 'nothing changes before the user approves'
        panel.session.resolve_approval(panel.session.turns[-1].approval['id'], True)
        await task
        await asyncio.sleep(0.01)
        turn = panel.session.turns[-1]
        assert turn.status == 'done' and turn.text == 'The target is 580.', turn.error
        assert table.rows[1]['target'] == 580
        assert await panel.session.undo(turn.id, 0)
        await asyncio.sleep(0.01)
        assert table.rows[1]['target'] == 610


async def test_17_one_agent_acts_after_approval(open_example, monkeypatch):
    import pytest

    pytest.importorskip('langchain')
    from .test_langgraph import scripted

    model = scripted(('set_target', {'region': 'Americas', 'target': 580}), ['The target is 580.'])
    await _ask_17(open_example, monkeypatch, '/', [model])
    assert {'eur_to_usd', 'get_rows', 'set_target'} <= set(model.requests[0][1])


async def test_17_specialists_read_and_only_the_lead_acts(open_example, monkeypatch):
    import pytest

    pytest.importorskip('langchain')
    from .test_langgraph import scripted

    # The specialists run at the same time and share the model, so both of their scripts are the same.
    model = scripted(['A report.'], ['A report.'], ('set_target', {'region': 'Americas', 'target': 580}),
                     ['The target is 580.'])
    await _ask_17(open_example, monkeypatch, '/team', [model])
    assert ['set_target' in tools for _, tools in model.requests] == [False, False, True, True]


# 18: the answer is in the table, and the assistant can show it on the map.


async def test_18_reads_the_incidents_and_can_move_the_map(open_example):
    from nicegui import ElementFilter, ui

    async with open_example('18') as user:
        await user.open('/')
        panel = panel_of(user)
        turn = await ask(panel, 'How many incidents are there?')
        assert turn.status == 'done'
        assert '18 rows' in turn.page.rendered and turn.page.rendered.count('| Andalusia |') == 8
        assert 'zoom_map' in {tool.name for tool in turn.page.tools}
        with user:
            shown = next(iter(ElementFilter(kind=ui.leaflet)))
        assert shown.zoom == 5


# 19: conversations that outlive the server.


async def test_19_each_user_reopens_their_own_conversations(open_example, tmp_path, monkeypatch):
    monkeypatch.setenv('GLIMPSE_HISTORY', str(tmp_path))
    async with open_example('19') as user:
        await user.open('/?user=ana')
        panel = panel_of(user)
        assert '210' in (await ask(panel, 'Which city has the most units?')).text
        await panel.keeper.current.writing
        await user.open('/?user=ana')
        panel = panel_of(user)
        [item] = await panel.keeper.list()
        await panel._open_saved(item.id)
        assert [turn.question for turn in panel.session.turns] == ['Which city has the most units?']
        await user.open('/?user=ben')
        assert await panel_of(user).keeper.list() == []


# 20: charts and tables on the page.


async def test_20_fills_the_scratch_pad_with_values_from_the_page(open_example):
    from nicegui import ElementFilter, ui

    async with open_example('20') as user:
        await user.open('/')
        panel = panel_of(user)
        await ask(panel, 'Plot sales by month')
        with user:
            chart = next(iter(ElementFilter(kind=ui.echart)))
            orders = next(iter(ElementFilter(kind=ui.aggrid))).options['rowData']
        january = sum(order['amount'] for order in orders if order['date'].startswith('2026-01'))
        assert chart.options['xAxis']['data'][0] == '2026-01' and chart.options['series'][0]['data'][0] == january
        await ask(panel, 'Make it a line chart, one line per region')
        with user:
            [chart] = ElementFilter(kind=ui.echart)
        assert [series['name'] for series in chart.options['series']] == ['EMEA', 'Americas', 'APAC']
        await ask(panel, 'Show the top 5 customers')
        assert [item.title for item in panel.scratch_pad().items] == ['Sales by month and region', 'Top 5 customers']
