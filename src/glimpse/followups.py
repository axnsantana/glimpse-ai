"""Follow-up questions: short next questions shown as clickable chips under the latest answer.

The model writes them at the end of its answer, in a <follow_ups> block that the session takes out of the
text before anything reaches the browser or the history. So they cost no extra request, only a few output
tokens. An engine that writes its own prompts can send them instead with a Custom event named
FOLLOW_UPS_EVENT, whose value is a list of strings.
"""

from __future__ import annotations

import re
from typing import Any

FOLLOW_UPS_EVENT = 'glimpse.follow_ups'
DEFAULT_FOLLOW_UPS = 3
MAX_QUESTION_LENGTH = 120

_OPEN = '<follow_ups>'
_BLOCK = re.compile(r'<\s*follow_ups\s*>(.*?)(?:<\s*/\s*follow_ups\s*>|\Z)', re.IGNORECASE | re.DOTALL)
_BULLET = re.compile(r'^\s*(?:[-*\u2022]|\d+[.)])\s*')
_MARKUP = re.compile(r'[*_`#<>\[\]]')


def follow_up_rules(count: int = DEFAULT_FOLLOW_UPS) -> str:
    """The system prompt paragraph that asks for follow-up questions. Add it to your own system prompt to get them."""
    return (f'At the very end of every answer, suggest up to {count} short follow-up questions the user might ask '
            'next about this page, in their language and from their point of view, each on its own line inside a '
            'block like this:\n'
            '<follow_ups>\nWhich region grew fastest?\nHow does March compare to February?\n</follow_ups>\n'
            'Suggest only questions you could answer from this page or with your tools, and that the answer above '
            'does not already cover. Keep each under 12 words, with no ids, Markdown or citations. Write nothing '
            'after the block. If nothing useful comes to mind, leave the block out.')


def split_follow_ups(text: str, count: int = DEFAULT_FOLLOW_UPS, *, streaming: bool = False) -> tuple[str, list[str]]:
    """Take the follow-up block out of an answer. Returns the answer to show and the questions.

    While an answer streams, an unclosed block and the start of an opening tag at the very end are held back,
    so the user never sees the tag being written. With several blocks, the last one counts.
    """
    questions: list[str] = []
    for match in _BLOCK.finditer(text):
        questions = clean_follow_ups(match.group(1).splitlines(), count)
    visible = _BLOCK.sub('', text)
    tail = visible.rfind('<')
    if streaming and tail != -1 and _OPEN.startswith(re.sub(r'\s', '', visible[tail:]).lower()):
        visible = visible[:tail]
    return (visible if visible == text else visible.rstrip()), questions


def clean_follow_ups(items: Any, count: int = DEFAULT_FOLLOW_UPS) -> list[str]:
    """Plain, short, distinct questions, at most count of them. Anything else is dropped."""
    if isinstance(items, str) or not hasattr(items, '__iter__'):
        return []
    questions: list[str] = []
    for item in items:
        if not isinstance(item, str):
            continue
        question = ' '.join(_MARKUP.sub('', _BULLET.sub('', item)).split())
        if not question or len(question) > MAX_QUESTION_LENGTH:
            continue
        if question.lower() not in (known.lower() for known in questions):
            questions.append(question)
        if len(questions) >= count:
            break
    return questions
