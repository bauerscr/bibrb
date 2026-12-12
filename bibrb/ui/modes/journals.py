"""The /check journals list (see base.py for the interface)."""

from __future__ import annotations

from rich.text import Text
from textual.widgets import Input

from ... import latex
from ...journals import Group as JGroup
from ..dialogs import Choice
from ..style import BLUE, CORAL, GREEN, MUTED, YELLOW, _ellip
from .base import Mode, background


class JournalsMode(Mode):
    """/check journals: journals with variant spellings."""
    name = "journals"
    label = "journals"
    placeholder = "Filter journals"
    hints = "⏎ choose name · /as <name> custom · ^s skip · /check journals all · esc back"
    item_types = (JGroup,)

    def items(self, q):
        terms = self.terms(q)
        rows = [g for g in self.journal_groups
                if all(t in latex.normalize(" ".join(g.variants) + " " + g.target) for t in terms)]
        return rows, len(rows)

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        t.append(f"{x.n_change:4} ", style=YELLOW)
        t.append(x.target, style=f"bold {CORAL}")
        t.append("  ←  ", style=MUTED)
        t.append(" · ".join(v for v, _ in x.variants.most_common() if v != x.target), style=MUTED)
        return t

    def preview(self, x):
        return self.preview_group(x)

    def primary(self, x):
        self.choose_journal(x)

    def skip(self, x):
        return self.remove("journal_groups", x)

    def __init__(self, main):
        super().__init__(main)
        self.journal_groups: list = []

    def start_uniformize(self, all_: bool = False):
        self.main.busy_msg = "Comparing journal names…"
        self._journal_worker(all_)

    @background(exclusive=True, group="journals")
    def _journal_worker(self, all_: bool):
        groups = self.core.journal_groups()
        self.main.app.call_from_thread(self._journals_ready, groups, all_)

    def _journals_ready(self, groups, all_):
        self.main.busy_msg = ""
        self.journal_groups = groups
        self.main.set_mode("journals", "")
        n = sum(g.n_change for g in groups)
        self.main.notify(f"{len(groups)} journals with variant spellings · {n} entries" if groups
                    else "journal names are already uniform", timeout=4)
        if all_ and groups:
            self.uniformize_all()

    def choose_journal(self, g: JGroup):
        choices = [(f"Rename {g.n_change} entries to  {g.target}" +
                    "  (recommended)", g.target)]
        for v, c in g.variants.most_common():
            if v != g.target:
                n = sum(cc for vv, cc in g.variants.items() if vv != v)
                choices.append((f"Use  {v}  instead (renames {n})", v))
        choices += [("Other name…  (type /as <name>)", "__custom__"), ("Skip this journal", "__skip__"),
                    ("Cancel", None)]

        def done(target):
            if target is None:
                return
            if target == "__skip__":
                self.main.action_skip()
            elif target == "__custom__":
                with self.main.input.prevent(Input.Changed):
                    self.main.input.value = f"/as {g.target}"
                    self.main.input.cursor_position = len(self.main.input.value)
                self.main.refresh_list(keep=g)
            else:
                self._apply_journals([(g, target)])
        self.main.app.push_screen(Choice("Uniformize journal name", self.preview_group(g, hints=False), choices), done)

    def journal_as(self, name: str):
        g = self.main.selected() if self.main.mode == "journals" else None
        if not isinstance(g, JGroup):
            self.main.notify("/as works in /check journals: select a journal first", severity="warning")
            return
        if not name.strip():
            self.main.notify("usage: /as Commun. Math. Phys.", severity="warning")
            return
        self._apply_journals([(g, name.strip())])

    def _apply_journals(self, choices):
        try:
            n = self.core.uniformize(choices)
        except Exception as ex:  # noqa: BLE001
            self.main.notify(str(ex), title="uniformize failed", severity="error", timeout=8)
            return
        done = {id(g) for g, _ in choices}
        self.journal_groups = [g for g in self.journal_groups if id(g) not in done]
        self.main._cand_cache.clear()
        self.main.update_header()
        if self.main.mode != "journals":
            self.main.set_mode("journals", "")
        self.main.refresh_list(stay=True)
        what = choices[0][1] if len(choices) == 1 else f"{len(choices)} journals"
        self.main.notify(f"{n} entries → {what}", title="papers.bib", timeout=4)

    def uniformize_all(self):
        gs = list(self.journal_groups)
        n = sum(g.n_change for g in gs)
        body = Text()
        for g in gs[:60]:
            body.append(f"{g.n_change:4} ", style=YELLOW)
            body.append(g.target, style=f"bold {CORAL}")
            body.append("  ←  " + " · ".join(v for v in g.variants if v != g.target) + "\n", style=MUTED)
        if len(gs) > 60:
            body.append(f"… and {len(gs) - 60} more\n", style=MUTED)
        self.main.app.push_screen(
            Choice(f"Apply all {len(gs)} recommendations ({n} entries)?", body,
                   [("Apply all", True), ("Review one by one", False)]),
            lambda ok: ok and self._apply_journals([(g, g.target) for g in gs]))

    def preview_group(self, g: JGroup, hints: bool = True):
        t = Text()
        t.append("Recommended  ", style=MUTED)
        t.append(g.target + "\n", style=f"bold {CORAL}")
        if g.target not in g.variants:
            t.append("(new spelling — ISO 4 form of the most common variant)\n", style=MUTED)
        t.append(f"\n{g.n_change} entries would change\n\n", style=YELLOW)
        for v, c in g.variants.most_common():
            mark, style = ("✓ ", GREEN) if v == g.target else ("→ ", YELLOW)
            t.append(mark, style=style)
            t.append(f"{v}", style="bold" if v == g.target else "")
            t.append(f"  ({c})\n", style=MUTED)
            for k in g.keys[v][:3]:
                e = self.core.bib.by_key.get(k)
                if e:
                    t.append(f"     {latex.short_authors(e.last_names)} {e.year}  ", style=BLUE)
                    t.append(_ellip(e.title, 60) + "\n", style=MUTED)
            if len(g.keys[v]) > 3:
                t.append(f"     … {len(g.keys[v]) - 3} more\n", style=MUTED)
        if hints:
            t.append("\n⏎ choose name · /as <name> custom · ^s skip · /check journals all\n", style=MUTED)
        t.append("Spelled-out names that get replaced are kept in fjournal.", style=MUTED)
        return t
