"""The /check duplicates list (see base.py for the interface)."""

from __future__ import annotations

from rich.console import Group
from rich.text import Text

from ... import latex
from ...duplicates import DupGroup
from ..dialogs import Choice
from ..style import CORAL, GREEN, MUTED, RED, YELLOW
from .base import Mode, background


class DupsMode(Mode):
    """/check duplicates: groups of entries that look like the same paper."""
    name = "dups"
    label = "duplicates"
    placeholder = "Filter groups"
    hints = "⏎ choose which to keep · ^s not duplicates · /all merge ■ groups · esc back"
    item_types = (DupGroup,)

    def items(self, q):
        terms = self.terms(q)
        by = self.core.bib.by_key
        rows = [g for g in self.dup_groups if all(k in by for k in g.keys) and all(
            t in latex.normalize(" ".join(g.keys) + " " + by[g.keys[0]].title) for t in terms)]
        return rows, len(rows)

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        by = self.core.bib.by_key
        t.append("■ " if x.strong else "□ ", style=CORAL if x.strong else MUTED)
        t.append(f"{len(x.keys)}× ", style=YELLOW)
        for i, k in enumerate(x.keys):
            t.append(("" if i == 0 else " · ") + k, style=f"bold {GREEN}" if k == x.keep else MUTED)
        t.append(f"  {by[x.keys[0]].title}", style="")
        return t

    def preview(self, x):
        return self.preview_dups(x)

    def primary(self, x):
        self.choose_duplicate(x)

    def skip(self, x):
        return self.remove("dup_groups", x)

    def accept_all(self, arg):
        self.merge_all_strong()

    def __init__(self, main):
        super().__init__(main)
        self.dup_groups: list = []

    def start_duplicates(self):
        self.main.busy_msg = "Looking for duplicate entries…"
        self._dups_worker()

    @background(exclusive=True, group="dups")
    def _dups_worker(self):
        groups = self.core.duplicate_groups()
        self.main.app.call_from_thread(self._dups_ready, groups)

    def _dups_ready(self, groups):
        self.main.busy_msg = ""
        self.dup_groups = groups
        self.main.set_mode("dups", "")
        n = sum(g.strong for g in self.dup_groups)
        self.main.notify(f"{len(self.dup_groups)} groups of duplicates · {n} with the same arXiv id / MR number / DOI"
                    if self.dup_groups else "no duplicates found", timeout=5)

    def _merge_text(self, g: DupGroup, keep: str) -> str:
        others = [k for k in g.keys if k != keep]
        return f"Keep {keep}, delete {', '.join(others)}"

    def choose_duplicate(self, g: DupGroup):
        by = self.core.bib.by_key
        choices = []
        for k in sorted(g.keys, key=lambda k: k != g.keep):
            e = by[k]
            desc = "published" if e.mrnumber else ("arXiv" if e.arxiv_id else e.type)
            if self.core.status[k] == "ok":
                desc += ", has file"
            choices.append((self._merge_text(g, k) + f"   ({desc}{', recommended' if k == g.keep else ''})", k))
        choices += [("Not duplicates (skip)", "__skip__"), ("Cancel", None)]
        body = Group(self.preview_dups(g), Text(
            "\nThe kept entry gets the file, groups, keywords and arXiv info the others have.\n"
            "Deleted keys disappear: update \\cite commands that use them.", style=YELLOW))

        def done(keep):
            if keep is None:
                return
            if keep == "__skip__":
                self.main.action_skip()
                return
            self._merge([(g, keep)])
        self.main.app.push_screen(Choice(f"Duplicates: {', '.join(g.reasons)}", body, choices), done)

    def _merge(self, todo: list[tuple[DupGroup, str]]):
        self.main._bulk("Merging duplicates", todo,
                   lambda gk: self.core.merge(gk[1], [k for k in gk[0].keys if k != gk[1]]),
                   lambda done, errs: self._merged(todo, done, errs))

    def _merged(self, todo, results, errs):
        n = len(results)
        errors = [f"{gk[1]}: {msg}" for gk, msg in errs]
        done = {id(g) for (g, _), _ in results}
        self.dup_groups = [g for g in self.dup_groups if id(g) not in done]
        self.main._cand_cache.clear()
        self.main.update_header()
        self.main.refresh_list(stay=True)
        msg = (self._merge_text(todo[0][0], todo[0][1]) if n == 1 and len(todo) == 1
               else f"merged {n} groups")
        self.main.notify(msg + (f" · {len(errors)} errors: {errors[0]}" if errors else ""), title="papers.bib",
                    severity="warning" if errors else "information", timeout=6)

    def merge_all_strong(self):
        todo = [g for g in self.dup_groups if g.strong]
        if not todo:
            self.main.notify("no groups with the same arXiv id / MR number / DOI", timeout=3)
            return
        body = Text()
        for g in todo:
            body.append(f"keep {g.keep:<16}", style=GREEN)
            body.append(" delete " + ", ".join(k for k in g.keys if k != g.keep) + f"   ({', '.join(g.reasons)})\n",
                        style=MUTED)
        body.append("\nTitle-only groups (□) are left for you to review.", style=MUTED)
        self.main.app.push_screen(Choice(f"Merge {len(todo)} groups with the same identifier?", body,
                                    [("Merge all, keeping the recommended entry", True), ("Cancel", False)]),
                             lambda ok: ok and self._merge([(g, g.keep) for g in todo]))

    def preview_dups(self, g: DupGroup):
        by = self.core.bib.by_key
        head = Text()
        head.append(("same identifier: " if g.strong else "similar title: ") + ", ".join(g.reasons) + "\n",
                    style=CORAL if g.strong else YELLOW)
        head.append("✓ = recommended to keep (published > has file > more fields)\n", style=MUTED)
        parts = [head]
        for k in sorted(g.keys, key=lambda k: k != g.keep):
            e = by[k]
            t = Text("\n")
            t.append("✓ " if k == g.keep else "  ", style=GREEN)
            t.append(k, style=f"bold {GREEN if k == g.keep else CORAL}")
            t.append(f"  @{e.type}  {e.venue} {e.year}\n", style=MUTED)
            st = self.core.status[k]
            t.append({"ok": "  ● ", "missing": "  ✗ ", "none": "  ○ no file"}[st],
                     style={"ok": GREEN, "missing": RED, "none": MUTED}[st])
            if e.files:
                t.append(", ".join(e.files))
            t.append("\n")
            parts += [t, self.main._bib_syntax(e.raw)]
        return Group(*parts)
