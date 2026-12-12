"""Searching arXiv and MathSciNet, and adding a hit (with its PDF).

Part of the main screen (bibrb.app.Main), which inherits this class."""

from __future__ import annotations

import os

from rich.console import Group
from rich.text import Text
from textual import work

from ..bibfile import Entry
from ..core import Core
from ..lookup import Proposal
from ..pdfs import DocFile
from ..sources import arxiv, friendly_error, Hit
from .dialogs import Choice
from .style import BLUE, MUTED, YELLOW


class OnlineMixin:
    def start_online(self, source: str, arg: str):
        sel = self.selected() if self.mode in ("library", "files", "match", "find") else None
        if isinstance(sel, Proposal):
            sel = sel.file
        self.pending_file = None
        if not arg:
            if isinstance(sel, Entry):
                arg = Core.query_for_entry(sel, source)
            elif isinstance(sel, tuple):
                arg = Core.query_for_entry(sel[0], source)
            elif isinstance(sel, DocFile):
                arg = Core.query_for_file(sel, source)
        pending = sel if isinstance(sel, DocFile) else None
        # started from /check unlinked: come back there afterwards
        self.modes["files"].came_from = ((pending.rel, self.results.cursor or 0)
                                         if pending is not None and self.mode == "files" else None)
        self.set_mode(source, arg)
        self.pending_file = pending
        self.update_hints()
        if arg:
            self.online_search(source, arg)

    def online_search(self, source: str, q: str):
        self.last_query[source] = q
        self.busy_msg = f"Searching {'arXiv' if source == 'arxiv' else 'MathSciNet'}…"
        self._search_worker(source, q)

    @work(thread=True, exclusive=True, group="net")
    def _search_worker(self, source: str, q: str):
        try:
            if source == "arxiv":
                hits, total = arxiv.search(q)
                note = (f"showing newest {len(hits)} of {total} — add words to narrow"
                        if total > len(hits) else "")
            else:
                hits = self.core.msn.search(q)
                note = self.core.msn.last_mode
        except Exception as ex:  # noqa: BLE001
            self.app.call_from_thread(self._search_failed, source,
                                      friendly_error(ex, "arXiv" if source == "arxiv" else "MathSciNet"))
            return
        self.app.call_from_thread(self._search_done, source, q, hits, note)

    def _search_failed(self, source, msg):
        self.busy_msg = ""
        self.notify(msg, title=f"{source} search failed", severity="error", timeout=8)

    def _search_done(self, source, q, hits, note):
        self.busy_msg = ""
        self.hits[source] = hits
        if self.mode == source:
            self.refresh_list()
        msg = f"{len(hits)} result{'s' if len(hits) != 1 else ''}"
        if note and note not in ("MathSciNet", "MR number"):  # e.g. "showing 100 of 240", "no access"
            msg += f" · {note}"
        self.notify(msg, timeout=6 if note and note not in ("MathSciNet", "MR number") else 3)

    def add_flow(self, h: Hit):
        dups = self.core.find_duplicates(h)
        body = [Text.assemble((h.title + "\n", "bold"), ("; ".join(h.authors) + "\n", BLUE))]
        same_key = [e for e, why in dups if e.key == h.key]
        for e, why in dups:
            body.append(Text.assemble(("◆ ", YELLOW), (e.key, f"bold {YELLOW}"), (f"  {why} — ", YELLOW),
                                      (f"{e.title}", MUTED)))
        body += [Text(""), self._bib_syntax(h.bibtex)]
        choices: list[tuple[str, object]] = []
        pf = self.pending_file
        if same_key:
            if h.pdf_url and self.core.status.get(h.key) != "ok":
                choices.append((f"Download PDF to papers/ for existing {h.key}", ("dl_existing", h.key)))
            choices.append((f"Show existing {h.key}", ("show", h.key)))
        else:
            if pf:
                choices.append((f"Add and link {pf.name}", ("add", None)))
            elif h.pdf_url:
                choices.append(("Add and download PDF to papers/", ("add_dl", None)))
                choices.append(("Add without PDF", ("add", None)))
            else:
                choices.append(("Add", ("add", None)))
        if h.source == "mathscinet":
            for e, why in dups:
                if e.key == h.key:
                    choices.append((f"Update {e.key} from MathSciNet (keeps file & groups)", ("replace", e.key)))
                elif not e.mrnumber:
                    # typically: the arXiv preprint is in the library, this is the published version
                    choices.append((f"Replace {e.key} with this (keeps file & groups; key → {h.key}, "
                                    f"update your \\cite)", ("replace", e.key)))
        choices.append(("Cancel", None))
        title = f"Add {h.key} to {os.path.basename(self.core.cfg.bibpath)}?"
        self.app.push_screen(Choice(title, Group(*body), choices), lambda c: self._add_chosen(h, c))

    def _add_chosen(self, h: Hit, choice):
        if not choice:
            return
        what, key = choice
        if what == "show":
            self.set_mode("library", key)
            return
        self.busy_msg = (f"Downloading PDF for {h.key}…" if what == "dl_existing" else
                         f"Adding {h.key}…" + (" (downloading PDF)" if what == "add_dl" else ""))
        self._add_worker(h, what, key, self.pending_file)

    @work(thread=True, exclusive=True, group="add")
    def _add_worker(self, h: Hit, what: str, replace_key, pending):
        try:
            if what == "dl_existing":
                self.core.download(replace_key, h.pdf_url)
                key = replace_key
            else:
                key = self.core.add(h, download=(what == "add_dl"), link_file=pending,
                                    replace_key=replace_key if what == "replace" else None)
            err = None
        except Exception as ex:  # noqa: BLE001
            key, err = (h.key if h.key in self.core.bib.by_key else None), friendly_error(ex)
        self.app.call_from_thread(self._add_done, key, err, what)

    def _add_done(self, key, err, what):
        self.busy_msg = ""
        if err and not key:
            self.notify(err, title="could not add", severity="error", timeout=8)
            return
        if err:
            self.notify(f"added {key}, but: {err}", severity="warning", timeout=8)
        else:
            st = self.core.status.get(key)
            extra = " with PDF" if st == "ok" else ""
            verb = {"replace": "replaced", "dl_existing": "downloaded PDF for"}.get(what, "added")
            rel = self.core.bib.by_key[key].files[0] if st == "ok" and what != "dl_existing" else ""
            self.notify(f"{verb} {key}{extra}" + (f"\n{rel}" if rel else ""), title="papers.bib", timeout=5)
        self._cand_cache.clear()
        self._dup_cache.clear()
        self.update_header()
        if self._find_current is not None and self._from_find:
            self.modes["find"]._back_to_find(drop=self._find_current)
            return
        if self._find_current is not None and self.mode == "find":
            self.modes["find"]._drop_proposal(self._find_current)
            self._find_current = None
            return
        if (back := self._return_mode()) is not None:
            back.back()
            return
        self.saved_input["library"] = key
        self.set_mode("library", key)
