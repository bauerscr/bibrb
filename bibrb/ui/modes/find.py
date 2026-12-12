"""The /check identify list (see base.py for the interface)."""

from __future__ import annotations

import os

from rich.console import Group
from rich.text import Text

from ... import latex
from ...lookup import Finder, Proposal
from ...sources import arxiv
from ..dialogs import Choice
from ..style import BLUE, CORAL, GREEN, MUTED, RED, YELLOW, _ellip
from .base import Mode, background


class FindMode(Mode):
    """/check identify: look up unlinked documents on MathSciNet / arXiv and add or link them."""
    name = "find"
    label = "identify"
    placeholder = "Filter documents"
    hints = "⏎ add / link (no match: search MathSciNet / arXiv) · ^s skip · ^o open file · /all 95 · esc stop/back"
    item_types = (Proposal,)

    def items(self, q):
        terms = self.terms(q)
        rows = [p for p in self.proposals
                if all(t in latex.normalize(p.file.rel + " " + (p.hit.title if p.hit else "")) for t in terms)]
        return rows, len(rows)

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        icon, style = {"pending": ("·", MUTED), "add": ("+", GREEN), "existing": ("⇢", BLUE),
                       "dup": ("=", MUTED), "none": ("–", MUTED), "error": ("!", RED)}[x.status]
        t.append(f"{icon} ", style=style)
        if x.status == "pending":
            t.append(x.file.rel, style=MUTED)
            return t
        sc = GREEN if x.score >= 95 else (YELLOW if x.score >= 75 else MUTED)
        t.append(f"{x.score:3.0f} " if x.hit else "    ", style=sc)
        badge = {"mathscinet": "MR ", "arxiv": "arX"}.get(x.hit.source, "   ") if x.hit else "   "
        t.append(badge + " ", style=CORAL if x.hit and x.hit.source == "mathscinet" else BLUE)
        half = max(20, (width - 12) // 2)
        t.append(f"{_ellip(x.file.name, half):<{half}}", style="" if x.status in ("add", "existing") else MUTED)
        t.append(" ⟷ ", style=CORAL)
        if x.status == "existing":
            t.append(x.entry_key + "  ", style=f"bold {BLUE}")
        t.append(x.hit.title if x.hit else x.note, style="" if x.status in ("add", "existing") else MUTED)
        return t

    def preview(self, x):
        return self.preview_proposal(x)

    def primary(self, x):
        self.accept_proposal(x)

    def skip(self, x):
        self._drop_proposal(x)
        return True

    def open(self, x):
        self.main.open_external(self.core.cfg.viewer, x.file.path)
        return True

    def accept_all(self, arg):
        try:
            thr = float(arg or 95)
        except ValueError:
            self.main.notify("usage: /all 95", severity="error")
            return
        self.accept_all_found(thr)

    def __init__(self, main):
        super().__init__(main)
        self.proposals: list = []
        self._finder = None
        self._find_current = None
        self._from_find = False               # an /mr or /arxiv search started from a /check identify row

    def _get_finder(self) -> Finder:
        if self._finder is None:
            cache = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                                 "bibrb", "lookup.json")
            self._finder = Finder(lambda q: arxiv.search(q)[0], self.core.msn.search, cache_path=cache)
        return self._finder

    def start_find(self, arg: str = ""):
        """/check identify: list the unlinked documents; ⏎ looks one up.  /check identify <words>: look up all unlinked
        documents whose path contains the words, in the background ('papers', 'books', 'inbox' =
        loose files in the library root; 'refresh' ignores cached results)."""
        words = arg.split()
        refresh = "refresh" in words
        inbox = "inbox" in words
        terms = [latex.normalize(w) for w in words if w not in ("refresh", "inbox")]
        files = sorted(self.core.unlinked_files(), key=lambda d: (d.folder != "", d.rel.lower()))
        files = [d for d in files if (not inbox or d.folder == "")
                 and all(t in d.normrel for t in terms)]
        if not files:
            self.main.notify("no unlinked documents match", timeout=2)
            return
        self.proposals = [Proposal(d) for d in files]
        self.main._cancel["find"].clear()
        self.main.set_mode("find", "")
        if not (terms or inbox):
            # no words: just the list; cached results are shown, the rest is looked up on ⏎
            f = self._get_finder()
            if not refresh:
                self.proposals = [f.cached(d) or Proposal(d) for d in files]
                for p in self.proposals:
                    if p.status != "pending":
                        self._classify(p)
                self.main.refresh_list()
            self.main.notify(f"{len(files)} unlinked documents · ⏎ looks one up · /check identify <words> looks up all "
                        "matching ones (e.g. /check identify papers, /check identify books, /check identify inbox)", title="find", timeout=8)
            return
        self.main.busy_msg = f"Looking up 0/{len(files)} documents…"
        self._find_worker(list(self.proposals), refresh)

    def start_files(self, docs: list):
        """Look up these documents right away (e.g. new ones that appeared in the library)."""
        docs = [d for d in docs if d.rel not in self.core.linked]
        if not docs:
            self.main.notify("the new documents are already linked", timeout=2)
            return
        self.proposals = [Proposal(d) for d in docs]
        self.main._cancel["find"].clear()
        self.main.set_mode("find", "")
        self.main.busy_msg = f"Looking up 0/{len(docs)} documents…"
        self._find_worker(list(self.proposals), False)

    @background(exclusive=True, group="find")
    def _find_worker(self, todo: list[Proposal], refresh: bool):
        f = self._get_finder()
        n = len(todo)
        for i, p in enumerate(todo):
            if self.main._cancel["find"].is_set():
                break
            new = f.lookup(p.file, refresh=refresh)
            self.main.app.call_from_thread(self._found, p, new, i + 1, n)
            if i % 10 == 9:
                f.save()
        f.save()
        self.main.app.call_from_thread(self._find_done, self.main._cancel["find"].is_set())

    def _classify(self, p: Proposal):
        """An 'add' proposal whose paper is already in the library: link (or duplicate PDF)."""
        if p.status == "add" and p.hit is not None:
            dups = self.core.find_duplicates(p.hit)
            if dups:
                e = dups[0][0]
                p.entry_key = e.key
                p.status = "dup" if self.core.status.get(e.key) == "ok" else "existing"

    def _found(self, old: Proposal, new: Proposal, done: int, total: int):
        self._classify(new)
        try:
            i = self.proposals.index(old)
        except ValueError:
            return                                  # skipped meanwhile
        self.proposals[i] = new
        if self.main.busy_msg and total:
            self.main.busy_msg = f"Looking up {done}/{total} documents…"
        if self.main.mode == "find" and not self.main.input.value.startswith("/"):
            sel = self.main.selected()
            self.main.refresh_list(stay=True)
            if sel is old:
                self.main.update_preview()

    @background(group="find-now")
    def _priority_lookup(self, p: Proposal):
        new = self._get_finder().lookup(p.file)
        self.main.app.call_from_thread(self._priority_found, p, new)

    def _priority_found(self, old: Proposal, new: Proposal):
        self._found(old, new, 0, 0)
        if new in self.proposals and self.main.mode == "find":
            self.main.results.cursor = next((i for i, x in enumerate(self.main.items) if x is new), self.main.results.cursor or 0)
            if new.status == "pending":
                return
            self.accept_proposal(new)            # add / link dialog, or the no-match options

    def _find_done(self, cancelled: bool):
        self.main.busy_msg = ""
        c = {s: sum(p.status == s for p in self.proposals) for s in ("add", "existing", "dup", "none", "error")}
        self.main.notify(("stopped · " if cancelled else "") +
                    f"{c['add']} to add · {c['existing']} to link · {c['dup']} duplicates · "
                    f"{c['none']} not found" + (f" · {c['error']} errors" if c["error"] else ""),
                    title="find", timeout=8)

    def _drop_proposal(self, p: Proposal):
        self.proposals = [q for q in self.proposals if q is not p and q.file.rel != p.file.rel]
        self.main.refresh_list(stay=True)

    def accept_proposal(self, p: Proposal):
        if p.status == "pending":
            # look this one up right now (next to the background lookup), then continue
            self.main.notify(f"looking up {p.file.name}…", timeout=2)
            self._priority_lookup(p)
            return
        if p.status in ("existing", "dup") and p.entry_key in self.core.bib.by_key:
            e = self.core.bib.by_key[p.entry_key]
            extra = f"\n(it already links {', '.join(e.files)}, which will be replaced)" if e.files else ""
            self.main.app.push_screen(
                Choice(f"Link to {e.key}?", Text.assemble((p.file.rel + "\n→ ", ""), (e.title, "bold"), (extra, YELLOW)),
                       [(f"Link {p.file.name} to {e.key}", True), ("Cancel", False)]),
                lambda ok: ok and (self.main._do_link(e, p.file), self._drop_proposal(p)))
            return
        if p.status in ("none", "error"):
            self._no_match_options(p)
            return
        self.main.pending_file = p.file
        self._find_current = p
        self.main.add_flow(p.hit)

    def _no_match_options(self, p: Proposal):
        """Nothing convincing found: add the best guess anyway, search by hand, open or skip.
        The queries need the PDF's first page: read in the background."""
        self._no_match_worker(p)

    @background(group="first-page")
    def _no_match_worker(self, p: Proposal):
        from ...lookup import file_hints, first_page, query
        au, words = file_hints(p.file, first_page(p.file.path))
        self.main.app.call_from_thread(self._show_no_match, p, query(au, words, "mr"), query(au, words, "arxiv"))

    def _show_no_match(self, p: Proposal, q_mr: str, q_ax: str):
        body = Text()
        body.append(p.file.rel + "\n", style="bold")
        body.append((p.note or "no convincing match") + "\n", style=MUTED)
        choices: list[tuple[str, object]] = []
        if p.hit is not None:
            body.append(f"\nbest guess ({p.score:.0f}): ", style=MUTED)
            body.append(f"{p.hit.title}\n", style="")
            choices.append((f"Add the best guess: {_ellip(p.hit.title, 60)} ({p.score:.0f})", "guess"))
        choices += [(f"Search MathSciNet:  {q_mr or '(edit the query)'}", "mr"),
                    (f"Search arXiv:  {q_ax or '(edit the query)'}", "arxiv"),
                    ("Open the PDF", "open"), ("Skip this document", "skip"), ("Cancel", None)]

        def done(c):
            if c == "guess":
                self.main.pending_file = p.file
                self._find_current = p
                self.main.add_flow(p.hit)
            elif c in ("mr", "arxiv"):
                self._find_current = p
                self._from_find = True
                self.main.set_mode(c, q_mr if c == "mr" else q_ax)
                self.main.pending_file = p.file
                self.main.update_hints()
                if (q_mr if c == "mr" else q_ax):
                    self.main.online_search(c, q_mr if c == "mr" else q_ax)
            elif c == "open":
                self.main.open_external(self.core.cfg.viewer, p.file.path)
            elif c == "skip":
                self._drop_proposal(p)
        self.main.app.push_screen(Choice("No convincing match", body, choices), done)

    def _back_to_find(self, drop: Proposal | None = None):
        """Return from an /mr or /arxiv search started in /check identify, at the same document."""
        cur = self._find_current
        self._from_find = False
        self._find_current = None
        self.main.set_mode("find")
        if drop is not None:
            self._drop_proposal(drop)
        elif cur is not None:
            idx = next((i for i, x in enumerate(self.main.items) if x is cur), None)
            if idx is not None:
                self.main.results.cursor = idx

    def accept_all_found(self, thr: float):
        todo = [p for p in self.proposals if p.status in ("add", "existing") and p.hit and p.score >= thr]
        if not todo:
            self.main.notify(f"nothing to accept with score ≥ {thr:.0f}", timeout=2)
            return
        body = Text()
        for p in todo[:40]:
            body.append(f"{p.score:3.0f} ", style=MUTED)
            body.append("link → " + p.entry_key if p.status == "existing" else "add " + p.hit.key,
                        style=BLUE if p.status == "existing" else GREEN)
            body.append(f"  {p.file.name}\n", style=MUTED)
        if len(todo) > 40:
            body.append(f"… and {len(todo) - 40} more\n", style=MUTED)

        def op(p):
            if p.status == "existing":
                self.core.link(p.entry_key, p.file)
                return "linked"
            if p.hit.key in self.core.bib.by_key:
                return "skipped"
            self.core.add(p.hit, link_file=p.file)
            return "added"

        def finish(done, errors):
            done_files = {p.file.rel for p, _ in done}
            self.proposals = [p for p in self.proposals if p.file.rel not in done_files]
            n = {w: sum(r == w for _, r in done) for w in ("added", "linked")}
            self.main.notify(f"added {n['added']} · linked {n['linked']}"
                        + (f" · {len(errors)} failed: {errors[0][0].file.name}: {errors[0][1]}" if errors else ""),
                        title="find", severity="warning" if errors else "information", timeout=6)
            self.main.after_change()

        def done(ok):
            if ok:
                self.main._bulk("Adding / linking", todo, op, finish)
        self.main.app.push_screen(Choice(f"Accept {len(todo)} results with score ≥ {thr:.0f}?", body,
                                    [("Add / link all", True), ("Cancel", False)]), done)

    def preview_proposal(self, p: Proposal):
        t = Text()
        t.append(p.file.name + "\n", style="bold")
        t.append(p.file.rel + "\n", style=MUTED)
        if p.file.folder == "":
            t.append("in library root: will be moved to papers/ when linked\n", style=YELLOW)
        msg = {"pending": "waiting for lookup…" if self.main.busy_msg else "⏎ looks it up", "none": "no convincing match",
               "error": "lookup failed", "add": "⏎ add this entry and link the file",
               "existing": f"already in the library as {p.entry_key}: ⏎ link the file to it",
               "dup": f"already in the library as {p.entry_key}, which has a file (duplicate PDF?)"}[p.status]
        t.append("\n" + msg + "\n", style=GREEN if p.status in ("add", "existing") else MUTED)
        if p.note:
            t.append(p.note + "\n", style=MUTED)
        if p.hit:
            t.append(f"score {p.score:.0f}\n", style=MUTED)
            return Group(t, Text(""), self.main.preview_hit(p.hit))
        t.append("\n⏎ to search MathSciNet or arXiv for this file.", style=MUTED)
        return t
