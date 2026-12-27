"""Every use of undocumented NiceGUI APIs lives in this file (NFR-7). See docs/nicegui-internals.md.

Glimpse uses no private NiceGUI attributes. Element props, classes and style are read through the public
`element.props`, `element.classes` and `element.style`, which return the same objects as the private ones.

The tests run against the pinned minimum version and NiceGUI pre-releases, so a change
here shows up as a test failure, not as an assistant that silently sees less.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from nicegui.element import Element
from nicegui.slot import Slot


def has_slot_context() -> bool:
    """Whether this code runs while a page is being built. ui.context would create a client as a side effect."""
    return bool(Slot.get_stack())


def children_of(element: Element) -> Iterator[Element]:
    for slot in element.slots.values():
        yield from slot.children


def previous_sibling(element: Element) -> Element | None:
    parent = element.parent_slot
    if parent is None:
        return None
    children = parent.children
    try:
        index = children.index(element)
    except ValueError:
        return None
    return children[index - 1] if index > 0 else None


def class_names(element: Element) -> list[str]:
    """Class names from most to least specific. Dispatching on names means no optional import is forced."""
    return [cls.__name__ for cls in type(element).__mro__]


def page_url(client: Any) -> str:
    """The path only. Query strings often hold tokens and identifiers."""
    return re.split(r'[?#]', page_key(client), maxsplit=1)[0] or '/'


def page_key(client: Any) -> str:
    """The path with its query, to tell pages apart in this server's memory. Never send or save it."""
    base = client.page.path
    current = getattr(getattr(client, 'sub_pages_router', None), 'current_path', None)
    # The router has the whole path, such as /customer/7 on the page "/customer/{id}". Without a request it says "/".
    return base if not current or (current == '/' and '{' not in base) else current


def tab_storage(element: Element) -> Any:
    """NiceGUI's per-tab storage for the element's client, or None when it is shared or persistent.

    app.storage.tab is server memory for one browser tab, which keeps a conversation private to it. With
    NICEGUI_REDIS_URL set, NiceGUI keeps it in Redis instead, shared between servers and kept for days, so Glimpse
    does not put page data there. Call it once the client is connected.
    """
    from nicegui import app
    from nicegui.storage import Storage

    if getattr(Storage, 'redis_url', None):
        return None
    with element:
        return app.storage.tab
