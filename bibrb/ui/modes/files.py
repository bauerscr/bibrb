"""The /check unlinked list (see base.py for the interface)."""

from __future__ import annotations

import os
from dataclasses import dataclass
import time

from rich.text import Text

from ... import latex
from ...pdfs import DocFile
from ..dialogs import Choice, Picker
from ..style import BLUE, CORAL, GREEN, MUTED, RED, YELLOW, _ellip
from .base import Mode


@dataclass
class SearchRow:
    """A row of the "Link to which entry?" list that searches online instead."""
    source: str          # "mr" or "arxiv"
    query: str


class FilesMode(Mode):
    """/check unlinked: documents in the library that no entry links."""
    name = "files"
    label = "unlinked"
    placeholder = "Filter documents"
    hints = "⏎ link to an entry or search MathSciNet / arXiv · ^o open · del to the trash · esc back"
    item_types = (DocFile,)

    def __init__(self, main):
        super().__init__(main)
        self.came_from: tuple[str, int] | None = None   # (document, cursor) while /mr or /arxiv adds for it
        self._file_cand_cache: dict = {}   # rel -> best entries, for the preview

    def back(self):
        """Return from an /mr or /arxiv search started here, at the same place in the list
        (on the next document if this one got linked)."""
        rel, cursor = self.came_from
        self.came_from = None
        self.main.set_mode(self.name)
        items = self.main.items
        idx = next((i for i, d in enumerate(items) if d.rel == rel), None)
        if items:
            self.main.results.cursor = idx if idx is not None else min(cursor, len(items) - 1)

    def items(self, q):
        files = sorted(self.core.unlinked_files(), key=lambda d: (d.folder != "", d.rel.lower()))
        terms = self.terms(q)
        rows = [d for d in files if all(t in d.normrel for t in terms)]
        return rows, len(rows)

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        t.append("⇣ " if x.folder == "" else "  ", style=YELLOW)
        t.append(x.rel, style="" if x.folder else YELLOW)
        return t

    def preview(self, x):
        return self.preview_file(x)

    def primary(self, x):
        self.pick_entry_for_file(x)

    def open(self, x):
        self.main.open_external(self.core.cfg.viewer, x.path)
        return True

    def preview_file(self, d: DocFile):
        t = Text()
        t.append(d.name + "\n", style="bold")
        try:
            stt = os.stat(d.path)
            t.append(f"{d.rel}\n{stt.st_size / 1e6:.1f} MB · {time.strftime('%Y-%m-%d', time.localtime(stt.st_mtime))}\n",
                     style=MUTED)
        except OSError:
            pass
        if d.folder == "":
            t.append("in library root — will be moved to papers/ when linked\n", style=YELLOW)
        if d.arxiv:
            t.append(f"arXiv id in name: {d.arxiv}\n", style=CORAL)
        t.append("\nBest matching entries (⏎ to choose):\n", style=MUTED)
        if d.rel not in self._file_cand_cache:
            self._file_cand_cache[d.rel] = self.core.lib.entry_candidates_for_file(d, self.core.entries, limit=6)
        for e, s in self._file_cand_cache[d.rel]:
            st = self.core.status[e.key]
            t.append(f" {s:3.0f} ", style=GREEN if s >= 90 else MUTED)
            t.append({"ok": "● ", "missing": "✗ ", "none": "○ "}[st],
                     style={"ok": GREEN, "missing": RED, "none": "#555555"}[st])
            t.append(f"{latex.short_authors(e.last_names)} {e.year}  ", style=BLUE)
            t.append(f"{e.title}\n")
        t.append("\nNo match? /arxiv or /mr searches online using the file name.", style=MUTED)
        return t

    def pick_entry_for_file(self, d: DocFile):
        # first the two online searches, then the best matching entries
        searches = [SearchRow("mr", self.core.query_for_file(d, "mr")),
                    SearchRow("arxiv", self.core.query_for_file(d, "arxiv"))]
        initial = searches + self.core.lib.entry_candidates_for_file(d, self.core.entries, limit=30)

        def filt(q):
            return [SearchRow("mr", q), SearchRow("arxiv", q)] + [(e, None) for e in self.core.search(q, limit=200)[0]]

        def start(items):
            """The best entry if it is convincing (or anything found by typing), else the first search."""
            entries = [i for i, x in enumerate(items) if not isinstance(x, SearchRow)]
            if entries and (items[entries[0]][1] is None or items[entries[0]][1] >= 75):
                return entries[0]
            return 0

        def render(item, width=0):
            if isinstance(item, SearchRow):
                t = Text(no_wrap=True, overflow="ellipsis")
                t.append("  → ", style=CORAL)
                t.append(f"Search {'MathSciNet' if item.source == 'mr' else 'arXiv'}:  ", style=f"bold {CORAL}")
                t.append(item.query or "(edit the query)", style=MUTED)
                return t
            e, s = item
            st = self.core.status[e.key]
            t = Text(no_wrap=True, overflow="ellipsis")
            t.append(f"{s:3.0f} " if s is not None else "    ", style=GREEN if (s or 0) >= 90 else MUTED)
            t.append({"ok": "● ", "missing": "✗ ", "none": "○ "}[st],
                     style={"ok": GREEN, "missing": RED, "none": "#555555"}[st])
            t.append(f"{_ellip(latex.short_authors(e.last_names), 22):<22} ", style=BLUE)
            t.append(f"{e.year:>4}  ", style=MUTED)
            t.append(e.title)
            return t

        def done(item):
            if item is None:
                return
            if isinstance(item, SearchRow):
                self.main.start_online(item.source, item.query)       # adds and links for this file
                return
            e = item[0]
            if self.core.status[e.key] == "ok":
                self.main.app.push_screen(
                    Choice("Replace existing file?",
                           Text(f"{e.key} already links {', '.join(e.files)}"),
                           [("Replace", True), ("Cancel", False)]),
                    lambda ok: ok and self.main._do_link(e, d))
            else:
                self.main._do_link(e, d)

        sub = Text.assemble(("file  ", MUTED), (d.rel, YELLOW))
        def open_(it):
            if isinstance(it, SearchRow):
                self.main.open_external(self.core.cfg.viewer, d.path)
            elif self.core.entry_path(it[0]):
                self.main.open_external(self.core.cfg.viewer, self.core.entry_path(it[0]))

        self.main.app.push_screen(Picker("Link to which entry?", sub, initial, filt, render, open_, start,
                                         hint="⏎ link to the entry, or search online · type to search all entries"
                                              " · ^o open · esc cancel"), done)
