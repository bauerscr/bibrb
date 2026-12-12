"""The /history list (see base.py for the interface): the versions of one entry in git."""

from __future__ import annotations

import difflib

from rich.text import Text

from ...history import Version, versions
from ..dialogs import Choice
from ..style import CORAL, GREEN, MUTED, RED, YELLOW, _ellip
from .base import Mode, background


class HistoryMode(Mode):
    name = "history"
    label = "history"
    placeholder = "Filter versions"
    hints = "⏎ restore this version (asks; ^z undoes) · esc back"
    item_types = (Version,)

    def __init__(self, main):
        super().__init__(main)
        self.key = ""
        self.rows: list[Version] = []

    def items(self, q):
        terms = self.terms(q)
        rows = [v for v in self.rows if all(t in (v.date + " " + v.subject + " " + v.change).lower() for t in terms)]
        return rows, len(rows)

    def empty_text(self):
        return "reading the history…" if self.main.busy_msg else f"no commits changed {self.key}"

    def current(self) -> str | None:
        e = self.core.bib.by_key.get(self.key)
        return e.raw.strip() if e else None

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        same = x.raw is not None and x.raw == self.current()
        t.append(f"{x.date}  ", style=MUTED)
        t.append(f"{x.sha[:8]}  ", style=MUTED)
        t.append(f"{_ellip(x.change, 34):<34}  ", style=RED if x.change == "deleted" else
                 (GREEN if x.change == "created" else YELLOW))
        t.append(x.subject, style=MUTED if same else "")
        if same:
            t.append("   (= now)", style=GREEN)
        return t

    def preview(self, x):
        t = Text()
        t.append(self.key, style=f"bold {CORAL}")
        t.append(f"   {x.date}  {x.sha[:10]}\n{x.subject}\n", style=MUTED)
        t.append(f"this commit: {x.change}\n\n", style=YELLOW)
        now = self.current()
        if x.raw is None:
            t.append("The entry was not in papers.bib after this commit.\n", style=MUTED)
            return t
        if x.raw == now:
            t.append("This is the current version.\n\n", style=GREEN)
            t.append(x.raw + "\n", style="")
            return t
        t.append("Restoring it changes the current entry like this:\n", style=MUTED)
        if now is None:
            t.append("(the entry is no longer in papers.bib: restoring adds it back)\n", style=MUTED)
        for line in difflib.unified_diff((now or "").splitlines(), x.raw.splitlines(), lineterm="", n=2):
            if line.startswith(("---", "+++")):
                continue
            style = GREEN if line.startswith("+") else RED if line.startswith("-") else (
                MUTED if line.startswith("@@") else "")
            t.append(line + "\n", style=style)
        return t

    def primary(self, x):
        if x.raw is None:
            self.main.notify(f"{self.key} was not in papers.bib after this commit", timeout=3)
            return
        if x.raw == self.current():
            self.main.notify("this is the current version", timeout=2)
            return
        body = Text()
        body.append(f"{self.key} as of {x.date}", style=f"bold {CORAL}")
        body.append(f"  ({x.subject})\n\n", style=MUTED)
        body.append(x.raw + "\n\n", style="")
        body.append("^z undoes it.", style=MUTED)

        def done(ok):
            if not ok:
                return
            now = self.core.bib.by_key.get(self.key)
            if now is not None:
                ok = self.main._safely(lambda: self.core.replace_raw(self.key, x.raw, original=now.raw), keep=self.key)
            else:
                ok = self.main._safely(lambda: self.core.restore_entry(x.raw), keep=self.key)
            if ok:
                self.main.notify(f"{self.key}: restored the version of {x.date}", title="papers.bib", timeout=4)
                self.main.refresh_list(stay=True)
        self.main.app.push_screen(Choice("Restore this version?", body, [("Restore", True), ("Cancel", False)]), done)

    # --- reading the history ---------------------------------------------------------
    def start(self, arg: str = ""):
        key = arg.strip()
        if not key:
            e = self.main._sel_entry()
            if e is None:
                self.main.notify("/history: select an entry (or give its key: /history KEY)", severity="warning")
                return
            key = e.key
        if not self.core.repo:
            self.main.notify("papers.bib is not in a git repository: no history", severity="warning")
            return
        self.key, self.rows = key, []
        self.label = f"history of {key}"
        self.main.set_mode(self.name, "")
        self.main.busy_msg = f"Reading the history of {key}…"
        self._worker(key)

    @background(exclusive=True, group="history")
    def _worker(self, key: str):
        try:
            vs = versions(self.core.repo, self.core.bib.path, key, progress=lambda i, n: self.main.app.call_from_thread(
                self._progress, f"Reading the history of {key}: {i}/{n} commits…"))
            err = ""
        except Exception as ex:  # noqa: BLE001
            vs, err = [], str(ex)
        self.main.app.call_from_thread(self._done, key, vs, err)

    def _progress(self, msg):
        if self.main.busy_msg:
            self.main.busy_msg = msg

    def _done(self, key, vs, err):
        self.main.busy_msg = ""
        if key != self.key:
            return
        self.rows = vs
        if err:
            self.main.notify(err, title="git", severity="error", timeout=8)
        if self.main.mode == self.name:
            self.main.refresh_list()
