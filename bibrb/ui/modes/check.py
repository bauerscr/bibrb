"""The /check overview (see base.py for the interface): every check of the library with its count;
⏎ opens the list.  The checks that need no network run in the background when /check opens; the
online ones (MathSciNet, arXiv) run when chosen."""

from __future__ import annotations

from dataclasses import dataclass, field

from rich.text import Text

from ... import eprints as ep
from ... import publish as pub
from ...mismatches import check_all
from ..style import CORAL, GREEN, MUTED, RED, YELLOW
from .base import Mode, background


@dataclass
class CheckRow:
    id: str
    label: str
    help: str                   # for the preview: what it checks and what ⏎ does
    count: int | None = None    # None: still counting
    note: str = ""              # e.g. "3 with the same identifier"
    online: bool = False        # runs on ⏎ (MathSciNet / arXiv)
    severe: bool = False        # a count > 0 is a problem (red), not just something to review
    details: list[str] = field(default_factory=list)


class CheckMode(Mode):
    name = "check"
    label = "check"
    placeholder = "Filter checks"
    hints = "⏎ open the list · esc in a list comes back here · esc back"
    item_types = (CheckRow,)

    def __init__(self, main):
        super().__init__(main)
        self.rows: list[CheckRow] = []
        self.results: dict = {}             # id -> precomputed list (dups, journals, mismatches)
        self.opened: str | None = None      # mode opened from here (Esc returns)

    # --- rows ------------------------------------------------------------------------
    def items(self, q):
        terms = self.terms(q)
        rows = [r for r in self.rows if all(t in r.label.lower() for t in terms)]
        return rows, len(rows)

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        if x.online:
            t.append("  ⇢  ", style=CORAL)
        elif x.count is None:
            t.append("  …  ", style=MUTED)
        elif x.count == 0:
            t.append("  ✓  ", style=GREEN)
        else:
            t.append(f"{x.count:>4} ", style=f"bold {RED if x.severe else YELLOW}")
        t.append(x.label, style=MUTED if (x.count == 0 and not x.online) else "")
        if x.note:
            t.append(f"   {x.note}", style=MUTED)
        return t

    def preview(self, x):
        t = Text()
        t.append(x.label + "\n\n", style=f"bold {CORAL}")
        t.append(x.help + "\n", style="")
        if x.details:
            t.append("\n" + "\n".join(x.details[:40]) + "\n", style=MUTED)
        return t

    def primary(self, x):
        m = self.main
        if not x.online and x.count == 0:
            m.notify("nothing to do", timeout=1.5)
            return
        if x.count is None and not x.online:
            m.notify("still counting…", timeout=1.5)
            return
        self.opened = None
        if x.id == "broken":
            self._open("library", lambda: m.set_mode("library", "!pdf "))
        elif x.id == "nopdf":
            self._open("library", lambda: m.set_mode("library", "-pdf "))
        elif x.id == "unlinked":
            self._open("files", lambda: m.set_mode("files", ""))
        elif x.id == "dups":
            self._open("dups", lambda: m.modes["dups"]._dups_ready(self.results["dups"]))
        elif x.id == "journals":
            self._open("journals", lambda: m.modes["journals"]._journals_ready(self.results["journals"], False))
        elif x.id == "mismatches":
            self._open("mismatches", lambda: m.modes["mismatches"].show(self.results["mismatches"]))
        elif x.id == "msn":
            m.notify(x.help, title="MathSciNet", severity="warning", timeout=20)
        elif x.id == "errors":
            m.notify("\n".join(x.details[:6]), title="papers.bib cannot be read here", severity="error",
                     timeout=12)
        elif x.id == "export":
            m.export()
        elif x.id == "git":
            m.commit_dialog()
        elif x.id == "eprints":
            self._open("eprints", lambda: m.modes["eprints"].start_eprints(""))
        elif x.id == "publish":
            self._open("publish", lambda: m.modes["publish"].start_publish(""))
        elif x.id == "versions":
            self._open("versions", lambda: m.modes["versions"].start_versions(""))

    def _open(self, mode: str, go):
        go()
        if self.main.mode == mode:
            self.opened = mode

    def back(self):
        """Esc in a list opened from here: back to the overview, counted again."""
        self.opened = None
        self.start()

    # --- counting ----------------------------------------------------------------------
    def start(self, arg: str = ""):
        core = self.core
        core.reload_if_changed()
        st = core.stats()
        errors = list(core.bib.errors)
        pairs = core.linked_documents()
        dirty = core.git_dirty() if core.repo else []
        self.rows = [
            CheckRow("broken", "Entries whose document is missing on disk",
                     "The file field names a file that does not exist (moved or deleted).\n⏎ lists them (!pdf); "
                     "^l links the right file, ^d downloads it.", st["missing"], severe=True),
            CheckRow("mismatches", "Linked PDFs that seem to be a different paper",
                     "The PDF's arXiv stamp, title or authors do not fit the entry (see /check mismatches).\n"
                     "⏎ lists them.", None, severe=True),
            CheckRow("dups", "Duplicate entries",
                     "The same work entered twice (same arXiv id / MR number / DOI, or the same title).\n"
                     "⏎ lists them (see /check duplicates).", None),
            CheckRow("unlinked", "Documents not linked to any entry",
                     "PDFs in the library folders that no entry links.\n⏎ lists them (/check unlinked); "
                     "/check identify looks them up online.", st["unlinked_files"]),
            CheckRow("journals", "Journals with variant spellings",
                     "The same journal written in different ways (see /check journals).\n⏎ lists them.", None),
            CheckRow("nopdf", "Entries without a document",
                     "Entries with no file field.\n⏎ lists them (-pdf); ^d downloads, ^l links.", st["none"]),
        ]
        if errors:
            self.rows.insert(0, CheckRow("errors", "Entries papers.bib cannot parse",
                                         "These parts of papers.bib are not valid BibTeX and are skipped.",
                                         len(errors), severe=True, details=errors))
        self.rows += [
            CheckRow("export", "all.bib and the iPad index are older than papers.bib",
                     "⏎ runs /export.", int(core.needs_export())),
        ]
        acc = core.msn.access
        help_ = {"ok": "Full MathSciNet searches work.", "offline": "No internet connection.",
                 "": "Not checked yet: bibrb checks it when it starts and with every MathSciNet search.",
                 **self.main.MSN_HELP}[acc]
        note = {"ok": "full search", "expired": "pairing expired", "none": "no access from this network",
                "offline": "offline", "": "not checked yet"}[acc]
        self.rows.append(CheckRow("msn", "MathSciNet access", help_, 0 if acc in ("ok", "") else 1, note=note,
                                  severe=acc == "expired"))
        if core.repo:
            self.rows.append(CheckRow("git", "Uncommitted changes (git)",
                                      "⏎ commits (and pushes) papers.bib.", len(dirty), details=dirty))
        n_ep = len(ep.candidates(core.entries))
        n_pub = len(pub.candidates(core.entries))
        n_ver = len(core.arxiv_pdfs())
        self.rows += [
            CheckRow("eprints", "Missing arXiv ids", f"Asks MathSciNet, then arXiv, for the arXiv ids of "
                     f"{n_ep} entries without one (/check arxivids). ⏎ starts it.", online=True,
                     note=f"{n_ep} entries to ask about"),
            CheckRow("publish", "Published versions of preprints", f"Asks MathSciNet whether {n_pub} arXiv "
                     "preprints have been published (/check published). ⏎ starts it.", online=True,
                     note=f"{n_pub} preprints"),
            CheckRow("versions", "Newer arXiv versions of PDFs", f"Asks arXiv whether {n_ver} linked arXiv PDFs "
                     "have a newer version (/check updates). ⏎ starts it.", online=True, note=f"{n_ver} PDFs"),
        ]
        self.results = {}
        self.opened = None
        self.main.set_mode(self.name, "")
        self.main.busy_msg = "Checking the library…"
        self._worker(pairs)

    @background(exclusive=True, group="check")
    def _worker(self, pairs):
        call = self.main.app.call_from_thread
        groups = self.core.duplicate_groups()
        strong = sum(g.strong for g in groups)
        call(self._set, "dups", groups, len(groups), f"{strong} with the same identifier" if strong else "")
        jg = self.core.journal_groups()
        call(self._set, "journals", jg, len(jg), f"{sum(g.n_change for g in jg)} entries" if jg else "")
        found, unreadable = check_all(
            self.core.entries, pairs, self.main.modes["mismatches"].accepted,
            lambda i, n, f: call(self._busy, f"Reading PDFs {i}/{n}…"))
        call(self._set, "mismatches", found, len(found),
             f"{unreadable} scanned PDFs not checked" if unreadable else "")
        call(self._busy, "")

    def _busy(self, msg):
        self.main.busy_msg = msg

    def _set(self, id_, result, count, note):
        self.results[id_] = result
        for r in self.rows:
            if r.id == id_:
                r.count, r.note = count, note
        if self.main.mode == self.name:
            self.main.refresh_list(stay=True)
