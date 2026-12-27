"""What a user said about one answer, for the developer's on_feedback function."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

RATINGS = ('up', 'down')
MAX_COMMENT_CHARS = 2000


@dataclass(frozen=True)
class Feedback:
    """A thumbs up or down on one answer.

    on_feedback gets one as soon as the user presses a thumb. It gets another with the same id if they then add a
    comment or change their mind, so keep the latest for each id.
    """

    id: str
    """The same for everything said about one answer, and different for every answer."""
    rating: Literal['up', 'down']
    question: str
    """The question as the model got it, after redact=."""
    answer: str
    """The answer as the model wrote it, in Markdown. Treat it as untrusted text if you show it."""
    comment: str = ''
    """What the user added, after redact=. Empty if nothing."""
    path: str = ''
    """The path of the page the question was asked on, after redact=."""
