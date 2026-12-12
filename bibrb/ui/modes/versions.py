"""The /check updates list (see base.py for the interface)."""

from __future__ import annotations

import os

from rich.console import Group
from rich.text import Text

from ... import latex
from ... import versions as vers
from ...sources import arxiv
from ..dialogs import Choice
from ..style import CORAL, GREEN, MUTED, RED, YELLOW, _ellip
from .base import ReviewMode, background


class VersionsMode(ReviewMode):
    """/check updates: linked arXiv PDFs with a newer arXiv version."""
    name = "versions"
    label = "updates"
    placeholder = "Filter entries"
    hints = "⏎ download newer version and replace · ^o open arXiv page · ^s skip · /all update all · esc back"
    item_types = (vers.VersionCheck,)
    attr = "version_checks"
    order = {"newer": 0, "pending": 1, "error": 2, "current": 3}

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        e = self.core.bib.by_key.get(x.key)
        icon, style = {"pending": ("·", MUTED), "newer": ("↑", GREEN), "current": ("✓", MUTED),
                       "error": ("!", RED)}[x.status]
        t.append(f"{icon} ", style=style)
        t.append(f"{_ellip(x.key, 16):<16} ", style=CORAL if x.status == "newer" else MUTED)
        t.append(f"{x.arxiv:<16} ", style=MUTED)
        t.append(f"{x.label:<10} ", style=f"bold {GREEN}" if x.status == "newer" else MUTED)
        t.append(e.title if e else "", style="" if x.status == "newer" else MUTED)
        return t

    def preview(self, x):
        e = self.core.bib.by_key.get(x.key)
        t = Text()
        t.append(f"arXiv:{x.arxiv}\n", style=f"bold {CORAL}")
        t.append(f"your PDF: v{x.local}   {os.path.relpath(x.path, self.core.cfg.root)}\n")
        if x.latest:
            t.append(f"latest:   v{x.latest}   ({x.latest_date})\n", style=GREEN if x.status == "newer" else "")
        if x.status == "newer":
            t.append("\n⏎ download v" + str(x.latest) + " and replace the PDF (same file name; "
                     "the old version goes to the trash)\n", style=MUTED)
            if e and x.latest_title and latex.normalize(x.latest_title) != latex.normalize(e.title):
                t.append(f"\nthe title changed:\n  {x.latest_title}\n", style=YELLOW)
        elif x.status == "current":
            t.append("\nup to date\n", style=MUTED)
        return Group(t, Text(""), self.main.preview_entry(e)) if e else t

    def primary(self, x):
        if x.status == "newer":
            self._update_versions([x])
        elif x.status == "current":
            self.main.notify(f"{x.key} is up to date (v{x.local})", timeout=2)

    def open(self, x):
        self.main.open_external(self.core.cfg.viewer, f"https://arxiv.org/abs/{x.arxiv}")
        return True

    def accept_all(self, arg):
        newer = [c for c in self.version_checks if c.status == "newer"]
        if not newer:
            self.main.notify("all checked arXiv PDFs are up to date", timeout=2)
            return
        body = Text()
        for c in newer[:40]:
            body.append(f"{c.key:<16} ", style=CORAL)
            body.append(f"{c.arxiv:<16} {c.label}\n", style=GREEN)
        self.main.app.push_screen(Choice(f"Replace {len(newer)} PDFs by their latest arXiv version?", body,
                                         [("Download and replace all (old versions to the trash)", True),
                                          ("Cancel", False)]),
                                  lambda ok: ok and self._update_versions(newer))

    def __init__(self, main):
        super().__init__(main)
        self.version_checks: list = []

    def start_versions(self, arg: str = ""):
        keys = {e.key for e in self.core.search(arg, limit=1_000_000)[0]} if arg.strip() else None
        pdfs = [(e, p) for e, p in self.core.arxiv_pdfs() if keys is None or e.key in keys]
        if not pdfs:
            self.main.notify("no linked PDFs of entries with an arXiv id", timeout=3)
            return
        self.version_checks = [vers.VersionCheck(e.key, e.arxiv_id, p) for e, p in pdfs]
        self.main.set_mode("versions", "")
        self.main.busy_msg = f"Reading the arXiv stamp of {len(pdfs)} PDFs…"
        self._versions_worker(list(self.version_checks))

    @background(exclusive=True, group="versions")
    def _versions_worker(self, checks: list[vers.VersionCheck]):
        arxiv_pdfs = []
        for c in checks:
            c.local = vers.local_version(c.path, c.arxiv)
            if c.local:
                arxiv_pdfs.append(c)
        not_arxiv = len(checks) - len(arxiv_pdfs)
        self.main.app.call_from_thread(self._versions_progress, arxiv_pdfs,
                                  f"Asking arXiv about {len(arxiv_pdfs)} papers…")
        try:
            latest = vers.latest_versions([c.arxiv for c in arxiv_pdfs],
                                          lambda q, n: arxiv.search(q, max_results=n)[0])
        except Exception as ex:  # noqa: BLE001
            self.main.app.call_from_thread(self.main.notify, f"arXiv: {ex}", severity="error", timeout=8)
            latest = {}
        for c in arxiv_pdfs:
            if c.arxiv in latest:
                c.latest, c.latest_date, c.latest_title = latest[c.arxiv]
                c.status = "newer" if c.latest > c.local else "current"
            else:
                c.status = "error"
        self.main.app.call_from_thread(self._versions_done, arxiv_pdfs, not_arxiv)

    def _versions_progress(self, checks, msg):
        self.version_checks = checks
        self.main.busy_msg = msg
        if self.main.mode == "versions":
            self.main.refresh_list()

    def _versions_done(self, checks, not_arxiv: int):
        self.main.busy_msg = ""
        self.version_checks = checks
        if self.main.mode == "versions":
            self.main.refresh_list()
        n = sum(c.status == "newer" for c in checks)
        self.main.notify(f"{n} of {len(checks)} arXiv PDFs have a newer version"
                    + (f" · {not_arxiv} linked PDFs are not arXiv PDFs (journal versions), left alone"
                       if not_arxiv else ""), title="versions", timeout=8)

    def _update_versions(self, checks):
        self.main.busy_msg = f"Downloading {len(checks)} newer version{'s' if len(checks) != 1 else ''}…"
        self._update_versions_worker(list(checks))

    @background(exclusive=True, group="download")
    def _update_versions_worker(self, checks):
        done, errors = [], []
        for c in checks:
            try:
                self.core.update_arxiv_pdf(c.key, c.arxiv, c.latest, c.path)
                done.append(c)
            except Exception as ex:  # noqa: BLE001
                errors.append(f"{c.key}: {ex}")
        self.main.app.call_from_thread(self._versions_updated, done, errors)

    def _versions_updated(self, done, errors):
        self.main.busy_msg = ""
        for c in done:
            c.local, c.status = c.latest, "current"
        if self.main.mode == "versions":
            self.main.refresh_list(stay=True)
        msg = (f"{done[0].key}: replaced by arXiv v{done[0].latest}" if len(done) == 1
               else f"replaced {len(done)} PDFs by their latest arXiv version")
        self.main.notify(msg + (f" · {len(errors)} failed: {errors[0]}" if errors else ""), title="versions",
                    severity="warning" if errors else "information", timeout=6)
