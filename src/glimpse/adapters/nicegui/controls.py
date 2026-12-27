"""set_control: change a dropdown, switch, slider or date on the page, as the user would.

Changing a control runs the app's own on_change code, which Glimpse cannot know. It may only redraw a chart, or it
may save something. So the user is asked first, unless the developer marked the control with
glimpse.describe(element, control="allow"). control=False keeps the assistant away from it.

Free text inputs are left out, as are withheld, disabled and read-only controls.
"""

from __future__ import annotations

import asyncio
import copy
import datetime
import math
from collections.abc import Callable
from typing import Any

from nicegui.client import Client
from nicegui.element import Element

from ...actions import Action, ActionError, Undoable
from ...page import WITHHELD_VALUE, ElementSnapshot, PageContext
from . import _compat
from .view_actions import choice, element_of, show, undo_all

SETTLE = 0.3
"""Seconds to give async on_change code before the page is read again."""
MAX_LISTED = 30
"""The most options an error message lists."""
ISO_MASK = 'YYYY-MM-DD'

Parser = Callable[[Element, ElementSnapshot, Any, 'list[Any] | None'], tuple[Any, str]]
"""Turns the model's value or values into what the element takes, and how to say it to the user."""


def control_actions(client: Client, page: PageContext, allowed: Any) -> list[Action]:
    """set_control for the controls on this page that the assistant may change, or nothing."""
    if allowed is not True and 'set_control' not in (allowed or ()):
        return []
    controls = {snapshot.id: snapshot for snapshot in page.elements if _changeable(client, snapshot)}
    if not controls:
        return []

    def rules(arguments: dict[str, Any]) -> dict[str, Any]:
        snapshot = controls[arguments['element_id']]
        asks = snapshot.control != 'allow'
        return {'label': f'Set {snapshot.label or snapshot.kind}', 'level': 'change' if asks else 'view', 'confirm': asks}

    async def set_control(element_id: str, value: Any = None, values: list[Any] | None = None) -> Undoable | str:
        # An earlier action in this answer may have changed the options, and the page was read again since.
        snapshot = page.element(element_id) or controls[element_id]
        element = element_of(client, snapshot)
        if element is None or element.is_deleted or not _changeable(client, snapshot):
            raise ActionError(f'{element_id} cannot be changed any more.')
        new, shown = _parser(element)(element, snapshot, value, values)
        previous = copy.deepcopy(element.value)
        name = snapshot.label or element_id
        if new == previous:
            return f'{name} is already set to {shown}.'
        _, close = show(client, snapshot)
        element.value = new
        await asyncio.sleep(SETTLE)

        def restore() -> None:
            if element.is_deleted:
                raise ActionError(f'{name} is not on the page any more.')
            element.value = previous

        error = getattr(element, 'error', None)
        note = f' The control shows this error: {error}' if error else ''
        return Undoable(f'Set {name} to {shown}.{note}', undo_all(restore, close))

    asks = any(snapshot.control != 'allow' for snapshot in controls.values())
    return [Action(
        name='set_control',
        description='Change a control on the page, such as a dropdown, switch, slider, number or date, as the user would. '
                    'Use it only when the user asks for something the control does, such as showing one region.',
        label='Change a control', level='change' if asks else 'view', confirm=asks, function=set_control,
        parameters={'type': 'object', 'properties': {
            'element_id': choice(controls, 'control'),
            'value': {'type': ['string', 'number', 'boolean'], 'title': 'value',
                      'description': 'The new value: an option as listed in the page state, true or false for a switch '
                                     'or checkbox, a number, or a date as YYYY-MM-DD.'},
            'values': {'type': 'array', 'items': {'type': 'string'}, 'title': 'values',
                       'description': 'Instead of value, for a dropdown that takes several options: all the options to '
                                      'select. For a range of numbers or dates: the first and the last.'},
        }, 'required': ['element_id']},
        per_call=rules,
    )]


def _changeable(client: Client, snapshot: ElementSnapshot) -> bool:
    element = element_of(client, snapshot)
    if element is None or snapshot.control is False or snapshot.value == WITHHELD_VALUE:
        return False
    if snapshot.hidden_reason and snapshot.reveal is None:
        return False
    if not getattr(element, 'enabled', True) or _is_set(element, 'readonly') or _is_set(element, 'disable'):
        return False
    return _parser(element) is not None


def _is_set(element: Element, prop: str) -> bool:
    """Whether a boolean prop is on. Vue reads an empty string as true."""
    value = element.props.get(prop, False)
    return value is True or value == '' or str(value).lower() == 'true'


def _parser(element: Element) -> Parser | None:
    for name in _compat.class_names(element):
        if name in ('Select', 'Radio', 'Toggle'):
            return _choice_value
        if name in ('Switch', 'Checkbox'):
            return _switch_value
        if name in ('Slider', 'Number'):
            return _number_value
        if name == 'Range':
            return _range_value
        if name in ('Date', 'DateInput'):
            return _date_value if _date_format(element) and not _is_set(element, 'multiple') else None
    return None


def _one(value: Any, values: list[Any] | None) -> Any:
    if value is None and values and len(values) == 1:
        value = values[0]
    if value is None or (values and len(values) > 1):
        raise ActionError('This control takes one value.')
    return value


def _two(values: list[Any] | None, what: str) -> tuple[Any, Any]:
    if not values or len(values) != 2:
        raise ActionError(f'This control takes a range: pass values with the first and the last {what}.')
    return values[0], values[1]


def _choice_value(element: Element, snapshot: ElementSnapshot, value: Any, values: list[Any] | None) -> tuple[Any, str]:
    # Match on the options the model was shown, which redact= may have changed, and set the raw value behind each.
    labels, raw = snapshot.options or [], snapshot.choices or []

    def pick(wanted: Any) -> int:
        text = str(wanted).strip()
        for same in (lambda label: label == text, lambda label: label.lower() == text.lower()):
            found = [index for index, label in enumerate(labels) if same(str(label))]
            if len(found) == 1:
                break
        if len(found) > 1:
            raise ActionError(f'More than one option is called "{text}".')
        # The app may have replaced the options while an approval card was open.
        if not found or raw[found[0]] not in element.options:
            listed = ', '.join(str(label) for label in labels[:MAX_LISTED])
            more = f', and {len(labels) - MAX_LISTED} more' if len(labels) > MAX_LISTED else ''
            raise ActionError(f'There is no option "{text}". Options: {listed}{more}.')
        return found[0]

    if getattr(element, 'multiple', False):
        if values is None and value is None:
            raise ActionError('Pass the options to select in values.')
        chosen = [pick(item) for item in dict.fromkeys(values if values is not None else [value])]
        return [raw[index] for index in chosen], ', '.join(str(labels[index]) for index in chosen) or 'nothing'
    index = pick(_one(value, values))
    return raw[index], str(labels[index])


def _switch_value(element: Element, snapshot: ElementSnapshot, value: Any, values: list[Any] | None) -> tuple[Any, str]:
    value = _one(value, values)
    if not isinstance(value, bool):
        value = {'true': True, 'on': True, 'yes': True, 'false': False, 'off': False, 'no': False}.get(str(value).lower())
        if value is None:
            raise ActionError('This control takes true or false.')
    return value, 'on' if value else 'off'


def _number(element: Element, value: Any) -> float:
    try:
        if isinstance(value, bool):
            raise ValueError
        number = float(value)
    except (TypeError, ValueError):
        raise ActionError(f'"{value}" is not a number.') from None
    low, high = _limit(element, 'min'), _limit(element, 'max')
    if not math.isfinite(number) or (low is not None and number < low) or (high is not None and number > high):
        limits = ' and '.join([*([f'at least {low:g}'] if low is not None else []),
                               *([f'at most {high:g}'] if high is not None else [])])
        raise ActionError(f'The value must be {limits or "a number"}.')
    return int(number) if number.is_integer() else number


def _limit(element: Element, name: str) -> float | None:
    try:
        return float(element.props.get(name))
    except (TypeError, ValueError):
        return None


def _number_value(element: Element, snapshot: ElementSnapshot, value: Any, values: list[Any] | None) -> tuple[Any, str]:
    number = _number(element, _one(value, values))
    return number, str(number)


def _range_value(element: Element, snapshot: ElementSnapshot, value: Any, values: list[Any] | None) -> tuple[Any, str]:
    low, high = sorted(_number(element, item) for item in _two(values, 'number'))
    return {'min': low, 'max': high}, f'{low} to {high}'


def _date_format(element: Element) -> str | None:
    """The control's date mask for strftime, or None when it uses parts this does not know, such as month names."""
    picker = getattr(element, 'picker', element)
    text = str(picker.props.get('mask') or ISO_MASK)
    for token, code in (('YYYY', '%Y'), ('MM', '%m'), ('DD', '%d')):
        text = text.replace(token, code, 1)
    rest = text.replace('%Y', '').replace('%m', '').replace('%d', '')
    return None if any(character.isalpha() or character == '%' for character in rest) else text


def _date_value(element: Element, snapshot: ElementSnapshot, value: Any, values: list[Any] | None) -> tuple[Any, str]:
    written = _date_format(element)

    def parse(text: Any) -> datetime.date:
        try:
            return datetime.date.fromisoformat(str(text).strip())
        except ValueError:
            raise ActionError(f'"{text}" is not a date. Write it as YYYY-MM-DD.') from None

    picker = getattr(element, 'picker', element)
    if not _is_set(picker, 'range'):
        text = parse(_one(value, values)).strftime(written)
        return text, text
    first, last = (day.strftime(written) for day in sorted(parse(item) for item in _two(values, 'date')))
    if picker is not element:  # ui.date_input keeps a range as text.
        return f'{first} - {last}', f'{first} to {last}'
    return {'from': first, 'to': last}, f'{first} to {last}'
