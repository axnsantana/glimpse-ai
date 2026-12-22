"""What the engines that run someone else's agent framework share: the tool budget and safe error messages."""

from __future__ import annotations

import logging

from ..engine import EngineError
from ..tokens import estimate_tokens, truncate_to_tokens
from .direct import MAX_TOOL_RESULT_TOKENS, google_auth_error

log = logging.getLogger('glimpse')


class ToolBudget:
    """What is left of one request's budget for tool results, shared by every tool call in it."""

    def __init__(self, remaining: int) -> None:
        self.remaining = remaining

    def fit(self, content: str) -> str:
        content = truncate_to_tokens(content, min(MAX_TOOL_RESULT_TOKENS, max(self.remaining, 0)), estimate_tokens,
                                     '\n[result truncated to fit the budget]')
        self.remaining -= estimate_tokens(content)
        return content

    def take(self, cost: int) -> bool:
        """Spend cost tokens on images, if they fit in what is left."""
        if cost > self.remaining:
            return False
        self.remaining -= cost
        return True


def safe_error(error: Exception, framework: str) -> EngineError | None:
    """A message for the end user, from the errors the model SDKs under an agent framework raise.

    A framework may wrap the SDK's error in its own, so the errors that caused this one count too.
    """
    if (safe := google_auth_error(error)) is not None:
        return safe
    current: BaseException | None = error
    while current is not None:
        code = getattr(current, 'code', None)
        if not isinstance(code, int):
            code = getattr(current, 'status_code', None)
        if isinstance(code, int):
            from ._google import api_error_message

            log.error('The %s agent failed with status %s: %s', framework, code, error)
            return EngineError(api_error_message(code, str(current)))
        current = current.__cause__
    return None
