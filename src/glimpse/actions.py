"""Actions: functions the assistant may call to change the page, not just read it (ACT-1).

Actions are off unless the developer passes them to attach(). Each one has a level, set by
the developer and never by the model:

- "view" changes only what the user sees. It runs without asking.
- "change" runs app code that changes app state. It asks the user first, by default.
- "consequential" writes or sends something outside the page. It always asks.

The confirmation step lives inside the tool that engines receive, so no engine, including
a custom one, can call an action without it. See docs/actions.md.
"""

from __future__ import annotations

import enum
import inspect
import types
import typing
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Literal

LEVELS = ('view', 'change', 'consequential')
BUILTIN_VIEW_ACTIONS = ('filter_table', 'sort_table', 'clear_table_filters', 'zoom_chart', 'set_series_visible',
                        'zoom_map', 'open_section', 'search_table', 'set_control')
"""The built-in actions an adapter offers with view_actions=True. The NiceGUI adapter builds them per page. All run
without asking, except set_control on a control the developer has not marked as changing only the view."""
SCRATCH_PAD_ACTIONS = ('pad_chart', 'pad_table', 'pad_text', 'pad_remove')
"""Built-in actions for the scratch pad, offered when the page has one."""
MAX_DESCRIBED = 200
"""Characters of one argument in the conversation history."""
Level = Literal['view', 'change', 'consequential']

_SCALARS = MappingProxyType({
    str: {'type': 'string'},
    int: {'type': 'integer'},
    float: {'type': 'number'},
    bool: {'type': 'boolean'},
})


@dataclass(frozen=True)
class Undoable:
    """Return this from an action to offer the user an Undo button for it.

    :param result: what the model is told, as the action's result
    :param undo: puts things back. It runs in the page, like the action, when the user clicks Undo
    """

    result: Any
    undo: Callable[[], Any]


class ActionError(Exception):
    """Raise from an action to tell the model, and the user, why it could not be done. The message is shown."""


@dataclass(frozen=True)
class Action:
    """A function the assistant may call, with the schema and rules Glimpse derived from it."""

    name: str
    description: str
    label: str
    level: Level
    confirm: bool
    function: Callable[..., Any]
    parameters: dict[str, Any]
    available: bool | Callable[[], bool] = True
    per_call: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    """Changes the label, level or confirm for one call, from its checked arguments. Built-in actions use it when
    what one tool does depends on the element it is called for. The model has no say in it."""

    def for_call(self, arguments: dict[str, Any]) -> Action:
        """The action with the label and rules that apply to this one call."""
        if self.per_call is None:
            return self
        return replace(self, per_call=None, **self.per_call(arguments))

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        """Call the function directly, as app code would. No confirmation: that applies to the assistant only."""
        return self.function(*args, **kwargs)

    def is_available(self) -> bool:
        return bool(self.available() if callable(self.available) else self.available)

    def summary(self, arguments: dict[str, Any]) -> list[tuple[str, str]]:
        """The arguments as the user sees them on the approval card, in the order of the signature."""
        properties = self.parameters.get('properties', {})
        return [(properties[name].get('title', name), _show(value)) for name, value in arguments.items()
                if name in properties]


ACTION_STATUSES = ('done', 'undone', 'declined', 'expired', 'failed', 'unavailable', 'limit')


@dataclass(frozen=True)
class ActionRecord:
    """What happened when the assistant called one action. The panel, the inspector and on_action get it."""

    name: str
    label: str
    level: str
    arguments: dict[str, Any]
    status: str
    """done, undone (by the user, from the panel), declined (by the user), expired (no answer in time), failed,
    unavailable or limit (too many actions)."""
    confirmed: bool = False
    """True when the user approved it on the card."""
    result: str = ''
    """What the action returned, or why it did not run."""
    undoable: bool = False
    """True when the user can undo it from the panel. Set to False once undone."""
    target: str = ''
    """For a built-in action, the name of the element it was called for, as the user knows it. The arguments hold its id."""

    def describe(self) -> str:
        """One line for the conversation history, so later answers know what was done."""
        arguments = ', '.join(f'{name}={_cut(_show(value))}' for name, value in self.arguments.items())
        outcome = {'done': 'done', 'undone': 'undone by the user', 'declined': 'declined by the user',
                   'expired': 'not approved in time',
                   'failed': 'failed', 'unavailable': 'not available', 'limit': 'not run, too many actions'}
        return f'{self.name}({arguments}): {outcome.get(self.status, self.status)}'


_NOTE_START = '[Actions in this answer:'


def actions_note(records: Collection[ActionRecord]) -> str:
    """The line the history keeps after an answer, so later answers know what was done. Empty without actions."""
    return f'\n{_NOTE_START} {"; ".join(record.describe() for record in records)}]' if records else ''


def strip_actions_note(text: str, *, streaming: bool = False) -> str:
    """Take out a note a model wrote itself, copying the ones it saw in the history. The user never sees those.

    While an answer streams, an unfinished note and the start of one at the very end are held back.
    """
    start = text.find(_NOTE_START)
    while start != -1:
        depth, end = 0, None
        for index in range(start, len(text)):
            depth += {'[': 1, ']': -1}.get(text[index], 0)
            if depth == 0:
                end = index + 1
                break
        if end is None:  # Never closed: what the note says ends with its line, unless more of it is still to come.
            newline = text.find('\n', start)
            end = len(text) if streaming or newline == -1 else newline
        text = text[:start].rstrip() + text[end:]
        start = text.find(_NOTE_START)
    if streaming:
        tail = text.rfind('[')
        if tail != -1 and _NOTE_START.startswith(text[tail:]):
            text = text[:tail]
    return text


def action(
    function: Callable[..., Any] | None = None,
    *,
    name: str | None = None,
    description: str | None = None,
    label: str | None = None,
    level: Level = 'change',
    confirm: bool | None = None,
    available: bool | Callable[[], bool] = True,
) -> Any:
    """Let the assistant call this function to act on the page. Use as @glimpse.action or @glimpse.action(...).

    The tool's arguments come from the type hints: str, int, float, bool, Literal, Enum, list of those,
    and Optional. The description comes from the docstring. Write it for the model: say what the action
    does and when to use it.

    :param name: the tool name the model sees. Default: the function name
    :param description: what the action does. Default: the docstring
    :param label: what the user sees on the approval card and in the record. Default: from the name
    :param level: "view", "change" or "consequential". See glimpse.actions
    :param confirm: ask the user before running. Default: False for "view", True otherwise. Always True
        for "consequential"
    :param available: False hides the action. A function decides on each question, for example per user
    :return: an Action, which can still be called like the function
    """

    def wrap(function: Callable[..., Any]) -> Action:
        if level not in LEVELS:
            raise ValueError(f'level must be one of {LEVELS}, got {level!r}.')
        if level == 'consequential' and confirm is False:
            raise ValueError('A consequential action always asks the user. Use level="change" for one that '
                             'may run without asking.')
        tool_name = name or function.__name__
        if not tool_name.replace('_', '').isalnum() or not tool_name[0].isalpha():
            raise ValueError(f'Action name {tool_name!r} must start with a letter and use only letters, '
                             'digits and underscores.')
        text = description if description is not None else inspect.getdoc(function) or ''
        if not text.strip():
            raise ValueError(f'Action {tool_name} needs a description, so the model knows when to use it. '
                             'Add a docstring, or pass description=.')
        return Action(
            name=tool_name,
            description=text.strip(),
            label=label or tool_name.replace('_', ' ').capitalize(),
            level=level,
            confirm=True if level == 'consequential' else (level != 'view' if confirm is None else confirm),
            function=function,
            parameters=schema_of(function),
            available=available,
        )

    return wrap(function) if function is not None else wrap


def schema_of(function: Callable[..., Any]) -> dict[str, Any]:
    """A JSON schema for the function's arguments, from its type hints. Fails at setup on a type it cannot express."""
    signature = inspect.signature(function)
    try:
        hints = typing.get_type_hints(function)
    except Exception as error:
        raise TypeError(f'Could not read the type hints of {function.__name__}: {error}') from error
    properties: dict[str, Any] = {}
    required: list[str] = []
    for parameter in signature.parameters.values():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            raise TypeError(f'{function.__name__}: actions cannot take *args or **kwargs.')
        if parameter.name not in hints:
            raise TypeError(f'{function.__name__}: argument {parameter.name} needs a type hint, so the model knows '
                            'what to send.')
        schema, optional = _schema_of_type(hints[parameter.name], f'{function.__name__}({parameter.name})')
        schema = {**schema, 'title': parameter.name.replace('_', ' ')}
        if parameter.default is not parameter.empty:
            if parameter.default is not None:
                schema['default'] = parameter.default.value if isinstance(parameter.default, enum.Enum) \
                    else parameter.default
        elif not optional:
            required.append(parameter.name)
        properties[parameter.name] = schema
    result: dict[str, Any] = {'type': 'object', 'properties': properties}
    if required:
        result['required'] = required
    return result


def _schema_of_type(hint: Any, where: str) -> tuple[dict[str, Any], bool]:
    """The schema for one hint, and whether None is allowed."""
    origin = typing.get_origin(hint)
    if origin in (typing.Union, types.UnionType):
        options = [option for option in typing.get_args(hint) if option is not type(None)]
        if len(options) != 1:
            raise TypeError(f'{where}: only Optional[X] unions are supported, got {hint}.')
        return _schema_of_type(options[0], where)[0], True
    if origin is Literal:
        values = list(typing.get_args(hint))
        kinds = {type(value) for value in values}
        if len(kinds) != 1 or next(iter(kinds)) not in _SCALARS:
            raise TypeError(f'{where}: Literal values must all be str, int, float or bool.')
        return {**_SCALARS[next(iter(kinds))], 'enum': values}, False
    if origin in (list, tuple, set, frozenset) or hint in (list, tuple):
        arguments = [argument for argument in typing.get_args(hint) if argument is not Ellipsis]
        if len(arguments) != 1:
            raise TypeError(f'{where}: a list needs one item type, such as list[str].')
        return {'type': 'array', 'items': _schema_of_type(arguments[0], where)[0]}, False
    if isinstance(hint, type) and issubclass(hint, enum.Enum):
        values = [member.value for member in hint]
        kinds = {type(value) for value in values}
        if len(kinds) != 1 or next(iter(kinds)) not in _SCALARS:
            raise TypeError(f'{where}: Enum values must all be str, int, float or bool.')
        return {**_SCALARS[next(iter(kinds))], 'enum': values}, False
    if hint in _SCALARS:
        return dict(_SCALARS[hint]), False
    raise TypeError(f'{where}: type {hint} is not supported. Use str, int, float, bool, Literal, Enum, a list of '
                    'those, or Optional.')


def convert_arguments(action: Action, arguments: dict[str, Any]) -> dict[str, Any]:
    """Turn checked JSON values into what the function expects, such as Enum members."""
    hints = typing.get_type_hints(action.function)
    converted = dict(arguments)
    for name, value in arguments.items():
        hint = hints.get(name)
        if typing.get_origin(hint) in (typing.Union, types.UnionType):
            hint = next((option for option in typing.get_args(hint) if option is not type(None)), hint)
        if isinstance(hint, type) and issubclass(hint, enum.Enum):
            converted[name] = hint(value)
        elif hint is float and isinstance(value, int):
            converted[name] = float(value)
    return converted


def _cut(text: str) -> str:
    return text if len(text) <= MAX_DESCRIBED else f'{text[:MAX_DESCRIBED]}…'


def _show(value: Any) -> str:
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, enum.Enum):
        value = value.value
    if isinstance(value, (list, tuple)):
        return ', '.join(_show(item) for item in value)
    return str(value)
