"""The /mismatches list (see base.py for the interface)."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

from rich.console import Group
from rich.text import Text

from ... import latex
from ...mismatches import Accepted, Checker, Mismatch, read_pages
from ..dialogs import Choice
from ..style import BLUE, CORAL, GREEN, MUTED, RED, YELLOW, _ellip
from .base import ReviewMode, background


def _accepted_path() -> str:
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                        "bibrb", "mismatches-ok.json")


class MismatchesMode(ReviewMode):
    """/mismatches: linked PDFs that seem to be a different paper than their entry."""
    name = "mismatches"
    label = "mismatches"
    placeholder = "Filter entries"
    hints = "⏎ fix (move / relink / unlink / not a mismatch) · ^o open PDF · ^s skip · del delete entry · esc back"
    item_types = (Mismatch,)
    attr = "mismatch_rows"
    order = {"mismatch": 0}

    def __init__(self, main):
        super().__init__(main)
        self.mismatch_rows: list[Mismatch] = []
        self.accepted = Accepted(_accepted_path())

    def text_of(self, p, entry):
        return p.key + " " + entry.title + " " + p.rel

    def sort_key(self, p):
        return (p.reason != "arxiv", not p.suggestion, p.key.lower())

    def empty_text(self):
        return "checking…" if self.main.busy_msg else "no mismatches"

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        e = self.core.bib.by_key.get(x.key)
        t.append("✗ " if x.reason == "arxiv" else "? ", style=RED if x.reason == "arxiv" else YELLOW)
        t.append(f"{_ellip(x.key, 16):<16} ", style=CORAL)
        half = max(20, (width - 24) // 2)
        t.append(f"{_ellip(latex.to_text(e.title) if e else '', half):<{half}}")
        t.append(" ⟷ ", style=MUTED)
        t.append(os.path.basename(x.rel), style=MUTED)
        if x.suggestion:
            t.append(f"  → {x.suggestion}", style=f"bold {GREEN}")
        return t

    def preview(self, x):
        by = self.core.bib.by_key
        e = by.get(x.key)
        t = Text()
        t.append(("arXiv number differs" if x.reason == "arxiv" else "the PDF does not look like this paper") + "\n",
                 style=f"bold {RED if x.reason == 'arxiv' else YELLOW}")
        t.append(x.detail + "\n", style=MUTED)
        t.append("file  ", style=MUTED)
        t.append(x.rel + "\n", style=YELLOW)
        s = by.get(x.suggestion)
        if s is not None:
            t.append("\nthe PDF seems to be  ", style=MUTED)
            t.append(s.key, style=f"bold {GREEN}")
            t.append(f"  {latex.short_authors(s.last_names)} {s.year}  {latex.to_text(s.title)}\n", style=GREEN)
            if s.files:
                t.append(f"  (which links {', '.join(s.files)})\n", style=MUTED)
        t.append("\nbeginning of the PDF:\n", style=MUTED)
        t.append(x.page + "\n", style=BLUE)
        t.append("\nthe entry:\n", style=MUTED)
        return Group(t, self.main.preview_entry(e)) if e else t

    def open(self, x):
        self.main.open_external(self.core.cfg.viewer, x.path)
        return True

    def primary(self, x):
        by = self.core.bib.by_key
        e = by.get(x.key)
        if e is None:
            return
        s = by.get(x.suggestion)
        only = len(e.files) == 1
        choices = []
        if s is not None:
            if only:
                choices.append((f"Move the PDF to {s.key} (link it there, unlink it from {x.key})", "move"))
            else:
                choices.append((f"Link the PDF to {s.key} as well", "link-s"))
        choices.append((f"Link another document to {x.key}…", "relink"))
        if only:
            choices.append((f"Unlink the PDF from {x.key} (the file stays)", "unlink"))
        choices += [("Open the PDF", "open"), ("Not a mismatch (don't report it again)", "ok"), ("Cancel", None)]
        head = Text()
        head.append(f"{x.key}  ", style=f"bold {CORAL}")
        head.append(latex.to_text(e.title) + "\n", style="")
        head.append(f"{x.rel}\n", style=YELLOW)
        head.append(x.detail, style=MUTED)
        if s is not None and s.files:
            head.append(f"\n{s.key} now links {', '.join(s.files)}: that link is replaced.", style=YELLOW)

        def done(c):
            if c is None:
                return
            if c == "open":
                self.open(x)
            elif c == "ok":
                self.accepted.add(x)
                self.remove(self.attr, x)
            elif c == "relink":
                self.main.action_link()
            elif c in ("move", "link-s", "unlink"):
                self._apply(x, c, s)
        self.main.app.push_screen(Choice("Mismatch", head, choices), done)

    def _apply(self, x: Mismatch, what: str, s):
        d = self.core.lib.by_rel.get(x.rel)
        try:
            if what in ("move", "link-s"):
                if d is None:
                    raise ValueError(f"{x.rel} is no longer in the library")
                self.core.link(s.key, d)
            if what in ("move", "unlink"):
                self.core.unlink(x.key)
        except Exception as ex:  # noqa: BLE001
            self.main.notify(str(ex), title="could not change papers.bib", severity="error", timeout=8)
            return
        self.mismatch_rows = [r for r in self.mismatch_rows if r is not x]
        self.main.after_change()
        msg = {"move": f"{os.path.basename(x.rel)} → {s.key if s else ''} (unlinked from {x.key})",
               "link-s": f"{os.path.basename(x.rel)} → {s.key if s else ''}",
               "unlink": f"unlinked {os.path.basename(x.rel)} from {x.key}"}[what]
        self.main.notify(msg, title="papers.bib", timeout=5)

    # --- the check, in the background --------------------------------------------------
    def start(self, arg: str = ""):
        keys = {e.key for e in self.core.search(arg, limit=1_000_000)[0]} if arg.strip() else None
        pairs = [(e, d) for e, d in self.core.linked_documents() if keys is None or e.key in keys]
        if not pairs:
            self.main.notify("no linked documents to check", timeout=3)
            return
        self.mismatch_rows = []
        self.main.set_mode(self.name, "")
        self.main.busy_msg = f"Reading 0/{len(pairs)} PDFs…"
        self._worker(pairs)

    @background(exclusive=True, group="mismatches")
    def _worker(self, pairs):
        checker = Checker(self.core.entries)
        found, unreadable, n = [], 0, len(pairs)

        def read(pair):
            e, d = pair
            return read_pages(d.path, Checker.pages_for(e, d.rel))
        with ThreadPoolExecutor(8) as ex:
            for i, ((e, d), raw) in enumerate(zip(pairs, ex.map(read, pairs))):
                if not Checker.readable(raw):
                    unreadable += d.path.lower().endswith(".pdf")
                    continue
                m = checker.check(e, d.rel, d.path, raw)
                if m is not None and m not in self.accepted:
                    found.append(m)
                if i % 50 == 49:
                    self.main.app.call_from_thread(self._progress, list(found), f"Reading {i + 1}/{n} PDFs…")
        self.main.app.call_from_thread(self._done, found, n, unreadable)

    def _progress(self, found, msg):
        self.mismatch_rows = found
        if self.main.busy_msg:
            self.main.busy_msg = msg
        if self.main.mode == self.name and not self.main.input.value.startswith("/"):
            self.main.refresh_list(stay=True)

    def _done(self, found, n, unreadable):
        self.main.busy_msg = ""
        self.mismatch_rows = found
        if self.main.mode == self.name:
            self.main.refresh_list(stay=True)
        self.main.notify(f"{len(found)} possible mismatches among {n} linked documents"
                         + (f" · {unreadable} PDFs without usable text (scans) not checked" if unreadable else ""),
                         title="mismatches", timeout=8)
