"""The lists ("modes") of the main screen.

Each list (find, duplicates, eprints, …) is a small class implementing one interface:
its rows (`items`), how a row looks (`render`), the preview (`preview`), and what Enter,
^s, /all and ^o do.  The main screen keeps what is shared (layout, prompt, commands,
git, editing, downloads) and asks the current mode for the rest.
"""

from __future__ import annotations

from functools import partial, wraps

from ... import latex


def background(group: str, exclusive: bool = False):
    """Run a mode method in a background thread (like Textual's @work(thread=True), which only
    works on widgets): the worker belongs to the main screen."""
    def deco(fn):
        @wraps(fn)
        def start(self, *args, **kwargs):
            return self.main.run_worker(partial(fn, self, *args, **kwargs), thread=True, group=group,
                                        exclusive=exclusive)
        return start
    return deco


class Mode:
    name = ""                    # id, e.g. "find"
    label = ""                   # chip in front of the prompt
    placeholder = ""             # prompt placeholder
    hints = ""                   # hint line under the prompt
    item_types: tuple = ()       # the kinds of rows this mode shows
    remember_input = False       # keep the filter text when leaving and coming back

    def __init__(self, main):
        self.main = main

    @property
    def core(self):
        return self.main.core

    # --- the interface; defaults do nothing -------------------------------------------
    def items(self, q: str) -> tuple[list, int]:
        return [], 0

    def render(self, x, width: int):
        return None

    def preview(self, x):
        return None

    def primary(self, x):
        pass

    def skip(self, x) -> bool:
        return False

    def accept_all(self, arg: str):
        self.main.notify("/all works in the review lists: /check autolink, /check identify, /check duplicates, /check arxivids, "
                         "/check published, /check updates", timeout=5)

    def open(self, x) -> bool:
        return False

    def empty_text(self) -> str:
        return "no matches"

    # --- helpers ---------------------------------------------------------------------
    @staticmethod
    def terms(q: str) -> list[str]:
        return latex.normalize(q).split()

    def remove(self, attr: str, x) -> bool:
        """Drop row `x` from the list attribute `attr` and redraw in place."""
        setattr(self, attr, [r for r in getattr(self, attr) if r is not x])
        self.main.refresh_list(stay=True)
        return True


class ReviewMode(Mode):
    """A list of per-entry proposals with a status (eprints, published, versions): rows are
    filtered by key and title and ordered by status; results arrive from a background job."""
    attr = ""                    # name of the list attribute
    order: dict = {}             # status -> rank (lower first)

    def rows(self) -> list:
        return getattr(self, self.attr)

    def text_of(self, p, entry) -> str:
        return p.key + " " + entry.title

    def sort_key(self, p):
        return self.order[p.status]

    def items(self, q):
        by = self.core.bib.by_key
        terms = self.terms(q)
        rows = sorted((p for p in self.rows() if p.key in by
                       and all(t in latex.normalize(self.text_of(p, by[p.key])) for t in terms)),
                      key=self.sort_key)
        return rows, len(rows)

    def skip(self, x) -> bool:
        return self.remove(self.attr, x)

    def merge_results(self, updates: list, msg: str | None = None):
        """Replace rows by their (newer) results, matched by key; redraw in place."""
        idx = {p.key: i for i, p in enumerate(self.rows())}
        rows = self.rows()
        for u in updates:
            if u.key in idx:
                rows[idx[u.key]] = u
        if msg and self.main.busy_msg:
            self.main.busy_msg = msg
        if self.main.mode == self.name and not self.main.input.value.startswith("/"):
            self.main.refresh_list(stay=True)
