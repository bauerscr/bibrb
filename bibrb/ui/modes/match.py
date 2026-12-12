"""The /check autolink list (see base.py for the interface)."""

from __future__ import annotations

from rich.console import Group
from rich.text import Text

from ... import latex
from ..dialogs import Choice
from ..style import CORAL, GREEN, MUTED, YELLOW, _ellip
from .base import Mode, background


class MatchMode(Mode):
    """/check autolink: suggested links between entries without a file and unlinked documents.
    Rows are (entry, document, score) tuples."""
    name = "match"
    label = "autolink"
    placeholder = "Filter suggestions"
    hints = "⏎ accept link · ^s skip · ^o open file · /all 95 · esc back"
    item_types = (tuple,)

    def items(self, q):
        terms = self.terms(q)
        rows = [p for p in self.match_pairs if p[0].key in self.core.bib.by_key
                and all(t in (p[0].haystack + " " + latex.normalize(p[1].rel)) for t in terms)]
        return rows, len(rows)

    def empty_text(self):
        return "working…" if self.main.busy_msg else "no matches"

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        e, d, s = x
        t.append(f"{s:3.0f} ", style=GREEN if s >= 95 else (YELLOW if s >= 85 else MUTED))
        left = f"{latex.short_authors(e.last_names, 2)} {e.year} {e.title}"
        half = max(20, (width - 8) // 2)
        t.append(f"{_ellip(left, half):<{half}}")
        t.append(" ⟷ ", style=CORAL)
        t.append(d.name, style=MUTED)
        return t

    def preview(self, x):
        e, d, s = x
        return Group(Text.assemble(("Suggested link  ", f"bold {CORAL}"), (f"{s:.0f}%\n", MUTED)),
                     Text.assemble(("file  ", MUTED), (d.rel + "\n", YELLOW)),
                     self.main.preview_entry(e))

    def primary(self, x):
        self.accept_match(x)

    def skip(self, x):
        return self.remove("match_pairs", x)

    def open(self, x):
        self.main.open_external(self.core.cfg.viewer, x[1].path)
        return True

    def accept_all(self, arg):
        try:
            thr = float(arg or 95)
        except ValueError:
            self.main.notify("usage: /all 95", severity="error")
            return
        todo = [p for p in self.match_pairs if p[2] >= thr]
        if not todo:
            self.main.notify(f"no suggestions ≥ {thr:.0f}", timeout=2)
            return
        body = Text()
        for e, d, s in todo[:40]:
            body.append(f"{s:3.0f} {e.key:<14} ", style=MUTED)
            body.append(d.name + "\n")
        if len(todo) > 40:
            body.append(f"… and {len(todo) - 40} more\n", style=MUTED)

        def finish(done, errs):
            done_keys = {p[0].key for p, _ in done}
            self.match_pairs = [p for p in self.match_pairs if p[0].key not in done_keys]
            self.main.notify(f"linked {len(done)} documents"
                             + (f" · {len(errs)} failed: {errs[0][0][0].key}: {errs[0][1]}" if errs else ""),
                             severity="warning" if errs else "information", timeout=6)
            self.main.after_change()

        def done(ok):
            if ok:
                self.main._bulk("Linking", todo, lambda p: self.core.link(p[0].key, p[1]), finish)
        self.main.app.push_screen(Choice(f"Link all {len(todo)} suggestions with score ≥ {thr:.0f}?", body,
                                         [("Link all", True), ("Cancel", False)]), done)

    def __init__(self, main):
        super().__init__(main)
        self.match_pairs: list = []

    def start_match(self):
        self.main.set_mode("match")
        self.main.busy_msg = "Matching entries without files against unlinked documents…"
        self._match_worker()

    @background(exclusive=True, group="match")
    def _match_worker(self):
        entries = [e for e in self.core.entries if self.core.status[e.key] == "none"]
        files = self.core.unlinked_files()
        pairs = self.core.lib.auto_match(entries, files, threshold=75)
        self.main.app.call_from_thread(self._match_done, pairs)

    def _match_done(self, pairs):
        self.main.busy_msg = ""
        self.match_pairs = pairs
        if self.main.mode == "match":
            self.main.refresh_list()
        self.main.notify(f"{len(pairs)} suggestions", timeout=3)

    def accept_match(self, p):
        e, d, s = p
        try:
            self.core.link(e.key, d)
        except Exception as ex:  # noqa: BLE001
            self.main.notify(f"link failed: {ex}", severity="error")
            return
        self.match_pairs = [q for q in self.match_pairs if q is not p and q[1].rel != d.rel and q[0].key != e.key]
        self.main.notify(f"{e.key} → {d.name}", title="linked", timeout=2)
        self.main.update_header()
        self.main.refresh_list(stay=True)
