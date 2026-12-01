"""The /unlinked list (see base.py for the interface)."""

from __future__ import annotations

import os
import time

from rich.text import Text

from ... import latex
from ...pdfs import DocFile
from ..dialogs import Choice, Picker
from ..style import BLUE, CORAL, GREEN, MUTED, RED, YELLOW, _ellip
from .base import Mode


class FilesMode(Mode):
    """/unlinked: documents in the library that no entry links."""
    name = "files"
    label = "unlinked"
    placeholder = "Filter documents"
    hints = "⏎ link to entry · ^o open · /arxiv /mr find online for this file · esc back"
    item_types = (DocFile,)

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

    def __init__(self, main):
        super().__init__(main)
        self._file_cand_cache: dict = {}   # rel -> best entries, for the preview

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
        initial = self.core.lib.entry_candidates_for_file(d, self.core.entries, limit=30)

        def filt(q):
            return [(e, None) for e in self.core.search(q, limit=200)[0]]

        def render(item, width=0):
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
        self.main.app.push_screen(Picker("Link to which entry?", sub, initial, filt, render,
                                    lambda it: self.core.entry_path(it[0]) and self.main.open_external(
                                        self.core.cfg.viewer, self.core.entry_path(it[0]))), done)
