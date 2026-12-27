"""labels=: the app's words in place of the panel's own (#64)."""

from __future__ import annotations

import ast
import re

import pytest
from nicegui import ui
from nicegui.testing import User

import glimpse
from glimpse.labels import BROWSER_LABELS, LABELS, Labels
from glimpse.sanitize import render_safe

from .helpers import ROOT, RecordingEngine, ask, panel_of

SOURCE = ROOT / 'src' / 'glimpse'
PANEL_JS = (SOURCE / 'adapters' / 'nicegui' / 'panel.js').read_text()


def marked() -> dict[str, str]:
    """Every label replaced by text that is easy to tell from English. The words in braces stay."""
    return {name: f'«{name}»' + ''.join(re.findall(r'\{\w+\}', text)) for name, text in LABELS.items()}


def test_the_panel_uses_every_browser_label_and_no_other():
    used = set(re.findall(r'this\.t\(\s*"(\w+)"', PANEL_JS))
    for pair in re.findall(r'this\.t\([^)]*? \? "(\w+)" : "(\w+)"\)', PANEL_JS):
        used.update(pair)
    used |= {f'action_{status}' for status in glimpse.actions.ACTION_STATUSES}
    assert used == set(BROWSER_LABELS)


def test_the_panel_has_no_text_of_its_own_left():
    code = PANEL_JS[PANEL_JS.index('export default'):]
    texts = re.findall(r'make\("[\w]+", "[^"]*", ["`]([^"`$]*[A-Za-z]{2,}[^"`]*)["`]\)', code)
    texts += re.findall(r'(?:\.title = |placeholder = |"aria-label", )["`]([^"`]+)["`]', code)
    assert texts == []


def _strings(node: ast.AST, names: dict[str, str]):
    """The text of a string expression, with a stand-in for each value in an f-string."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.JoinedStr):
        yield ''.join(part.value if isinstance(part, ast.Constant) else 'X' for part in node.values)
    elif isinstance(node, ast.IfExp):
        yield from _strings(node.body, names)
        yield from _strings(node.orelse, names)
    elif isinstance(node, ast.Name) and node.id in names:
        yield names[node.id]


def test_every_message_an_engine_can_show_has_a_label():
    labels = Labels(marked())
    missing, found = [], 0
    for path in [*SOURCE.glob('engines/*.py'), SOURCE / 'builder.py', SOURCE / 'session.py']:
        tree = ast.parse(path.read_text())
        names = {target.id: node.value.value for node in tree.body
                 if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                 for target in node.targets if isinstance(target, ast.Name)}
        for node in ast.walk(tree):
            shown = []
            if isinstance(node, ast.Call) and getattr(node.func, 'id', '') in ('EngineError', 'StepStarted') and node.args:
                shown = [node.args[0]]
            elif isinstance(node, ast.Assign) and getattr(node.targets[0], 'attr', '') in ('notice', 'error', 'progress'):
                shown = [node.value]
            elif isinstance(node, ast.FunctionDef) and node.name in (
                    'status_error_message', 'api_error_message', '_event_error_message', '_limit_reached'):
                shown = [part.value for part in ast.walk(node) if isinstance(part, ast.Return)]
            elif isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'append' and \
                    getattr(node.func.value, 'attr', getattr(node.func.value, 'id', '')) in ('notices', 'engine_notices'):
                shown = [node.args[0]]
            for text in (text for part in shown for text in _strings(part, names) if text):
                found += 1
                if '«' not in labels.say(text):
                    missing.append(f'{path.name}: {text}')
    assert missing == [] and found > 40


@pytest.mark.parametrize('labels, message', [
    ({'new_chta': 'x'}, 'Unknown labels: new_chta'),
    ({'approve_title': '¿{accion}?'}, "'approve_title' has unknown words in braces: accion"),
])
def test_a_typo_fails_at_setup(labels, message):
    with pytest.raises(ValueError, match=re.escape(message)):
        glimpse.attach(labels=labels)


def test_only_what_glimpse_wrote_is_swapped():
    labels = Labels({'thinking': 'Pensando', 'still_working': '{seconds} s', 'link_removed': ' (enlace quitado)'})
    assert labels.say('Thinking') == 'Pensando' and labels.say('Still working, 12s so far') == '12 s'
    assert labels.say('My engine says hello') == 'My engine says hello'
    blocks = render_safe('Thinking ( link removed) [x](javascript:1)', known_ids=set()).blocks
    text = str(labels.blocks(blocks))
    assert 'enlace quitado' in text and 'Thinking' in text


async def test_a_function_chooses_by_user_and_the_rest_stays_english(user: User):
    seen = []
    language = {'value': 'es'}

    @glimpse.action(level='view')
    def send(urgent: bool) -> str:
        """Send."""

    @ui.page('/')
    def page():
        ui.label('Revenue')
        glimpse.attach(engine=RecordingEngine('Hi ![x](https://e.example/a.png)'), probe=False, on_action=seen.append,
                       labels=lambda: {'images_removed': '{count} fuera', 'new_chat': 'Nuevo'} if language['value'] == 'es' else {})

    await user.open('/')
    turn = await ask(panel_of(user), 'Q')
    assert panel_of(user).props['config']['labels']['new_chat'] == 'Nuevo'
    assert panel_of(user).props['config']['labels']['close'] == 'Close'
    assert turn.view()['notices'] == ['1 fuera'] and 'for safety' in turn.notices[0], 'only the browser gets the new words'

    language['value'] = 'en'
    await user.open('/')
    assert panel_of(user).props['config']['labels']['new_chat'] == 'New chat'


def test_the_docs_list_every_label():
    rows = dict(re.findall(r'^\| `(\w+)` \| (.*) \|$', (ROOT / 'docs' / 'labels.md').read_text(), re.MULTILINE))
    assert rows == {name: text.strip() for name, text in LABELS.items()}
