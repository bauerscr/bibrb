"""Actions on the selected entry: link, groups, delete, edit, published version.

Part of the main screen (bibrb.app.Main), which inherits this class."""

from __future__ import annotations

import os
import shlex
import subprocess
import tempfile

from rich.console import Group
from rich.text import Text

from .. import eprints as ep, filters as flt, latex, publish as pub, versions as vers
from ..bibfile import BibParseError, Entry
from ..core import BusyError, ConflictError
from ..duplicates import DupGroup
from ..lookup import Proposal
from ..mismatches import Mismatch
from .modes.text import TextHit
from ..pdfs import DocFile
from .dialogs import Choice, Picker
from .style import BLUE, CORAL, GREEN, MUTED, RED, YELLOW


class EntryMixin:
    def action_link(self):
        e = self._sel_entry()
        if e is None:
            x = self.selected()
            if isinstance(x, TextHit) and x.rel in self.core.lib.by_rel:
                x = self.core.lib.by_rel[x.rel]
            if isinstance(x, DocFile):
                self.modes["files"].pick_entry_for_file(x)
            return
        self.core.reload_if_changed()
        pool = self.core.unlinked_files()
        initial = [(d, s) for d, s in self.core.lib.candidates(e, pool, limit=30)]
        doi = self.core.entry_doi(e)
        src = " · ".join(x for x in [f"doi.org/{doi}" if doi else "", f"arXiv:{e.arxiv_id}" if e.arxiv_id else "",
                                     "" if e.arxiv_id else "else search arXiv"] if x)
        initial = [("__download__", src)] + initial

        def filt(q):
            terms = latex.normalize(q).split()
            return [(d, None) for d in self.core.lib.files
                    if all(t in d.normrel for t in terms)][:300]

        def render(item, width=0):
            d, s = item
            t = Text(no_wrap=True, overflow="ellipsis")
            if d == "__download__":
                t.append("  ⇣  Download the PDF", style=f"bold {CORAL}")
                t.append(f"   ({s})", style=MUTED)
                return t
            t.append(f"{s:3.0f}  " if s is not None else "     ", style=GREEN if (s or 0) >= 90 else MUTED)
            linked = d.rel in self.core.linked
            t.append(d.rel, style=MUTED if linked else (YELLOW if d.folder == "" else ""))
            if linked:
                t.append("  (linked elsewhere)", style=MUTED)
            return t

        sub = Text.assemble((f"{latex.short_authors(e.last_names)} {e.year} ", BLUE), e.title)

        def done(item):
            if item is None:
                return
            d = item[0]
            if d == "__download__":
                self.download_entry(e)
                return
            try:
                rel = self.core.link(e.key, d)
            except Exception as ex:  # noqa: BLE001
                self.notify(f"link failed: {ex}", severity="error")
                return
            self.notify(f"{e.key} → {rel}", title="linked", timeout=3)
            self.after_change(keep=e.key)

        self.app.push_screen(Picker("Link a document", sub, initial, filt, render,
                                    lambda it: it[0] != "__download__" and
                                    self.open_external(self.core.cfg.viewer, it[0].path)), done)

    def action_groups(self, e: Entry | None = None):
        """^g: toggle the groups of the selected entry (reopens after each change; Esc closes)."""
        if e is None and self._use_marks():
            self.groups_marked()
            return
        if e is None:
            x = self.selected() if self.effective_mode != "cmd" else None
            e = x if isinstance(x, Entry) else self._sel_entry()
        if e is None:
            return
        e = self.core.bib.by_key.get(e.key, e)
        mine = flt.groups_of(e)
        mine_n = {latex.normalize(g) for g in mine}
        everything = sorted(set(self.core.groups) | set(mine), key=lambda g: (-self.core.groups.get(g, 0), g))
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
            member = latex.normalize(g) in mine_n
            t.append("✓ " if member else "  ", style=f"bold {GREEN}")
            t.append(g, style="bold" if member else "")
            t.append(f"  {self.core.groups.get(g, 0)}", style=MUTED)
            return t

        def done(item):
            if item is None:
                return
            kind, g = item
            if latex.normalize(g) in mine_n:
                new = [x for x in mine if latex.normalize(x) != latex.normalize(g)]
                verb = "removed from"
            else:
                new = mine + [g]
                verb = "added to"
            try:
                self.core.set_groups(e.key, new, expected=mine)
            except ConflictError as ex:
                self.notify(f"{ex}: shown again", title="groups", severity="warning", timeout=6)
                self.action_groups(self.core.bib.by_key.get(e.key))
                return
            except Exception as ex:  # noqa: BLE001
                self.notify(str(ex), title="groups", severity="error", timeout=6)
                return
            self.notify(f"{e.key} {verb} {g}", timeout=2)
            self.after_change(keep=e.key)
            self.action_groups(self.core.bib.by_key.get(e.key))          # reopen for the next change

        sub = Text.assemble((f"{e.key}  ", f"bold {CORAL}"), (e.title, MUTED),
                            ("\n⏎ adds / removes the group · type a new name to create one · esc closes", MUTED))
        self.app.push_screen(Picker("Groups", sub, initial, filt, render), done)

    def _do_link(self, e: Entry, d: DocFile):
        try:
            rel = self.core.link(e.key, d)
        except Exception as ex:  # noqa: BLE001
            self.notify(f"link failed: {ex}", severity="error")
            return
        self.notify(f"{e.key} → {rel}", title="linked", timeout=3)
        self.after_change()

    def unlink_selected(self):
        e = self._sel_entry()
        if not e or not e.files:
            return
        self.app.push_screen(Choice(f"Remove file link from {e.key}?", Text("\n".join(e.files)),
                                    [("Unlink (file stays on disk)", True), ("Cancel", False)]),
                             lambda ok: ok and self._safely(lambda: self.core.unlink(e.key), keep=e.key))

    def action_delete_key(self):
        """Del deletes the character after the cursor; with nothing after the cursor (e.g. right
        after typing a search) it deletes what the selected row stands for (asking first): the
        entry (library, match, eprints, published, versions), one entry of a duplicate group, or
        the document (files, find)."""
        if self.input.cursor_position < len(self.input.value):
            self.input.action_delete_right()
            return
        if self.effective_mode == "cmd":
            return
        if self._use_marks():
            self.delete_marked()
            return
        x = self.selected()
        by = self.core.bib.by_key
        if isinstance(x, DupGroup):
            self.delete_from_group(x)
        elif isinstance(x, DocFile):
            self.trash_document(x)
        elif isinstance(x, Proposal):
            self.trash_document(x.file, proposal=x)
        elif isinstance(x, Entry):
            self.delete_selected(x)
        elif isinstance(x, tuple) and x and isinstance(x[0], Entry):
            self.delete_selected(x[0])
        elif isinstance(x, (ep.EprintProposal, pub.PublishProposal, vers.VersionCheck, Mismatch)) and x.key in by:
            self.delete_selected(by[x.key])

    def delete_from_group(self, g: DupGroup):
        by = self.core.bib.by_key
        choices = [(f"Delete {k}   ({'published' if by[k].mrnumber else 'arXiv' if by[k].arxiv_id else by[k].type}"
                    f"{', has file' if self.core.status.get(k) == 'ok' else ''})", k) for k in g.keys if k in by]
        choices.append(("Cancel", None))
        self.app.push_screen(Choice("Delete which entry?", self.modes["dups"].preview_dups(g), choices,
                                    default=len(choices) - 1),
                             lambda k: k and self.delete_selected(by[k]))

    def trash_document(self, d: DocFile, proposal=None):
        if not os.path.exists(d.path):
            return

        def done(ok):
            if not ok:
                return
            try:
                self.core.trash_file(d)
            except Exception as ex:  # noqa: BLE001
                self.notify(str(ex), title="could not move to the trash", severity="error", timeout=8)
                return
            if proposal is not None:
                self.modes["find"]._drop_proposal(proposal)
            self.notify(f"moved {d.name} to the trash", timeout=3)
            self.after_change()
        self.app.push_screen(Choice(f"Move {d.name} to the trash?",
                                    Text(d.rel + "\n(not linked to any entry)", style=MUTED),
                                    [("Move to the trash", True), ("Cancel", False)], default=1), done)

    def delete_selected(self, e: Entry | None = None):
        e = e or self._sel_entry()
        if not e:
            return
        has_file = self.core.entry_path(e) is not None
        choices = [("Delete entry (keep the PDF)" if has_file else "Delete entry", "entry")]
        if has_file:
            choices.append((f"Delete entry and move {os.path.basename(self.core.entry_path(e))} to the trash",
                            "trash"))
        choices.append(("Cancel", None))

        def done(what):
            if not what:
                return
            try:
                trashed = self.core.delete(e.key, trash_files=(what == "trash"))
                if self.core.last_kept:
                    self.notify("kept " + "; ".join(self.core.last_kept), title="not trashed",
                                severity="warning", timeout=8)
            except Exception as ex:  # noqa: BLE001
                self.notify(str(ex), title="delete failed", severity="error", timeout=8)
                return
            self.notify(f"deleted {e.key}" + (f", trashed {', '.join(trashed)}" if trashed else ""),
                        title="papers.bib", timeout=4)
            for g in self.dup_groups:
                if e.key in g.keys:
                    g.keys = [k for k in g.keys if k != e.key]
                    if g.keep == e.key and g.keys:
                        g.keep = g.keys[0]
            self.dup_groups = [g for g in self.dup_groups if len(g.keys) >= 2]
            self.after_change()
        self.app.push_screen(Choice(f"Delete {e.key}?", self._bib_syntax(e.raw), choices,
                                    default=len(choices) - 1), done)       # Enter = Cancel

    def action_publish_one(self):
        """^p on an arXiv preprint: look for its published version right away."""
        e = self._sel_entry() if self.effective_mode == "library" else None
        if e is None:
            return
        if not e.arxiv_id or e.mrnumber:
            self.notify(f"{e.key} is not an arXiv preprint", timeout=2)
            return
        self.busy_msg = f"Looking for the published version of {e.key}…"
        self.modes["publish"]._publish_one_worker(e.key)

    def action_edit(self):
        e = self._sel_entry()
        if e is None:
            return
        self.core.reload_if_changed()
        e = self.core.bib.by_key.get(e.key)
        if e is None:
            return
        self._edit_loop(e.key, e.raw)

    def _edit_loop(self, key: str, text: str, original: str | None = None):
        """Edit `text` in $EDITOR; `original` is the entry as it was on disk when editing started
        (so a change by JabRef / git pull meanwhile is noticed instead of overwritten)."""
        original = text if original is None else original
        with tempfile.NamedTemporaryFile("w", suffix=".bib", prefix=f"bibrb-{key}-", delete=False) as f:
            f.write(text.rstrip() + "\n")
            tmp = f.name
        try:
            with self.app.suspend():
                subprocess.run(shlex.split(self.core.cfg.editor_cmd) + [tmp])
            new = open(tmp).read()
        finally:
            os.unlink(tmp)
        if new.strip() == text.strip():
            self.notify("no changes", timeout=1.5)
            return
        self._save_edit(key, new, original)

    def _save_edit(self, key: str, new: str, original: str | None):
        try:
            newkey = self.core.replace_raw(key, new, original=original)
        except ConflictError as ex:
            cur = self.core.bib.by_key.get(key)
            body = Group(Text(str(ex) + "\n\nNow on disk:", style=YELLOW),
                         self._bib_syntax(cur.raw) if cur else Text("(entry gone)", style=MUTED))
            choices = ([("Overwrite with my version", "overwrite"),
                        ("Edit my version again", "edit")] if cur else []) + [("Discard my changes", None)]

            def done(c):
                if c == "overwrite":
                    self._save_edit(key, new, None)
                elif c == "edit":
                    self._edit_loop(key, new, original=cur.raw)
            self.app.push_screen(Choice("The entry changed meanwhile", body, choices), done)
            return
        except BusyError as ex:
            self.app.push_screen(Choice("Not saved yet", Text(str(ex), style=YELLOW),
                                        [("Try again", "retry"), ("Edit again", "edit"), ("Discard changes", None)]),
                                 lambda c: (self._save_edit(key, new, original) if c == "retry"
                                            else c == "edit" and self._edit_loop(key, new, original)))
            return
        except (BibParseError, KeyError, ValueError) as ex:
            self.app.push_screen(Choice("Could not save entry", Text(str(ex), style=RED),
                                        [("Edit again", True), ("Discard changes", False)]),
                                 lambda again: again and self._edit_loop(key, new, original))
            return
        self.notify(f"saved {newkey}", timeout=2)
        self.after_change(keep=newkey)
