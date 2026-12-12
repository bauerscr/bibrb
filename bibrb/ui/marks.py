"""Marked entries (^t, shift+↑↓, /mark) and what is done to all of them.

Part of the main screen (bibrb.app.Main), which inherits this class."""

from __future__ import annotations

import os

from rich.text import Text

from .. import filters as flt, latex
from ..bibfile import Entry
from .dialogs import Choice, Picker
from .style import _ellip, CORAL, GREEN, MUTED, YELLOW


class MarksMixin:
    def _use_marks(self) -> bool:
        return bool(self.marked) and self.effective_mode == "library"

    def _redraw_marks(self):
        self.results.refresh()
        self.update_hints()

    def action_mark(self):
        """^t: mark / unmark the selected entry and move to the next one."""
        x = self.selected()
        if self.effective_mode != "library" or not isinstance(x, Entry):
            return
        if x.key in self.marked:
            del self.marked[x.key]
        else:
            self.marked[x.key] = None
        self.results.move(1)
        self._redraw_marks()

    def action_mark_move(self, d: int):
        """shift+↓ / shift+↑: mark the selected entry and the next / previous one."""
        x = self.selected()
        if self.effective_mode != "library" or not isinstance(x, Entry):
            self.results.move(d)
            return
        self.marked[x.key] = None
        self.results.move(d)
        y = self.selected()
        if isinstance(y, Entry):
            self.marked[y.key] = None
        self._redraw_marks()

    def mark_command(self, arg: str):
        """/mark <words>: mark the entries matching the words (and the active /filter);
        /mark all: all entries the filter lets through; /mark none: unmark all."""
        arg = arg.strip()
        if arg == "none":
            self.marked.clear()
        else:
            if self.mode != "library":
                self.set_mode("library")
            q = "" if arg in ("all", "") else arg
            for e in self.core.search(q, limit=1_000_000, flt=self.filter, sort=self.sort)[0]:
                self.marked[e.key] = None
        self.notify(f"{len(self.marked)} marked", timeout=1.5)
        self.refresh_list(stay=True)

    def _marked_entries(self) -> list[Entry]:
        by = self.core.bib.by_key
        return [by[k] for k in self.marked if k in by]

    def groups_marked(self):
        """^g with marked entries: add all of them to a group, or remove all from it."""
        es = self._marked_entries()
        have = {g: sum(1 for e in es if latex.normalize(g) in {latex.normalize(x) for x in flt.groups_of(e)})
                for g in self.core.groups}
        everything = sorted(self.core.groups, key=lambda g: (-have.get(g, 0), -self.core.groups[g], g))
        initial = [("group", g) for g in everything]

        def filt(q):
            qn = latex.normalize(q.strip())
            rows = [("group", g) for g in everything if qn in latex.normalize(g)]
            if q.strip() and qn not in {latex.normalize(g) for g in everything}:
                rows.append(("new", q.strip()))
            return rows

        def render(item, width=0):
            kind, g = item
            t = Text(no_wrap=True, overflow="ellipsis")
            if kind == "new":
                t.append("  + new group  ", style=f"bold {CORAL}")
                t.append(g, style="bold")
                return t
            n = have.get(g, 0)
            t.append("✓ " if n == len(es) else ("◐ " if n else "  "), style=f"bold {GREEN}")
            t.append(g, style="bold" if n == len(es) else "")
            t.append(f"  {n} of {len(es)} marked" if n else "", style=MUTED)
            return t

        def done(item):
            if item is None:
                return
            _, g = item
            gn = latex.normalize(g)
            remove = have.get(g, 0) == len(es)
            changes = {}
            for e in es:
                mine = flt.groups_of(e)
                inside = gn in {latex.normalize(x) for x in mine}
                if remove and inside:
                    changes[e.key] = [x for x in mine if latex.normalize(x) != gn]
                elif not remove and not inside:
                    changes[e.key] = mine + [g]
            if not changes:
                return
            if self._safely(lambda: self.core.set_groups_many(changes)):
                self.notify(f"{len(changes)} entries {'removed from' if remove else 'added to'} {g}", timeout=3)
                self.after_change()

        sub = Text.assemble((f"{len(es)} marked entries", f"bold {CORAL}"),
                            ("\n⏎ adds them all to the group (or removes them all if all are in it) · "
                             "type a new name to create one · esc closes", MUTED))
        self.app.push_screen(Picker("Groups of the marked entries", sub, initial, filt, render), done)

    def delete_marked(self):
        es = self._marked_entries()
        body = Text()
        for e in es[:30]:
            body.append(f"{e.key:<18} ", style=CORAL)
            body.append(f"{_ellip(e.title, 70)}\n", style=MUTED)
        if len(es) > 30:
            body.append(f"… and {len(es) - 30} more\n", style=MUTED)
        body.append("\n^z undoes it (the entries; trashed PDFs stay in the trash).", style=MUTED)

        def done(c):
            if c is None:
                return
            keys = [e.key for e in es]

            def finish(results, errs):
                if errs:
                    self.notify(errs[0][1], title="delete", severity="error", timeout=8)
                    return
                trashed = results[0][1] if results else []
                self.marked.clear()
                self.notify(f"deleted {len(keys)} entries" + (f", {len(trashed)} PDFs to the trash" if trashed else ""),
                            title="papers.bib", timeout=5)
                self.after_change()
            self.busy_msg = f"Deleting {len(keys)} entries…"
            self._bulk_worker("Deleting", [keys], lambda ks: self.core.delete_many(ks, trash_files=c == "trash"),
                              finish)
        self.app.push_screen(Choice(f"Delete {len(es)} marked entries?", body,
                                    [("Delete the entries, keep their PDFs", "keep"),
                                     ("Delete the entries and move their PDFs to the trash", "trash"),
                                     ("Cancel", None)], default=2), done)

    def download_marked(self):
        todo = [e for e in self._marked_entries() if self.core.status.get(e.key) != "ok"]
        if not todo:
            self.notify("all marked entries have a PDF", timeout=2)
            return

        def finish(done, errs):
            for e, _ in done:
                self.marked.pop(e.key, None)
            self.notify(f"downloaded {len(done)} PDFs"
                        + (f" · {len(errs)} failed (still marked; ^d on one shows more options): "
                           f"{errs[0][0].key}: {errs[0][1]}" if errs else ""),
                        title="download", severity="warning" if errs else "information", timeout=10)
            self.after_change()
        self._bulk("Downloading", todo, lambda e: self.core.download_for_entry(e.key, self._find_arxiv), finish)

    def export_marked(self, path: str):
        """/export marked FILE: the marked entries, cleaned like the export, into FILE."""
        from .. import cites
        if not self.marked:
            self.notify("no entries marked (^t marks one, /mark all marks the shown ones)", severity="warning")
            return
        if not path:
            self.notify("usage: /export marked FILE.bib", severity="warning")
            return
        path = os.path.abspath(os.path.expanduser(path))
        if not path.endswith(".bib"):
            path += ".bib"
        proj = cites.Project(f"{len(self.marked)} marked entries", path,
                             [cites.Cited(k, True) for k in self.marked])

        def write(ok=True):
            if not ok:
                return
            try:
                n = self.core.write_cites(proj)
            except Exception as ex:  # noqa: BLE001
                self.notify(str(ex), title="export", severity="error", timeout=8)
                return
            self.notify(f"{path}: {n} entries", title="export", timeout=5)
        if not cites.is_generated(path):
            self.app.push_screen(Choice("Overwrite this file?", Text(path + "\nexists and was not written by bibrb.",
                                                                    style=YELLOW),
                                        [("Overwrite", True), ("Cancel", False)], default=1), write)
            return
        write()
