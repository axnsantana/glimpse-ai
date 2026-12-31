"""history=: conversations saved in a folder or a bucket (#61)."""

from __future__ import annotations

import asyncio
import json
import os
import time

import pytest
from nicegui import app, ui
from nicegui.testing import User

import glimpse
from glimpse.adapters.nicegui.mcp import STATE_KEY
from glimpse.history import MAX_LISTED, ConversationKeeper, FileHistory, SavedHistory
from glimpse.sanitize import check_blocks

from .helpers import RecordingEngine, ask, panel_of

STATE = {'version': 1, 'turns': [], 'history': []}


def conversation(number: int = 1, updated: float | None = None, **values) -> dict:
    return {'id': f'{number:032x}', 'title': f'Question {number}', 'page': '/', 'created': 1.0,
            'updated': time.time() if updated is None else updated, 'revision': 'r', 'state': STATE, **values}


@pytest.fixture(params=['folder', 'fsspec'])
def store(request, tmp_path) -> FileHistory:
    if request.param == 'folder':
        return FileHistory(tmp_path / 'saved')
    pytest.importorskip('fsspec')
    return FileHistory(f'memory://{tmp_path}/saved')


def test_a_store_keeps_lists_and_deletes(store: FileHistory):
    assert store.list('ana', '/') == [] and store.load('ana', '/', f'{1:032x}') is None
    store.save('ana', conversation(1, updated=100.0))
    store.save('ana', conversation(2, updated=200.0, title='Größe "quoted"\n'))
    store.save('ana', conversation(1, updated=300.0, title='Changed'))
    assert [(item.title, item.updated) for item in store.list('ana', '/')] == [('Changed', 300.0), ('Größe "quoted"\n', 200.0)]
    assert store.load('ana', '/', f'{2:032x}')['state'] == STATE
    store.delete('ana', '/', f'{2:032x}')
    store.delete('ana', '/', f'{2:032x}')
    assert [item.id for item in store.list('ana', '/')] == [f'{1:032x}']


def test_one_user_can_never_reach_another(store: FileHistory):
    store.save('ana', conversation(1))
    for other in ('ben', 'ANA', '../ana', 'ana/', '*', ''):
        assert store.list(other, '/') == []
        assert store.load(other, '/', f'{1:032x}') is None
        store.delete(other, '/', f'{1:032x}')
        assert store.delete_all(other) == 0
    for path in ('../x', f'{1:032x}/..', '', f'../{store._folder("ana", "/")}/{1:032x}'):
        for method in (store.load, store.delete):
            with pytest.raises(ValueError):
                method('ben', '/', path)
    assert len(store.list('ana', '/')) == 1


def test_each_page_has_its_own_list(store: FileHistory):
    store.save('ana', conversation(1))
    for number in range(2, MAX_LISTED + 5):
        store.save('ana', conversation(number, page='/busy'))
    assert [item.title for item in store.list('ana', '/')] == ['Question 1'], 'a busy page does not push it off the list'
    assert len(store.list('ana', '/busy')) == MAX_LISTED and store.list('ana', '/bus') == []
    assert store.load('ana', '/busy', f'{1:032x}') is None
    store.delete('ana', '/busy', f'{1:032x}')
    assert len(store.list('ana', '/')) == 1
    assert store.delete_all('ana') == MAX_LISTED + 4 and store.list('ana', '/') == []


def test_delete_all_and_expiry_leave_other_files_alone(tmp_path):
    store = FileHistory(tmp_path)
    for number in (1, 2):
        store.save('ana', conversation(number))
    store.save('ben', conversation(3))
    (tmp_path / 'notes').mkdir()
    (tmp_path / 'notes' / 'mine.json').write_text('{}')
    old = tmp_path / store._path('ben', '/', f'{3:032x}')
    os.utime(old, (1, 1))
    os.utime(tmp_path / 'notes' / 'mine.json', (1, 1))
    assert store.delete_older(time.time() - 60) == 1
    assert store.list('ben', '/') == [] and len(store.list('ana', '/')) == 2
    assert store.delete_all('ana') == 2
    assert (tmp_path / 'notes' / 'mine.json').exists()


def test_files_hold_no_user_id_and_a_copied_folder_works(tmp_path):
    import shutil

    store = FileHistory(tmp_path / 'one')
    store.save('ana@example.com', conversation(1))
    names = ' '.join(str(path.relative_to(tmp_path)) for path in (tmp_path / 'one').rglob('*'))
    assert 'ana' not in names and 'example.com' not in names
    shutil.copytree(tmp_path / 'one', tmp_path / 'two')
    assert [item.title for item in FileHistory(tmp_path / 'two').list('ana@example.com', '/')] == ['Question 1']


def test_a_reformatted_or_broken_file_does_not_hide_the_others(store: FileHistory):
    for number in (1, 2, 3):
        store.save('ana', conversation(number))
    pretty = json.dumps({'info': {'title': 'Pretty', 'page': '/', 'created': 1, 'updated': 2}, 'state': STATE}, indent=2)
    store._files.write(store._path('ana', '/', f'{1:032x}'), pretty.encode())
    store._files.write(store._path('ana', '/', f'{2:032x}'), b'not json')
    assert {item.title for item in store.list('ana', '/')} == {'Pretty', 'Question 3'}


def test_the_list_shows_the_most_recent(tmp_path):
    store = FileHistory(tmp_path)
    for number in range(MAX_LISTED + 5):
        store.save('ana', conversation(number, updated=1000.0 + number))
        os.utime(tmp_path / store._path('ana', '/', f'{number:032x}'), (1000 + number, 1000 + number))
    listed = store.list('ana', '/')
    assert len(listed) == MAX_LISTED and listed[0].title == f'Question {MAX_LISTED + 4}'


@pytest.mark.skipif(os.name == 'nt', reason='no such permissions')
def test_only_the_server_account_can_read_the_files(tmp_path):
    store = FileHistory(tmp_path / 'saved')
    store.save('ana', conversation(1))
    file = tmp_path / 'saved' / store._path('ana', '/', f'{1:032x}')
    assert file.stat().st_mode & 0o077 == 0 and file.parent.stat().st_mode & 0o077 == 0


def test_stored_blocks_are_checked_again():
    """Someone who can write to the bucket must not get a script, a page or an outside link into the panel."""
    link = {'t': 'a', 'href': 'javascript:alert(1)', 'c': [{'t': 'text', 'v': 'x'}]}
    blocks = [{'t': 'p', 'c': [link, {'t': 'img', 'src': 'https://e.example'}]}, {'t': 'iframe', 'src': '/'},
              {'t': 'p', 'c': [{**link, 'href': 'https://docs.example/a'}]}]
    assert check_blocks(blocks) == [{'t': 'p', 'c': [{'t': 'text', 'v': 'x'}]}, {'t': 'p', 'c': [{'t': 'text', 'v': 'x'}]}]
    assert check_blocks(blocks, ['docs.example'])[1]['c'][0]['href'] == 'https://docs.example/a'
    answer = glimpse.session.render_safe('# H\n\n- **b** `c`\n\n1. *i*\n\n|a|b|\n|--|--|\n|1|2|\n\n> q\n\n---\n\n```\nx\n```')
    assert check_blocks(answer.blocks) == answer.blocks


@pytest.mark.parametrize('options, message', [
    ({'history': 'x'}, 'needs user='),
    ({'user': 'me'}, 'only work with history='),
    ({'history': 'x', 'user': 'me', 'keep_days': 0}, 'more than 0'),
    ({'history': 'x', 'user': 'me', 'engine': None, 'mcp': 'dev'}, 'engine=None'),
])
def test_wrong_options_fail_at_setup(options, message):
    with pytest.raises(ValueError, match=message):
        glimpse.attach(**{'engine': 'offline', **options})
    # A refused attach() must not leave its MCP server on the app.
    assert not hasattr(app.state, STATE_KEY)


def test_a_store_without_the_methods_fails_at_setup():
    with pytest.raises(TypeError, match='list, load, save, delete'):
        glimpse.attach(engine='offline', history=object(), user='me')


# In the panel.


@pytest.fixture
def sent(monkeypatch) -> list:
    """What the server tells the panel in the browser."""
    calls: list = []
    real = glimpse.adapters.nicegui.GlimpsePanel.run_method

    def run_method(self, name, *arguments, **options):
        calls.append((name, *arguments))
        return real(self, name, *arguments, **options)

    monkeypatch.setattr(glimpse.adapters.nicegui.GlimpsePanel, 'run_method', run_method)
    return calls


def page_with(history, engine=None, **options) -> dict:
    who = {'user': 'ana'}

    @ui.page('/')
    def page():
        ui.label('Revenue: 1,200')
        glimpse.attach(**{'engine': engine or RecordingEngine('It is 1,200.'), 'probe': False, 'history': history,
                          'user': lambda: who['user'], **options})

    return who


async def saved(panel) -> None:
    writing = panel.keeper.current.writing
    if writing is not None:
        await writing


async def test_a_conversation_reopens_after_a_restart_and_goes_on(user: User, tmp_path, sent):
    engine = RecordingEngine('It is 1,200.')
    page_with(str(tmp_path), engine)
    await user.open('/')
    panel = panel_of(user)
    await ask(panel, 'What is the revenue?')
    await saved(panel)

    await user.open('/')  # A new page load. The panel knows nothing, and the store is only files.
    panel = panel_of(user)
    assert panel.session.turns == [] and panel.props['config']['history'] is True
    await panel._show_history()
    [row] = sent[-1][1]
    assert row['title'] == 'What is the revenue?'
    await panel._open_saved(row['id'])
    [turn] = panel.session.turns
    assert turn.restored and turn.view()['asked_at'] > 0
    await ask(panel, 'And now?')
    history = [message.content for message in engine.last_messages]
    assert history[0] == 'What is the revenue?' and 'describe the page as it was then' in history[1]
    await saved(panel)
    [item] = await panel.keeper.list()
    state = (await panel.keeper.load(item.id))['state']
    assert item.id == row['id'] and [turn['question'] for turn in state['turns']] == ['What is the revenue?', 'And now?']


async def test_users_see_only_their_own_and_without_an_id_nothing_is_saved(user: User, tmp_path, sent):
    who = page_with(tmp_path)
    await user.open('/')
    await ask(panel_of(user), 'Private to Ana')
    await saved(panel_of(user))
    [ana] = await panel_of(user).keeper.list()

    who['user'] = 'ben'
    await user.open('/')
    ben = panel_of(user)
    await ben._show_history()
    assert sent[-1] == ('showHistory', [], '')
    await ben._open_saved(ana.id)
    assert ben.session.turns == [] and sent[-1][0] == 'showHistory' and sent[-1][2]
    await ben._delete_saved(ana.id)

    for nobody in (None, '', '  ', True):
        who['user'] = nobody
        await user.open('/')
        panel = panel_of(user)
        assert panel.keeper is None and panel.props['config']['history'] is False
        await ask(panel, 'Q')
        await panel._show_history()
        await panel._open_saved(ana.id)
        assert len(panel.session.turns) == 1
    assert len(list(tmp_path.rglob('*.json'))) == 1, "only Ana's conversation, which Ben could not delete"


async def test_redact_runs_before_anything_is_written(user: User, tmp_path):
    page_with(tmp_path, RecordingEngine('Fine.'), redact=lambda text: text.replace('PIN-4111', '[card]'))
    await user.open('/')
    panel = panel_of(user)
    turn = await ask(panel, 'Is PIN-4111 valid?')
    await saved(panel)
    [file] = tmp_path.rglob('*.json')
    assert turn.question == 'Is PIN-4111 valid?', 'the user still sees their own words'
    assert 'PIN-4111' not in file.read_text() and '[card]' in file.read_text()


async def test_new_chat_starts_another_file_and_delete_removes_one(user: User, tmp_path):
    page_with(tmp_path)
    await user.open('/')
    panel = panel_of(user)
    await ask(panel, 'One')
    panel._clear()
    await ask(panel, 'Two')
    await saved(panel)
    listed = {item.title: item.id for item in await panel.keeper.list()}
    assert set(listed) == {'One', 'Two'}
    await panel._delete_saved(listed['One'])
    assert len(panel.session.turns) == 1, 'the conversation on screen is another one'
    await panel._delete_saved(listed['Two'])
    assert panel.session.turns == [] and await panel.keeper.list() == []
    await ask(panel, 'Three')
    await saved(panel)
    assert [item.title for item in await panel.keeper.list()] == ['Three']


async def test_two_tabs_go_on_as_two_conversations(user: User, tmp_path):
    page_with(tmp_path)
    await user.open('/')
    first = panel_of(user)
    await ask(first, 'Start')
    await saved(first)
    [item] = await first.keeper.list()
    await user.open('/')
    second = panel_of(user)
    await second._open_saved(item.id)
    await ask(first, 'In the first tab')
    await saved(first)
    await ask(second, 'In the second tab')
    await saved(second)
    await ask(second, 'And again')
    await saved(second)
    states = [(await first.keeper.load(entry.id))['state'] for entry in await first.keeper.list()]
    assert sorted([turn['question'] for turn in state['turns']] for state in states) == [
        ['Start', 'In the first tab'], ['Start', 'In the second tab', 'And again']]


async def test_a_deleted_conversation_does_not_come_back(user: User, tmp_path, sent):
    page_with(tmp_path)
    await user.open('/')
    panel = panel_of(user)
    await ask(panel, 'Q')
    await saved(panel)
    assert FileHistory(tmp_path).delete_all('ana') == 1
    await ask(panel, 'Still here')
    await saved(panel)
    assert list(tmp_path.rglob('*.json')) == []
    assert ('setSaveStatus', 'This conversation was deleted, so it is no longer saved.') in sent


class Broken(FileHistory):
    works = False

    def save(self, user, conversation):
        if not self.works:
            raise OSError('bucket is away')
        super().save(user, conversation)

    def list(self, user, page):
        raise OSError('bucket is away')


async def test_a_failing_store_loses_no_answer_and_says_so(user: User, tmp_path, sent, caplog):
    store = Broken(tmp_path)
    page_with(store)
    await user.open('/')
    panel = panel_of(user)
    turn = await ask(panel, 'Q')
    await saved(panel)
    assert turn.status == 'done' and turn.blocks
    assert ('setSaveStatus', 'This conversation could not be saved.') in sent
    await panel._show_history()
    assert sent[-1] == ('showHistory', [], 'Your conversations could not be loaded.')
    store.works = True
    await ask(panel, 'Again')
    await saved(panel)
    assert sent[-1] == ('setSaveStatus', '')
    [file] = tmp_path.rglob('*.json')
    assert len(json.loads(file.read_text())['state']['turns']) == 2, 'the next save makes up for the one that failed'
    assert 'bucket is away' in caplog.text
    caplog.clear()


async def test_a_slow_async_store_does_not_hold_up_answers(user: User):
    go, kept = asyncio.Event(), {}

    class Database:
        async def list(self, user, page):
            return []

        async def load(self, user, page, id):
            return kept.get((user, id))

        async def save(self, user, conversation):
            await go.wait()
            kept[user, conversation['id']] = conversation

        async def delete(self, user, page, id):
            kept.pop((user, id), None)

    page_with(Database())
    await user.open('/')
    panel = panel_of(user)
    for question in ('One', 'Two', 'Three'):
        assert (await ask(panel, question)).status == 'done'
    assert kept == {}
    go.set()
    await saved(panel)
    [value] = kept.values()
    assert [turn['question'] for turn in value['state']['turns']] == ['One', 'Two', 'Three']


async def test_expired_conversations_are_hidden_and_deleted(tmp_path):
    store = FileHistory(tmp_path)
    store.save('ana', conversation(1, updated=time.time() - 40 * 86400))
    store.save('ana', conversation(2))
    history = SavedHistory(store, keep_days=30)
    keeper = ConversationKeeper(history, 'ana', lambda: '/', lambda status: None)
    assert [item.title for item in await keeper.list()] == ['Question 2'], 'hidden even when a copy reset the file date'
    old = tmp_path / store._path('ana', '/', f'{1:032x}')
    os.utime(old, (1, 1))
    await history.sweep()
    assert not old.exists() and len(store.list('ana', '/')) == 1


async def test_with_keep_history_a_reload_goes_on_in_the_same_file(user: User, tmp_path):
    page_with(tmp_path, keep_history=True)
    await user.open('/')
    panel = panel_of(user)
    for _ in range(50):
        if panel._tab is not None:
            break
        await asyncio.sleep(0.01)
    await ask(panel, 'One')
    await saved(panel)
    await user.open('/')
    panel = panel_of(user)
    for _ in range(50):
        if panel.session.turns:
            break
        await asyncio.sleep(0.01)
    await ask(panel, 'Two')
    await saved(panel)
    [item] = await panel.keeper.list()
    assert item.title == 'One'


async def test_an_answer_cut_by_a_new_chat_stays_out_of_the_next_one(user: User):
    started = asyncio.Event()

    async def slow(messages, page):
        yield 'Half an answer'
        started.set()
        await asyncio.sleep(60)

    @ui.page('/')
    def page():
        glimpse.attach(engine=slow, probe=False)

    await user.open('/')
    panel = panel_of(user)
    task = panel.ask('Q')
    await started.wait()
    panel._clear()
    await asyncio.wait({task})
    assert panel.session.turns == [] and panel.session.history == []
    assert not panel.answering


async def test_the_next_user_of_a_tab_does_not_get_the_kept_conversation(user: User, tmp_path):
    who = page_with(tmp_path, keep_history=True)
    await user.open('/')
    await asyncio.sleep(0.05)
    await ask(panel_of(user), 'Private to Ana')
    await saved(panel_of(user))
    for name in ('ben', None):
        who['user'] = name
        await user.open('/')
        await asyncio.sleep(0.05)
        assert panel_of(user)._tab is not None and panel_of(user).session.turns == []


async def test_the_query_string_is_neither_sent_nor_saved(user: User, tmp_path):
    engine = RecordingEngine('Fine.')
    page_with(tmp_path, engine)
    await user.open('/?token=s3cret')
    panel = panel_of(user)
    await ask(panel, 'Q')
    await saved(panel)
    assert engine.last_page.url == '/' and 's3cret' not in engine.last_page.rendered
    [file] = tmp_path.rglob('*.json')
    assert 's3cret' not in file.read_text()
    assert json.loads(file.read_text())['info']['page'] == '/' and len(await panel.keeper.list()) == 1


async def test_a_page_neither_shows_nor_opens_the_conversations_of_another(user: User, tmp_path, sent):
    @ui.page('/customer/{number}')
    def customer(number: str):
        glimpse.attach(engine=RecordingEngine('Fine.'), probe=False, history=tmp_path, user='ana',
                       redact=lambda text: text.replace('7', '*').replace('8', '*'))

    await user.open('/customer/7?tab=1')
    panel = panel_of(user)
    await ask(panel, 'About the first')
    await saved(panel)
    [item] = await panel.keeper.list()
    await user.open('/customer/8')  # The same path after redact=, and still another page.
    other = panel_of(user)
    assert await other.keeper.list() == []
    await other._delete_saved(item.id)
    await other._open_saved(item.id)
    assert other.session.turns == [] and sent[-1] == ('showHistory', [], 'Your conversations could not be loaded.')
    await user.open('/customer/7')
    assert [entry.title for entry in await panel_of(user).keeper.list()] == ['About the first']
    [file] = tmp_path.rglob('*.json')
    assert json.loads(file.read_text())['info']['page'].startswith('/customer/*#')


async def test_moving_on_without_a_page_load_switches_the_list(user: User, tmp_path):
    def root():
        ui.sub_pages({'/': lambda: ui.label('Start'), '/orders': lambda: ui.label('Orders')})
        ui.button('Go', on_click=lambda: ui.navigate.to('/orders'))
        glimpse.attach(engine=RecordingEngine('Fine.'), probe=False, history=tmp_path, user='ana')

    ui.page('/')(root)
    ui.page('/{_:path}')(lambda: root())
    await user.open('/')
    panel = panel_of(user)
    await ask(panel, 'On the start page')
    await saved(panel)
    user.find('Go').click()
    await user.should_see('Orders')
    assert await panel.keeper.list() == []
    await ask(panel, 'Still the same conversation')
    await saved(panel)
    assert await panel.keeper.list() == [], 'it stays with the page it started on'
    panel._clear()
    await ask(panel, 'On the orders page')
    await saved(panel)
    assert [item.title for item in await panel.keeper.list()] == ['On the orders page']
    await user.open('/')
    assert [item.title for item in await panel_of(user).keeper.list()] == ['On the start page']


@pytest.mark.parametrize('address, path', [('/', '/'), ('/plain?a=1', '/plain'), ('/customer/7?token=x', '/customer/7'),
                                           ('/shop/a/b', '/shop/a/b')])
async def test_the_model_gets_the_real_path_of_the_page(user: User, address, path):
    engine = RecordingEngine('Fine.')

    def page():
        glimpse.attach(engine=engine, probe=False)

    ui.page('/')(page)
    ui.page('/plain')(page)
    ui.page('/customer/{number}')(lambda number: page())
    ui.page('/shop/{_:path}')(lambda: page())
    await user.open(address)
    await ask(panel_of(user), 'Q')
    assert engine.last_page.url == path
