"""The /check arxivids list (see base.py for the interface)."""

from __future__ import annotations

import os

from rich.console import Group
from rich.text import Text

from ... import eprints as ep
from ...lookup import RateLimit
from ...sources import arxiv
from ..dialogs import Choice
from ..style import CORAL, GREEN, MUTED, RED, _ellip
from .base import ReviewMode, background


class EprintsMode(ReviewMode):
    """/check arxivids: missing arXiv ids, from MathSciNet and then an arXiv search."""
    name = "eprints"
    label = "arXiv ids"
    placeholder = "Filter entries"
    hints = "⏎ add arXiv id · ^s skip · ^o open arXiv page · /all add all found · esc stop/back"
    item_types = (ep.EprintProposal,)
    attr = "eprint_props"
    order = {"found": 0, "pending": 1, "error": 2, "none": 3}

    def text_of(self, p, entry):
        return p.key + " " + entry.title + " " + p.arxiv

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        e = self.core.bib.by_key.get(x.key)
        icon, style = {"pending": ("·", MUTED), "found": ("+", GREEN), "none": ("–", MUTED),
                       "error": ("!", RED)}[x.status]
        t.append(f"{icon} ", style=style)
        t.append(f"{_ellip(x.key, 16):<16} ", style=CORAL if x.status == "found" else MUTED)
        if x.status == "found":
            t.append(f"{x.arxiv:<16} ", style=f"bold {GREEN}")
            t.append(f"{'MR ' if x.source == 'MathSciNet' else 'arX'} ", style=MUTED)
        else:
            t.append(" " * 21)
        t.append(e.title if e else "", style="" if x.status == "found" else MUTED)
        return t

    def preview(self, x):
        e = self.core.bib.by_key.get(x.key)
        t = Text()
        if x.status == "found":
            t.append(f"arXiv:{x.arxiv}", style=f"bold {GREEN}")
            t.append(f"  (from {x.source})\n", style=MUTED)
            if x.arxiv_title:
                t.append(x.arxiv_title + "\n", style="")
            t.append("⏎ adds  eprint = {" + x.arxiv + "}, archiveprefix = {arXiv}\n\n", style=MUTED)
        else:
            t.append({"pending": "looking…", "none": "no arXiv version found",
                      "error": "lookup failed"}[x.status] + (f": {x.note}" if x.note else "") + "\n\n",
                     style=MUTED)
        return Group(t, self.main.preview_entry(e)) if e else t

    def primary(self, x):
        if x.status == "found":
            self._apply_eprints([x])

    def open(self, x):
        if not x.arxiv:
            return False
        self.main.open_external(self.core.cfg.viewer, f"https://arxiv.org/abs/{x.arxiv}")
        return True

    def accept_all(self, arg):
        found = [p for p in self.eprint_props if p.status == "found"]
        if not found:
            self.main.notify("no arXiv ids found (yet)", timeout=2)
            return
        body = Text()
        for p in found[:40]:
            body.append(f"{p.key:<16} ", style=CORAL)
            body.append(f"arXiv:{p.arxiv:<16}", style=GREEN)
            body.append(f" {p.source}\n", style=MUTED)
        if len(found) > 40:
            body.append(f"… and {len(found) - 40} more\n", style=MUTED)
        self.main.app.push_screen(Choice(f"Add {len(found)} arXiv ids?", body, [("Add all", True), ("Cancel", False)]),
                                  lambda ok: ok and self._apply_eprints(found))

    def __init__(self, main):
        super().__init__(main)
        self.eprint_props: list = []

    def start_eprints(self, arg: str = ""):
        entries = ep.candidates(self.core.search(arg, limit=1_000_000)[0] if arg.strip() else self.core.entries)
        if not entries:
            self.main.notify("all matching entries have an arXiv id", timeout=3)
            return
        self.eprint_props = [ep.EprintProposal(e.key) for e in entries]
        self.main._cancel["eprints"].clear()
        self.main.set_mode("eprints", "")
        self.main.busy_msg = f"Asking MathSciNet about {sum(1 for e in entries if e.mrnumber)} MR entries…"
        self._eprint_worker([e.key for e in entries])

    @background(exclusive=True, group="eprints")
    def _eprint_worker(self, keys: list[str]):
        by = self.core.bib.by_key
        entries = [by[k] for k in keys if k in by]
        cache_path = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                                  "bibrb", "eprints.json")
        cache = ep.EprintCache(cache_path)
        # 1. MathSciNet, in batches
        mrs = [e for e in entries if e.mrnumber]
        try:
            m = ep.msn_matches(self.core.msn, [e.mrnumber for e in mrs]) if mrs else {}
        except Exception as ex:  # noqa: BLE001
            m = None
            self.main.app.call_from_thread(self.main.notify, f"MathSciNet: {ex}", severity="warning")
        if m is None and mrs:
            self.main.app.call_from_thread(self.main.notify, "no MathSciNet access (VPN / sshuttle / pairing?): "
                                      "using arXiv search only", severity="warning", timeout=8)
        updates = []
        for e in mrs:
            if m and e.mrnumber in m:
                updates.append(ep.EprintProposal(e.key, "found", m[e.mrnumber], "MathSciNet"))
        self.main.app.call_from_thread(self._eprints_found, updates)
        # 2. arXiv search for the rest
        done_keys = {u.key for u in updates}
        rest = [e for e in entries if e.key not in done_keys]
        todo = [e for e in rest if ep.worth_arxiv_search(e)]
        self.main.app.call_from_thread(self._eprints_found,
                                  [ep.EprintProposal(e.key, "none", note=f"before {ep.ARXIV_START}")
                                   for e in rest if not ep.worth_arxiv_search(e)])
        rate = RateLimit(0)                 # arXiv's 3 s limit is enforced in arxiv.search
        search = lambda q: arxiv.search(q)[0]  # noqa: E731
        for i, e in enumerate(todo):
            if self.main._cancel["eprints"].is_set():
                break
            p = cache.get(e)
            if p is None:
                p = ep.search_one(e, search, rate)
                cache.put(e, p)
                if i % 10 == 9:
                    cache.save()
            self.main.app.call_from_thread(self._eprints_found, [p], f"Searching arXiv {i + 1}/{len(todo)}…")
        cache.save()
        self.main.app.call_from_thread(self._eprints_done)

    def _eprints_found(self, updates, msg: str | None = None):
        idx = {p.key: i for i, p in enumerate(self.eprint_props)}
        for u in updates:
            if u.key in idx:
                self.eprint_props[idx[u.key]] = u
        if msg and self.main.busy_msg:
            self.main.busy_msg = msg
        if self.main.mode == "eprints" and not self.main.input.value.startswith("/"):
            self.main.refresh_list(stay=True)

    def _eprints_done(self):
        self.main.busy_msg = ""
        n = sum(p.status == "found" for p in self.eprint_props)
        self.main.notify(f"{n} arXiv ids found · /all adds them all", title="arXiv ids", timeout=8)

    def _apply_eprints(self, props):
        try:
            n = self.core.add_eprints({p.key: (p.arxiv, p.primaryclass) for p in props})
        except Exception as ex:  # noqa: BLE001
            self.main.notify(str(ex), title="could not add arXiv ids", severity="error", timeout=8)
            return
        keys = {p.key for p in props}
        self.eprint_props = [p for p in self.eprint_props if p.key not in keys]
        self.main._dup_cache.clear()
        self.main.update_header()
        self.main.refresh_list(stay=True)
        self.main.notify(f"added {n} arXiv id{'s' if n != 1 else ''}", title="papers.bib", timeout=4)
