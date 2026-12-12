"""The /cites list (see base.py for the interface)."""

from __future__ import annotations

import json
import os
import re

from rich.console import Group
from rich.text import Text

from ... import cites, latex
from ..dialogs import Choice
from ..style import CORAL, GREEN, MUTED, RED, YELLOW, _ellip
from .base import Mode

ARXIV_KEY = re.compile(r"^(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?$")
MR_KEY = re.compile(r"^MR\d+$")


def _last_path() -> str:
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "bibrb", "cites.json")


def query_for_key(key: str) -> tuple[str, str]:
    """(source, query) to look up a cited key that papers.bib lacks."""
    if MR_KEY.match(key):
        return "mr", key
    if ARXIV_KEY.match(key):
        return "arxiv", key
    # e.g. "BauerschmidtBodineau2019", "bauerschmidt-bodineau:19", "BBD24"
    words = re.findall(r"[A-Z]?[a-z]{3,}|\d{4}", re.sub(r"([a-z])([A-Z])", r"\1 \2", key))
    names = [w for w in words if not w.isdigit()][:3]
    years = [w for w in words if w.isdigit()]
    return "mr", " ".join([f"au:{n}" for n in names] + ([f"y:{years[0]}"] if years else []))


class CitesMode(Mode):
    """/cites <file.tex | folder>: the bibliography of a LaTeX project."""
    name = "cites"
    label = "cites"
    placeholder = "Filter cited keys"
    hints = "⏎ missing: search MathSciNet / arXiv · found: open PDF · /cites again rewrites the .bib · esc back"
    item_types = (cites.Cited,)

    def __init__(self, main):
        super().__init__(main)
        self.project: cites.Project | None = None
        self.came_from: tuple[str, int] | None = None   # (key, cursor) while /mr or /arxiv looks it up

    # --- rows ------------------------------------------------------------------------
    def items(self, q):
        if self.project is None:
            return [], 0
        terms = self.terms(q)
        rows = [c for c in self.project.cited if all(t in latex.normalize(c.key) for t in terms)]
        rows.sort(key=lambda c: c.found)                     # missing first, then the order cited
        return rows, len(rows)

    def empty_text(self):
        return "no \\cite in this project" if self.project else "/cites <file.tex or folder>"

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        e = self.core.bib.by_key.get(x.key)
        if e is None:
            t.append("✗ ", style=RED)
            t.append(f"{_ellip(x.key, 24):<24} ", style=f"bold {CORAL}")
            t.append("not in papers.bib", style=MUTED)
            if x.near:
                t.append(f"   ≈ {x.near}?", style=YELLOW)
            return t
        st = self.core.status.get(e.key)
        t.append("✓ ", style=GREEN)
        t.append(f"{_ellip(x.key, 24):<24} ", style=MUTED)
        t.append(f"{_ellip(latex.short_authors(e.last_names), 22):<22} ", style="")
        t.append(f"{e.year or '':>4}  ", style=MUTED)
        t.append(latex.to_text(e.title), style="" if st == "ok" else MUTED)
        return t

    def preview(self, x):
        e = self.core.bib.by_key.get(x.key)
        if e is not None:
            return self.main.preview_entry(e)
        t = Text()
        t.append(f"{x.key}\n", style=f"bold {CORAL}")
        t.append("is cited but not in papers.bib, so it is missing from ", style=MUTED)
        t.append(os.path.basename(self.project.out) + "\n\n", style=YELLOW)
        if x.near:
            t.append("papers.bib has ", style=MUTED)
            t.append(x.near, style=f"bold {YELLOW}")
            t.append(": probably a typo in the .tex file.\n\n", style=MUTED)
            n = self.core.bib.by_key.get(x.near)
            if n is not None:
                return Group(t, self.main.preview_entry(n))
        source, q = query_for_key(x.key)
        t.append(f"⏎ searches {'arXiv' if source == 'arxiv' else 'MathSciNet'} for:  ", style=MUTED)
        t.append((q or "(type a query)") + "\n", style="")
        t.append("After adding you are back here and the .bib file is rewritten. An added entry gets its "
                 "own key (MR number / arXiv id): use that key in the .tex file.", style=MUTED)
        return t

    def primary(self, x):
        if x.key in self.core.bib.by_key:
            self.main.action_open()
            return
        source, q = query_for_key(x.key)
        came_from = (x.key, self.main.results.cursor or 0)
        self.main.start_online(source, q)
        self.came_from = came_from                   # come back here after adding (or Esc)

    def open(self, x):
        return False                                # the main screen opens the entry's PDF

    # --- the project -------------------------------------------------------------------
    def start(self, arg: str = ""):
        path = arg.strip()
        if not path:
            try:
                with open(_last_path()) as f:
                    path = json.load(f).get("path", "")
            except (OSError, ValueError):
                path = ""
            if not path:
                self.main.notify("usage: /cites <file.tex or folder of the LaTeX project>", severity="warning")
                return
        try:
            proj = cites.scan(path, self.core.bib.by_key)
        except (OSError, ValueError) as ex:
            self.main.notify(str(ex), title="cites", severity="error", timeout=6)
            return
        try:
            os.makedirs(os.path.dirname(_last_path()), exist_ok=True)
            with open(_last_path(), "w") as f:
                json.dump({"path": proj.tex}, f)
        except OSError:
            pass
        if not cites.is_generated(proj.out):
            body = Text()
            body.append(proj.out + "\n", style=YELLOW)
            body.append("exists and was not written by bibrb. Overwrite it with the cited entries of papers.bib?",
                        style="")
            self.main.app.push_screen(Choice("Overwrite the project's .bib file?", body,
                                             [("Overwrite", True), ("Cancel", False)], default=1),
                                      lambda ok: ok and self._write(proj))
            return
        self._write(proj)

    def _write(self, proj: cites.Project, quiet: bool = False):
        try:
            n = self.core.write_cites(proj)
        except Exception as ex:  # noqa: BLE001
            self.main.notify(str(ex), title="could not write the .bib file", severity="error", timeout=8)
            return
        self.project = proj
        if self.main.mode != self.name:
            self.main.set_mode(self.name, "")
        else:
            self.main.refresh_list(stay=True)
        miss = proj.missing
        rel = os.path.relpath(proj.out, os.path.dirname(proj.tex))
        msg = (f"{rel}: {n} entries" + (" (\\nocite{*}: all)" if proj.everything else "")
               + (f" · {len(miss)} cited keys not in papers.bib" if miss else " · nothing missing"))
        if not quiet or miss:
            self.main.notify(msg, title=os.path.basename(proj.tex), timeout=6,
                             severity="warning" if miss else "information")

    def back(self):
        """Return from a lookup started here: rescan the project, rewrite the .bib file, and stay on
        the same row (the next missing key if this one is now found)."""
        key, cursor = self.came_from
        self.came_from = None
        if self.project is not None:
            try:
                proj = cites.scan(self.project.tex, self.core.bib.by_key)
            except (OSError, ValueError):
                proj = None
            if proj is not None:
                self.project = proj
                if cites.is_generated(proj.out):
                    self._write(proj, quiet=True)
        self.main.set_mode(self.name, "")
        items = self.main.items
        if items:
            idx = next((i for i, c in enumerate(items) if c.key == key and not c.found), None)
            self.main.results.cursor = idx if idx is not None else min(cursor, len(items) - 1)
