"""A virtual list that renders only the visible rows — constant cost per keystroke."""

from __future__ import annotations

from typing import Any, Callable

from rich.text import Text
from textual import events
from textual.message import Message
from textual.widget import Widget


class VList(Widget):
    DEFAULT_CSS = """
    VList { height: 1fr; }
    """
    can_focus = False

    class Highlighted(Message):
        def __init__(self, vlist: "VList", item: Any):
            super().__init__()
            self.vlist, self.item = vlist, item

        @property
        def control(self):
            return self.vlist

    class Selected(Message):
        def __init__(self, vlist: "VList", item: Any):
            super().__init__()
            self.vlist, self.item = vlist, item

        @property
        def control(self):
            return self.vlist

    def __init__(self, render_fn: Callable[[Any, int], Text], *, cursor_style: str = "on #2b2b2b",
                 empty: Text | str = "", selectable: Callable[[Any], bool] | None = None, **kw):
        super().__init__(**kw)
        self.render_fn = render_fn
        self.selectable = selectable or (lambda x: True)     # e.g. headings are not
        self.cursor_style = cursor_style
        self.empty = empty
        self.items: list = []
        self._cursor = 0
        self.top = 0

    # ------------------------------------------------------------ api
    def set_items(self, items: list, cursor: int = 0, top: int = 0):
        """Replace the items; `top` keeps the scroll position (the cursor is kept visible)."""
        self.items = list(items)
        self._cursor = self._nearest(max(0, min(cursor, len(self.items) - 1)), 1) if self.items else 0
        self.top = max(0, top)
        self._scroll_to_cursor()
        self.refresh()
        self.post_message(self.Highlighted(self, self.selected))

    @property
    def cursor(self) -> int | None:
        return self._cursor if self.items else None

    @cursor.setter
    def cursor(self, i: int):
        if not self.items:
            return
        i = self._nearest(max(0, min(i, len(self.items) - 1)), 1 if i >= self._cursor else -1)
        if i != self._cursor:
            self._cursor = i
            self._scroll_to_cursor()
            self.refresh()
            self.post_message(self.Highlighted(self, self.selected))

    @property
    def selected(self):
        return self.items[self._cursor] if self.items else None

    def move(self, d: int):
        self.cursor = self._cursor + d

    def _nearest(self, i: int, d: int) -> int:
        """Row i, or the next selectable one in direction d (else the other way)."""
        for step in (d, -d):
            j = i
            while 0 <= j < len(self.items):
                if self.selectable(self.items[j]):
                    return j
                j += step
        return i

    def set_empty(self, empty):
        self.empty = empty
        if not self.items:
            self.refresh()

    # --------------------------------------------------------- render
    def _scroll_to_cursor(self):
        h = max(1, self.size.height or 20)
        if self._cursor < self.top:
            self.top = self._cursor
            if self._cursor > 0 and not self.selectable(self.items[self._cursor - 1]):
                self.top = self._cursor - 1                  # show the heading above
        elif self._cursor >= self.top + h:
            self.top = self._cursor - h + 1
        self.top = max(0, min(self.top, max(0, len(self.items) - h)))

    def on_resize(self, ev):
        self._scroll_to_cursor()

    def render(self):
        w, h = self.size.width, self.size.height
        n = len(self.items)
        if not n:
            return self.empty if isinstance(self.empty, Text) else Text(self.empty, style="#777777")
        self._scroll_to_cursor()
        bar = n > h
        rw = w - 2 if bar else w
        if bar:
            thumb_h = max(1, h * h // n)
            thumb_top = (h - thumb_h) * self.top // max(1, n - h)
        lines = []
        for row, i in enumerate(range(self.top, min(self.top + h, n))):
            t = self.render_fn(self.items[i], rw)
            if t.cell_len > rw:
                t.truncate(rw - 1)
                t.append("…", style="#777777")
            if i == self._cursor:
                t.pad_right(rw - t.cell_len)
                t.stylize(self.cursor_style)
            if bar:
                t.pad_right(rw - t.cell_len + 1)
                on = thumb_top <= row < thumb_top + thumb_h
                t.append("┃" if on else "│", style="#5a5a5a" if on else "#262626")
            lines.append(t)
        return Text("\n").join(lines)

    # ---------------------------------------------------------- mouse
    def on_mouse_scroll_down(self, ev: events.MouseScrollDown):
        self._scroll(3)
        ev.stop()

    def on_mouse_scroll_up(self, ev: events.MouseScrollUp):
        self._scroll(-3)
        ev.stop()

    def _scroll(self, d: int):
        h = max(1, self.size.height)
        self.top = max(0, min(self.top + d, max(0, len(self.items) - h)))
        if self._cursor < self.top:
            self.cursor = self.top
        elif self._cursor >= self.top + h:
            self.cursor = self.top + h - 1
        self.refresh()

    def on_click(self, ev: events.Click):
        i = self.top + ev.y
        if 0 <= i < len(self.items):
            self.cursor = i
            if ev.chain >= 2:
                self.post_message(self.Selected(self, self.selected))
