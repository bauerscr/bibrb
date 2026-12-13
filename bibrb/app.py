"""bibrb — a snappy terminal UI for a BibTeX library of papers and books."""

from __future__ import annotations

import os
import subprocess
import threading
import time

from rich.console import Group
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Input, Static

from .ui.modes.base import Mode
from .ui.modes.check import CheckMode, CheckRow
from .ui.modes.cites import CitesMode
from .ui.modes.dups import DupsMode
from .ui.modes.eprints import EprintsMode
from .ui.modes.files import FilesMode
from .ui.modes.find import FindMode
from .ui.modes.history import HistoryMode
from .ui.modes.journals import JournalsMode
from .ui.modes.match import MatchMode
from .ui.modes.mismatches import MismatchesMode
from .ui.modes.publish import PublishMode
from .ui.modes.text import TextHit, TextMode
from .ui.modes.versions import VersionsMode
from .ui.commands import (menu, CHECK_BY_NAME, CHECKS, CMD_BY_NAME, Command, CommandGroup, Completion,
                          MODE_LABEL, PLACEHOLDER)
from .ui.dialogs import Choice, Help
from .ui.downloads import DownloadsMixin
from .ui.entry import EntryMixin
from .ui.marks import MarksMixin
from .ui.online import OnlineMixin
from .ui.style import (_ellip, bib_highlight, open_external, page_command, BLUE, CORAL, GREEN, MUTED, RED,
                       SPINNER, THEME, YELLOW)
from .ui.sync import POLL_SECONDS, SyncMixin
from . import config as configmod, eprints as ep, filters as flt, latex, publish as pub, versions as vers
from .bibfile import Entry
from .cites import Cited
from .core import BusyError, ConflictError, Core
from .duplicates import DupGroup
from .fulltext import default_path as fulltext_path, FullText
from .history import Version
from .journals import Group as JGroup
from .lookup import Proposal
from .mismatches import Mismatch
from .pdfs import DocFile
from .sources import friendly_error, Hit
from .widgets import VList

# ═════════════════════════════════════════════════════════════════ main
def _mode_attr(mode: str, attr: str):
    """main.<attr> is the state of a mode (kept for shared code and tests)."""
    return property(lambda self: getattr(self.modes[mode], attr),
                    lambda self, v: setattr(self.modes[mode], attr, v))


RETURNING = ("files", "cites")        # lists that /mr and /arxiv searches return to


class Main(SyncMixin, DownloadsMixin, OnlineMixin, MarksMixin, EntryMixin, Screen):
    BINDINGS = [
        Binding("up", "move(-1)", show=False, priority=True),
        Binding("down", "move(1)", show=False, priority=True),
        Binding("pageup", "move(-15)", show=False, priority=True),
        Binding("pagedown", "move(15)", show=False, priority=True),
        Binding("ctrl+home", "move(-100000)", show=False, priority=True),
        Binding("ctrl+end", "move(100000)", show=False, priority=True),
        Binding("escape", "escape", show=False, priority=True),
        Binding("tab", "complete", show=False, priority=True),
        Binding("ctrl+c", "ctrl_c", show=False, priority=True),
        Binding("ctrl+o", "open", show=False, priority=True),
        Binding("ctrl+l", "link", show=False, priority=True),
        Binding("ctrl+e", "edit", show=False, priority=True),
        Binding("ctrl+y", "copy", show=False, priority=True),
        Binding("ctrl+r", "reload", show=False, priority=True),
        Binding("ctrl+s", "skip", show=False, priority=True),
        Binding("delete", "delete_key", show=False, priority=True),
        Binding("ctrl+p", "publish_one", show=False, priority=True),
        Binding("ctrl+d", "download", show=False, priority=True),
        Binding("ctrl+g", "groups", show=False, priority=True),
        Binding("ctrl+z", "undo", show=False, priority=True),
        Binding("ctrl+t", "mark", show=False, priority=True),
        Binding("ctrl+n", "new_documents", show=False, priority=True),
        Binding("shift+down", "mark_move(1)", show=False, priority=True),
        Binding("shift+up", "mark_move(-1)", show=False, priority=True),
    ]

    version_checks = _mode_attr("versions", "version_checks")

    eprint_props = _mode_attr("eprints", "eprint_props")

    publish_props = _mode_attr("publish", "publish_props")

    dup_groups = _mode_attr("dups", "dup_groups")

    journal_groups = _mode_attr("journals", "journal_groups")

    match_pairs = _mode_attr("match", "match_pairs")

    proposals = _mode_attr("find", "proposals")
    _finder = _mode_attr("find", "_finder")
    _find_current = _mode_attr("find", "_find_current")
    _from_find = _mode_attr("find", "_from_find")

    _file_cand_cache = _mode_attr("files", "_file_cand_cache")

    def __init__(self, core: Core):
        super().__init__()
        self.core = core
        self.modes: dict = {}          # name -> Mode (see bibrb/ui/modes)
        self.modes["files"] = FilesMode(self)
        self.modes["find"] = FindMode(self)
        self.modes["match"] = MatchMode(self)
        self.modes["journals"] = JournalsMode(self)
        self.modes["dups"] = DupsMode(self)
        self.modes["publish"] = PublishMode(self)
        self.modes["eprints"] = EprintsMode(self)
        self.modes["versions"] = VersionsMode(self)
        self.modes["mismatches"] = MismatchesMode(self)
        self.modes["cites"] = CitesMode(self)
        self.modes["check"] = CheckMode(self)
        self.modes["text"] = TextMode(self)
        self.modes["history"] = HistoryMode(self)
        self.fulltext: FullText | None = None      # full-text index of the PDFs (/text)
        self._ft_stop = threading.Event()
        self.mode = "library"
        self.items: list = []
        self.total = 0
        self.hits: dict[str, list[Hit]] = {"arxiv": [], "mr": []}
        self.last_query: dict[str, str] = {"arxiv": "", "mr": ""}
        self.saved_input: dict[str, str] = {}
        self.pending_file: DocFile | None = None
        self.busy_msg = ""
        self._spin = 0
        self._last_ctrl_c = 0.0
        self._cand_cache: dict[str, list] = {}
        self._preview_timer = None
        self._dup_cache: dict = {}
        self.marked: dict[str, None] = {}      # keys of marked entries, in the order marked
        self.filter = flt.Filter()
        self.sort: tuple[str, bool] | None = None
        self._anchor = None   # last selected entry / file / group (survives typing a /command)
        self._quit_exported = False
        self._replacing: set[str] = set()     # entries whose current PDF is replaced by the download
        self._cancel = {job: threading.Event() for job in ("find", "publish", "eprints")}

    # ---------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        yield Static(id="header")
        with Horizontal(id="main"):
            yield VList(self.render_item, id="results", empty="no matches",
                        selectable=lambda x: not isinstance(x, CommandGroup))
            preview = VerticalScroll(id="preview")
            preview.can_focus = False          # the prompt keeps the keyboard; the wheel still scrolls
            with preview:
                yield Static(id="preview-body")
        yield Static(id="busy")
        yield Static(id="status")
        with Horizontal(id="prompt"):
            yield Static(id="chip")
            yield Static("›", id="caret")
            yield Input(id="input")
        with Horizontal(id="hints"):
            yield Static(id="hint-left")
            yield Static(id="hint-right")

    def on_mount(self):
        self.query_one(Input).focus()
        self.set_interval(0.1, self._tick)
        self.core.msn.on_access_change = self._msn_access_from_thread
        self._msn_probe_worker()
        self._warm_worker()
        self.new_docs: list[str] = []            # new unlinked documents noticed (^n looks them up)
        self._folder_snap: dict[str, int] | None = None
        self._folder_candidates: dict[str, int] = {}
        if self.core.cfg.watch_folders:
            self.set_interval(POLL_SECONDS, self._poll_folders)
        self.update_header()
        self.set_mode("library")
        if self.core.repo:
            self._remote_check_worker()
        if self.core.bib.errors:
            self.notify(f"{len(self.core.bib.errors)} entries could not be parsed: {self.core.bib.errors[0]}",
                        severity="warning", timeout=10)

    # new documents in the library folders --------------------------------------

    # MathSciNet access -----------------------------------------------------------

    @work(thread=True, group="warm")
    def _warm_worker(self):
        self.core.warm()
        if self.core.cfg.fulltext:
            try:
                self.fulltext = FullText(fulltext_path(self.core.cfg.root))
            except Exception as ex:  # noqa: BLE001
                self.app.call_from_thread(self.notify, f"full-text index: {ex}", severity="warning")
                return
            self._fulltext_worker()

    @work(thread=True, exclusive=True, group="fulltext")
    def _fulltext_worker(self):
        """Bring the full-text index up to date (only new and changed PDFs are read)."""
        n = self.fulltext.update(list(self.core.lib.files), stop=self._ft_stop)
        if n:
            self.app.call_from_thread(self._fulltext_updated)

    def _fulltext_updated(self):
        if self.mode == "text":
            self.refresh_list(stay=True)

    def on_unmount(self):
        self._ft_stop.set()

    @property
    def input(self) -> Input:
        return self.query_one(Input)

    @property
    def results(self) -> VList:
        return self.query_one("#results", VList)

    # ---------------------------------------------------------- chrome
    def update_header(self):
        s = self.core.stats()
        t = Text()
        t.append(" ✻ bibrb ", style=f"bold {CORAL}")
        path = self.core.cfg.bibpath.replace(os.path.expanduser('~'), '~')
        if len(path) > 40:
            path = "…/" + os.path.basename(path)
        t.append(f" {path}", style=MUTED)
        t.append("  ·  ", style=MUTED)
        t.append(f"{s['entries']} entries", style="")
        t.append("  ·  ", style=MUTED)
        t.append(f"● {s['ok']}", style=GREEN)
        t.append(" linked  ", style=MUTED)
        if s["missing"]:
            t.append(f"✗ {s['missing']}", style=RED)
            t.append(" missing  ", style=MUTED)
        t.append(f"{s['unlinked_files']}", style=YELLOW)
        t.append(" unlinked files", style=MUTED)
        if self.core.repo:
            dirty = self.core.git_dirty()
            t.append("  ·  ", style=MUTED)
            t.append("⎇ uncommitted" if dirty else "⎇ committed", style=YELLOW if dirty else MUTED)
        access = self.core.msn.access
        if access:
            t.append("  ·  ", style=MUTED)
            t.append(*{"ok": ("MathSciNet ✓", MUTED), "expired": ("MathSciNet: pairing expired", RED),
                       "none": ("MathSciNet: no access", YELLOW), "offline": ("offline", YELLOW)}[access])
        self.query_one("#header", Static).update(t)

    def completions(self, q: str) -> list[Completion]:
        name, _, arg = q[1:].partition(" ")
        cmd = "/" + CMD_BY_NAME[name.lower()].name + " "
        if CMD_BY_NAME[name.lower()].name == "check":
            a = arg.strip().lower()
            if " " in a:                        # past the name: arguments of that check
                return []
            return [Completion(f"{c.name} {c.args}".strip(), f"/check {c.name} ", c.help)
                    for c in CHECKS if not a or c.name.startswith(a) or any(x.startswith(a) for x in c.alias)]
        if CMD_BY_NAME[name.lower()].name == "sort":
            a = arg.strip().lower()
            return [Completion(k, cmd + k, d) for k, d in flt.SORTS.items() if not a or k.startswith(a)]
        return [Completion(lab, None if new == "" and lab != "clear" else cmd + new, det)
                for lab, new, det in flt.complete(arg, self.core.journals, self.core.authors,
                                                  groups=self.core.groups)]

    def update_status(self):
        st = self.query_one("#status", Static)
        show = self.mode == "library" and (self.filter.active or self.sort is not None)
        st.display = show
        if not show:
            return
        t = Text()
        if self.filter.active:
            t.append("⧩ ", style=f"bold {CORAL}")
            t.append(self.filter.describe(), style=CORAL)
            t.append("   ")
        if self.sort is not None:
            t.append("⇅ ", style=f"bold {CORAL}")
            t.append(flt.describe_sort(self.sort), style=CORAL)
            t.append("   ")
        t.append("esc on empty prompt clears", style=MUTED)
        st.update(t)

    def update_hints(self):
        h = self.modes[self.effective_mode].hints if self.effective_mode in self.modes else {
            "library": "⏎ open PDF · ^l link · ^d download · ^g groups · ^e edit · ^y key · ^p published? · ^t mark · "
                       "del delete · ^z undo · ? help",
            "arxiv": "⏎ search · ⏎ again to add selected · ^o abstract · esc back",
            "mr": "⏎ search · ⏎ again to add selected · ^o MathSciNet page · esc back",
            "cmd": "⏎ run · tab complete · esc cancel",
        }[self.effective_mode]
        if self.effective_mode == "cmd" and isinstance(self.selected(), Completion):
            h = "tab complete · ⏎ apply · ↑↓ choose · esc cancel"
        if self.mode in ("arxiv", "mr") and self.pending_file:
            h = f"adding for file: {self.pending_file.name} · " + h
        if self.effective_mode == "library" and self.marked:
            h = (f"{len(self.marked)} marked: ^y copy keys · ^g groups · ^d download · del delete · "
                 "/export marked FILE · ^t / shift+↑↓ mark · esc unmark all")
        self.query_one("#hint-left", Static).update(Text(h, style=MUTED))
        if self.effective_mode in ("arxiv", "mr", "cmd"):
            right = f"{len(self.items)}"
        else:
            right = f"{min(len(self.items), self.total)} / {self.total}" if self.total > len(self.items) else f"{self.total}"
        self.query_one("#hint-right", Static).update(Text(right, style=MUTED))

    def _tick(self):
        ft = self.fulltext
        if self.mode == "text" and ft is not None and ft.running and (not self.busy_msg or
                                                                         self.busy_msg.startswith("Indexing")):
            done, total = ft.progress
            self.busy_msg = f"Indexing the PDFs {done}/{total} (searching those indexed so far)…"
        elif self.busy_msg.startswith("Indexing the PDFs") and not (ft and ft.running and self.mode == "text"):
            self.busy_msg = ""
        busy = self.query_one("#busy", Static)
        if self.busy_msg:
            self._spin = (self._spin + 1) % len(SPINNER)
            busy.display = True
            busy.update(Text.assemble((SPINNER[self._spin] + " ", f"bold {CORAL}"), (self.busy_msg, CORAL),
                                      ("  (esc to dismiss)", MUTED)))
        elif busy.display:
            busy.display = False

    @property
    def effective_mode(self) -> str:
        return "cmd" if self.input.value.startswith("/") else self.mode

    def _return_mode(self):
        """The list an /mr or /arxiv search was started from, to go back to after adding (or Esc)."""
        if self.mode in ("arxiv", "mr"):
            for name in RETURNING:
                if self.modes[name].came_from is not None:
                    return self.modes[name]
        return None

    def set_mode(self, mode: str, text: str | None = None):
        if self.mode in ("library", "files", "match") and not self.input.value.startswith("/"):
            self.saved_input[self.mode] = self.input.value
        if mode not in ("arxiv", "mr"):
            self.pending_file = None
            for name in RETURNING:
                if mode != name:
                    self.modes[name].came_from = None
        chk = self.modes["check"]
        if chk.opened is not None and mode not in (chk.opened, "check", "arxiv", "mr"):
            chk.opened = None                   # went elsewhere: Esc no longer returns to /check
        self.mode = mode
        chip = self.query_one("#chip", Static)
        m = self.modes.get(mode)
        label = m.label if m else MODE_LABEL[mode]
        chip.update(Text(f" {label} ", style=f"bold #151515 on {CORAL}") if label else "")
        chip.display = bool(label)
        self.input.placeholder = m.placeholder if m else PLACEHOLDER[mode]
        with self.input.prevent(Input.Changed):
            self.input.value = self.saved_input.get(mode, "") if text is None else text
            self.input.cursor_position = len(self.input.value)
        self.refresh_list()

    # ---------------------------------------------------------- list
    @staticmethod
    def _item_id(x):
        """Identity of a row that survives rebuilding the list (results replace their objects)."""
        if isinstance(x, Entry):
            return ("e", x.key)
        if isinstance(x, Proposal):
            return ("p", x.file.rel)
        if isinstance(x, DocFile):
            return ("f", x.rel)
        if isinstance(x, (ep.EprintProposal, pub.PublishProposal, vers.VersionCheck)):
            return (type(x).__name__, x.key)
        if isinstance(x, Mismatch):
            return ("mm", x.id)
        if isinstance(x, Cited):
            return ("c", x.key)
        if isinstance(x, CheckRow):
            return ("chk", x.id)
        if isinstance(x, TextHit):
            return ("txt", x.rel)
        if isinstance(x, Version):
            return ("v", x.sha)
        if isinstance(x, DupGroup):
            return ("d", tuple(x.keys))
        if isinstance(x, JGroup):
            return ("j", x.target)
        if isinstance(x, Hit):
            return ("h", x.source, x.key)
        if isinstance(x, tuple) and len(x) == 3:
            return ("m", x[0].key, x[1].rel)
        return ("o", id(x))

    def refresh_list(self, keep: object = None, stay: bool = False):
        """Rebuild the list.  `keep`: select this item.  `stay`: keep the selected item (or `keep`)
        selected and on the same screen line (for results arriving in the background); if it went
        away (e.g. a linked entry in a list of entries without PDF), stay at the same position."""
        if stay:
            sel = self.selected()
            old_cursor = self.results.cursor or 0
            old_row = old_cursor - self.results.top
            old_top = self.results.top
        q = self.input.value
        mode = self.effective_mode
        if mode == "cmd" and " " in q and CMD_BY_NAME.get(q[1:].split(" ")[0].lower()) in (
                CMD_BY_NAME["filter"], CMD_BY_NAME["sort"], CMD_BY_NAME["check"]):
            items = self.completions(q)
            self.items, self.total = items, len(items)
        elif mode == "cmd":
            self.items, best = menu(q[1:].split(" ")[0], self.mode)
            self.total = sum(isinstance(x, Command) for x in self.items)
            if keep is None:
                keep = best
        elif mode in self.modes:
            self.items, self.total = self.modes[mode].items(q)
        elif mode == "library":
            self.items, self.total = self.core.search(q, limit=1_000_000, flt=self.filter, sort=self.sort)
        elif mode in ("arxiv", "mr"):
            self.items = self.hits[mode]
            self.total = len(self.items)
        idx, kept = 0, False
        if keep is not None:
            for i, x in enumerate(self.items):
                if x is keep or (isinstance(x, Entry) and (
                        (isinstance(keep, str) and x.key == keep) or (isinstance(keep, Entry) and x.key == keep.key))):
                    idx, kept = i, True
                    break
        self.results.set_empty(self.modes[mode].empty_text() if mode in self.modes else
                               "⏎ to search" if mode in ("arxiv", "mr") else
                               "no matches")
        top = 0
        if stay:
            want = self._item_id(sel) if sel is not None else None
            found = idx if kept else None if keep is not None else \
                next((i for i, x in enumerate(self.items) if self._item_id(x) == want), None)
            if found is not None:
                idx, top = found, max(0, found - old_row)
            else:                                   # the selected row went away: stay where we were
                idx, top = min(old_cursor, max(0, len(self.items) - 1)), old_top
        self.results.set_items(self.items, idx, top)
        self.update_hints()
        self.update_status()

    def on_resize(self, ev):
        self.query_one("#preview").display = self.size.width >= 100

    # keep the keyboard in the prompt: clicks elsewhere (e.g. when coming back from the browser),
    # closed dialogs or the terminal regaining focus must not leave Enter / typing without a target
    def on_descendant_focus(self, event):
        if event.widget is not self.input:
            self.call_after_refresh(self.input.focus)

    def on_screen_resume(self, event):
        self.input.focus()

    def _mode_for(self, x):
        """The current mode, if row `x` is one of its kinds of rows."""
        m = self.modes.get(self.mode)
        return m if m is not None and m.item_types and isinstance(x, m.item_types) else None

    def render_item(self, x, width: int) -> Text:
        m = self._mode_for(x)
        if m is not None:
            r = m.render(x, width)
            if r is not None:
                return r
        t = Text(no_wrap=True, overflow="ellipsis")
        if isinstance(x, Completion):
            t.append(f"{x.label}", style=f"bold {CORAL}" if x.insert is not None else MUTED)
            if x.detail:
                t.append(f"  {x.detail}", style=MUTED)
        elif isinstance(x, CommandGroup):
            t.append(x.title, style=f"bold {MUTED}")
        elif isinstance(x, Command):
            t.append(f"  /{x.name:<11}", style=f"bold {CORAL}")
            t.append(f"{x.args:<19}", style=MUTED)
            t.append(f"{x.key:<4}", style=f"bold {CORAL}")
            t.append(x.help, style=MUTED)
        elif isinstance(x, Entry):
            st = self.core.status.get(x.key)
            if self.marked:
                t.append("▌" if x.key in self.marked else " ", style=f"bold {CORAL}")
            t.append({"ok": "● ", "missing": "✗ ", "none": "○ "}[st],
                     style={"ok": GREEN, "missing": RED, "none": "#555555"}[st])
            t.append(f"{_ellip(latex.short_authors(x.last_names), 24):<24} ", style=BLUE)
            t.append(f"{x.year or '':>4}  ", style=MUTED)
            t.append(x.title or x.key)
        elif isinstance(x, Hit):
            have = bool(self.dups(x))
            t.append("◆ " if have else "  ", style=YELLOW)
            t.append(f"{_ellip(latex.short_authors([latex.last_name(a) for a in x.authors]), 24):<24} ", style=BLUE)
            t.append(f"{x.year:>4}  ", style=MUTED)
            t.append(x.title)
            t.append(f"  {x.key}", style=MUTED)
        return t

    def selected(self):
        return self.results.selected

    @on(VList.Highlighted, "#results")
    def _highlighted(self, ev):
        # remember the real selection: while a /command is typed the list shows the menu instead
        if ev.item is not None and not isinstance(ev.item, (Command, Completion)):
            self._anchor = ev.item
        # debounce: the preview (syntax highlighting, PDF guesses) is the slow part
        if self._preview_timer is not None:
            self._preview_timer.stop()
        self._preview_timer = self.set_timer(0.03, self.update_preview)

    @on(VList.Selected, "#results")
    def _clicked(self, ev):
        self.primary()

    # ---------------------------------------------------------- preview
    def update_preview(self):
        x = self.selected()
        body = self.query_one("#preview-body", Static)
        self.query_one("#preview").scroll_home(animate=False)
        if x is None:
            body.update(Text("no matches" if self.mode != "arxiv" and self.mode != "mr" else
                             "⏎ to search", style=MUTED))
            return
        m = self._mode_for(x)
        if m is not None and (r := m.preview(x)) is not None:
            body.update(r)
            return
        if isinstance(x, Command):
            body.update(Text.assemble((f"/{x.name} {x.args}\n\n", f"bold {CORAL}"), x.help))
        elif isinstance(x, Entry):
            body.update(self.preview_entry(x))
        elif isinstance(x, Hit):
            body.update(self.preview_hit(x))

    def _bib_syntax(self, raw: str):
        return bib_highlight(raw)

    def preview_entry(self, e: Entry):
        t = Text()
        t.append(e.title or "(no title)", style="bold")
        t.append("\n")
        t.append("; ".join(e.authors) + "\n", style=BLUE)
        venue = " · ".join(x for x in [e.venue, e.year] if x)
        if venue:
            t.append(venue + "\n", style=MUTED)
        t.append("\n")
        t.append(f"{e.key}", style=f"bold {CORAL}")
        t.append(f"  @{e.type}\n", style=MUTED)
        st = self.core.status[e.key]
        if st == "ok":
            for f in e.files:
                t.append("● ", style=GREEN)
                t.append(f + "\n")
        elif st == "missing":
            for f in e.files:
                t.append("✗ ", style=RED)
                t.append(f + "  (not found)\n", style=RED)
        else:
            t.append("○ no file", style=MUTED)
            cands = self.candidates(e)
            if cands:
                t.append("  — ^l to link, best guesses:\n", style=MUTED)
                pw = max(20, self.query_one("#preview").size.width - 10)
                for d, s in cands[:3]:
                    t.append(f"   {s:3.0f} ", style=GREEN if s >= 90 else MUTED)
                    t.append(_ellip(d.rel, pw) + "\n")
            else:
                t.append("\n")
        if e.get("groups"):
            t.append(f"groups: {e.get('groups')}\n", style=MUTED)
        if e.arxiv_id and not e.mrnumber:
            t.append("arXiv preprint · ^p: look for the published version on MathSciNet\n", style=CORAL)
        return Group(t, Text(""), self._bib_syntax(e.raw))

    def dups(self, h: Hit):
        k = (h.source, h.key)
        if k not in self._dup_cache:
            self._dup_cache[k] = self.core.find_duplicates(h)
        return self._dup_cache[k]

    def candidates(self, e: Entry):
        if e.key not in self._cand_cache:
            self._cand_cache[e.key] = self.core.lib.candidates(e, self.core.unlinked_files(), limit=8)
        return self._cand_cache[e.key]

    def preview_hit(self, h: Hit):
        t = Text()
        t.append(h.title + "\n", style="bold")
        t.append("; ".join(h.authors) + "\n", style=BLUE)
        t.append(" · ".join(x for x in [h.venue, h.year] if x) + "\n", style=MUTED)
        dups = self.dups(h)
        if dups:
            t.append("\n")
            for e, why in dups:
                t.append("◆ already in library: ", style=YELLOW)
                t.append(e.key, style=f"bold {YELLOW}")
                t.append(f"  ({why})\n", style=YELLOW)
        parts = [t]
        if h.abstract:
            parts.append(Text("\n" + h.abstract + "\n", style="#b0b0b0"))
        parts += [Text(""), self._bib_syntax(h.bibtex)]
        return Group(*parts)

    # ---------------------------------------------------------- input
    @on(Input.Changed, "#input")
    def _changed(self, ev: Input.Changed):
        if ev.value == "?":  # '?' on an empty prompt opens help
            with self.input.prevent(Input.Changed):
                self.input.value = ""
            self.app.push_screen(Help())
            return
        if self.effective_mode in ("arxiv", "mr"):
            self.update_hints()   # online modes search on ⏎ only
            return
        self.refresh_list()

    @on(Input.Submitted, "#input")
    def _submitted(self, ev):
        self.primary()

    def primary(self):
        q = self.input.value
        if q.startswith("/"):
            self.run_command(q)
            return
        x = self.selected()
        if self.mode in ("arxiv", "mr"):
            if q.strip() and q.strip() != self.last_query[self.mode]:
                self.online_search(self.mode, q.strip())
            elif isinstance(x, Hit):
                self.add_flow(x)
            return
        if x is None:
            return
        m = self._mode_for(x)
        if m is not None:
            m.primary(x)
            return
        if isinstance(x, Entry):
            if self.core.status[x.key] == "ok":
                self.action_open()
            else:
                self.action_link()

    def action_move(self, d: int):
        self.results.move(d)

    def action_escape(self):
        if getattr(self, "_watch", None) is not None:
            self.stop_download_watch()
            self.notify("stopped waiting for the download", timeout=2)
            return
        if self.busy_msg:
            if self.mode in self._cancel:
                self._cancel[self.mode].set()       # stops only the job of this list
            self.busy_msg = ""
        elif self.input.value:
            self.input.value = ""
            if self.mode in ("arxiv", "mr"):
                self.refresh_list()
        elif self.mode in ("arxiv", "mr") and self._from_find:
            self.modes["find"]._back_to_find()
        elif (back := self._return_mode()) is not None:
            back.back()
        elif self.modes["check"].opened is not None and self.mode == self.modes["check"].opened:
            self.modes["check"].back()
        elif self.mode != "library":
            self.set_mode("library")
        elif self.marked:
            self.marked.clear()
            self.notify("marks cleared", timeout=1.5)
            self.refresh_list(stay=True)
        elif self.filter.active or self.sort is not None:
            self.filter, self.sort = flt.Filter(), None
            self.notify("filter and sort cleared", timeout=1.5)
            self.refresh_list()

    def action_ctrl_c(self):
        if self.input.value:
            self.input.value = ""
            return
        now = time.monotonic()
        if now - self._last_ctrl_c < 1.5:
            self.request_quit()
        else:
            self._last_ctrl_c = now
            self.notify("Press ^c again to exit", timeout=1.5)

    def action_complete(self):
        q = self.input.value
        x = self.selected()
        new = None
        if q.startswith("/") and " " not in q and isinstance(x, Command):
            new = f"/{x.name} "
            if x.name == "filter" and self.filter.active:
                new += self.filter.describe() + " "   # edit the current filter
        elif isinstance(x, Completion) and x.insert is not None:
            new = x.insert
        if new is not None:
            self.input.value = new
            self.input.cursor_position = len(new)

    # ---------------------------------------------------------- commands
    def run_command(self, q: str):
        name, _, arg = q[1:].partition(" ")
        cmd = CMD_BY_NAME.get(name.lower())
        picked = self.selected()
        if cmd is None:
            x = self.selected()
            if isinstance(x, Command):
                cmd = x
            else:
                self.notify(f"unknown command /{name}", severity="error")
                return
        arg = arg.strip()
        with self.input.prevent(Input.Changed):
            self.input.value = ""
        self.refresh_list(keep=self._anchor)   # back to the list, with the previous selection
        n = cmd.name
        if n == "check" and arg:                # /check <what> [args]: one of the review lists
            sub, _, rest = arg.partition(" ")
            c = CHECK_BY_NAME.get(sub.lower())
            if c is None:
                starts = [c for c in CHECKS if c.name.startswith(sub.lower())]
                if isinstance(picked, Completion) and (picked.insert or "").startswith("/check "):
                    c = CHECK_BY_NAME.get(picked.insert.split()[1])
                elif len(starts) == 1:
                    c = starts[0]
            if c is None:
                self.notify(f"/check {sub}: unknown; tab after /check lists the checks", severity="error")
                return
            n, arg = c.name, rest.strip()
        if n == "all":
            self.accept_all(arg)
        elif n == "groups":
            self.action_groups()
        elif n == "published":
            self.modes["publish"].start_publish(arg)
        elif n == "updates":
            self.modes["versions"].start_versions(arg)
        elif n == "mismatches":
            self.modes["mismatches"].start(arg)
        elif n == "cites":
            self.modes["cites"].start(arg)
        elif n == "check":
            self.modes["check"].start(arg)
        elif n == "history":
            self.modes["history"].start(arg)
        elif n == "text":
            if self.fulltext is not None and not self.fulltext.running:
                self._fulltext_worker()             # pick up new PDFs first (fast when nothing changed)
            self.set_mode("text", arg)
        elif n == "arxivids":
            self.modes["eprints"].start_eprints(arg)
        elif n == "download":
            self.download_entry()
        elif n == "duplicates":
            self.modes["dups"].start_duplicates()
        elif n == "identify":
            self.modes["find"].start_find(arg)
        elif n == "journals":
            self.modes["journals"].start_uniformize(all_=arg.lower() == "all")
        elif n == "as":
            self.modes["journals"].journal_as(arg)
        elif n == "filter":
            self.apply_filter(arg)
        elif n == "sort":
            self.apply_sort(arg)
        elif n in ("arxiv", "mr"):
            self.start_online(n, arg)
        elif n == "unlinked":
            self.set_mode("files")
        elif n == "autolink":
            self.modes["match"].start_match()
        elif n == "library":
            self.set_mode("library")
        elif n == "nopdf":
            self.set_mode("library", "-pdf ")
        elif n == "broken":
            self.set_mode("library", "!pdf ")
        elif n == "link":
            self.action_link()
        elif n == "open":
            self.action_open()
        elif n == "edit":
            self.action_edit()
        elif n == "copy":
            self.action_copy()
        elif n == "unlink":
            self.unlink_selected()
        elif n == "export" and arg.split(" ")[0] == "marked":
            self.export_marked(arg[len("marked"):].strip())
        elif n == "export":
            self.export()
        elif n == "mark":
            self.mark_command(arg)
        elif n == "reload":
            self.action_reload()
        elif n == "undo":
            self.action_undo()
        elif n == "help":
            self.app.push_screen(Help())
        elif n == "commit":
            self.commit_dialog(arg)
        elif n == "pull":
            self.start_pull()
        elif n == "quit":
            self.request_quit()

    # git -----------------------------------------------------------------

    # bulk changes -----------------------------------------------------------------
    def _bulk(self, verb: str, items: list, op, finish):
        """Apply op(item) to many items: in the background with progress when there are several
        (each change still goes through the core's one-writer lock), directly for a single one.
        finish(done, errors) runs on the UI thread; errors are (item, message)."""
        items = list(items)
        if len(items) <= 1:
            done, errors = [], []
            for it in items:
                try:
                    done.append((it, op(it)))
                except Exception as ex:  # noqa: BLE001
                    errors.append((it, friendly_error(ex)))
            finish(done, errors)
            return
        self.busy_msg = f"{verb} 0/{len(items)}…"
        self._bulk_worker(verb, items, op, finish)

    @work(thread=True, exclusive=True, group="bulk")
    def _bulk_worker(self, verb: str, items: list, op, finish):
        done, errors = [], []
        for i, it in enumerate(items):
            try:
                done.append((it, op(it)))
            except Exception as ex:  # noqa: BLE001
                errors.append((it, friendly_error(ex)))
            self.app.call_from_thread(self._bulk_progress, f"{verb} {i + 1}/{len(items)}…")
        self.app.call_from_thread(self._bulk_finish, finish, done, errors)

    def _bulk_progress(self, msg: str):
        self.busy_msg = msg

    def _bulk_finish(self, finish, done, errors):
        self.busy_msg = ""
        finish(done, errors)

    # filter and sort -----------------------------------------------------
    def apply_filter(self, arg: str):
        if arg.lower() == "clear":
            arg = ""
        try:
            f = flt.Filter.parse(arg)
        except ValueError as ex:
            self.notify(str(ex), title="/filter", severity="error")
            with self.input.prevent(Input.Changed):
                self.input.value = f"/filter {arg}"
                self.input.cursor_position = len(self.input.value)
            return
        self.filter = f
        if self.mode != "library":
            self.set_mode("library")
        else:
            self.refresh_list()
        if f.active:
            self.notify(f"{self.total} entries match", timeout=2)

    def apply_sort(self, arg: str):
        try:
            self.sort = flt.parse_sort(arg) if arg else None
        except ValueError as ex:
            self.notify(str(ex), title="/sort", severity="error")
            return
        if self.mode != "library":
            self.set_mode("library")
        else:
            self.refresh_list()

    # ---------------------------------------------------------- actions
    def _sel_entry(self) -> Entry | None:
        x = self.selected()
        if self.effective_mode == "cmd":
            return None
        if isinstance(x, Entry):
            return x
        if isinstance(x, tuple):
            return x[0]
        if isinstance(x, (Mismatch, Cited)):
            return self.core.bib.by_key.get(x.key)
        if isinstance(x, TextHit) and x.keys:
            return self.core.bib.by_key.get(x.keys[0])
        return None

    def action_open(self):
        x = self.selected()
        m = self._mode_for(x)
        if m is not None and m.open(x):
            return
        viewer = self.core.cfg.viewer
        if isinstance(x, Entry):
            p = self.core.entry_path(x)
            if p:
                open_external(viewer, p)
                self.notify(f"opening {os.path.basename(p)}", timeout=2)
            elif x.get("url") or x.get("doi"):
                open_external(viewer, x.get("url") or "https://doi.org/" + x.get("doi"))
            else:
                self.notify("no file for this entry — ^l to link one", severity="warning")
        elif isinstance(x, Hit):
            url = (f"https://arxiv.org/abs/{x.arxiv}" if x.source == "arxiv"
                   else f"https://mathscinet.ams.org/mathscinet/article?mr={x.mrnumber}")
            open_external(viewer, url)

    def action_copy(self):
        if self._use_marks():
            keys = ",".join(self.marked)
            self.app.copy_to_clipboard(keys)
            self.notify(f"copied {len(self.marked)} keys: {_ellip(keys, 70)}", timeout=3)
            return
        e = self._sel_entry()
        key = e.key if e else (self.selected().key if isinstance(self.selected(), Hit) else None)
        if key:
            self.app.copy_to_clipboard(key)
            self.notify(f"copied {key}", timeout=1.5)

    def _safely(self, action, keep=None) -> bool:
        """Run a core change from the UI; show busy / conflict / other errors instead of raising."""
        try:
            action()
        except BusyError as ex:
            self.notify(str(ex), title="busy", severity="warning", timeout=5)
            return False
        except Exception as ex:  # noqa: BLE001
            self.notify(str(ex), title="not done", severity="error", timeout=8)
            return False
        self.after_change(keep=keep)
        return True

    # marked entries ------------------------------------------------------------

    def action_undo(self):
        """^z: put papers.bib back as it was before the last change (asks first)."""
        steps = self.core.undo_stack
        if not steps:
            self.notify("nothing to undo in this session", timeout=2)
            return
        body = Text()
        body.append(steps[-1].label + "\n\n", style=f"bold {CORAL}")
        body.append("papers.bib goes back to how it was before this change. Files that were moved, "
                    "downloaded or put in the trash stay where they are."
                    + (f"\n\n{len(steps) - 1} earlier change{'s' if len(steps) != 2 else ''} can be undone after this."
                       if len(steps) > 1 else ""), style=MUTED)

        def done(ok):
            if not ok:
                return
            try:
                label = self.core.undo()
            except (ConflictError, BusyError, ValueError) as ex:
                self.notify(str(ex), title="undo", severity="error", timeout=8)
                return
            self.after_change()
            self.notify(f"undone: {label}", title="papers.bib", timeout=4)
        self.app.push_screen(Choice("Undo the last change?", body, [("Undo", True), ("Cancel", False)]), done)

    def action_reload(self):
        try:
            self.core.refresh(rescan=True)
        except BusyError as ex:
            self.notify(str(ex), title="busy", severity="warning", timeout=5)
            return
        self._cand_cache.clear()
        self.update_header()
        self.refresh_list(keep=self._sel_key())
        self.notify("reloaded", timeout=1.5)

    def _sel_key(self):
        e = self._sel_entry()
        return e.key if e else None

    def open_external(self, viewer: str, target: str):
        open_external(viewer, target)

    def open_at_page(self, path: str, page: int):
        """Open a PDF at a page (config page_viewer, else evince); without such a viewer, just open it."""
        cmd = page_command(self.core.cfg.page_viewer, path, page)
        if cmd is None:
            self.open_external(self.core.cfg.viewer, path)
            self.notify(f"opened {os.path.basename(path)}: go to p. {page} (set page_viewer in the config to "
                        "open at the page)", timeout=5)
            return
        try:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        except OSError as ex:
            self.notify(f"{cmd[0]}: {ex}", title="page_viewer", severity="error", timeout=6)

    def after_change(self, keep=None):
        """Refresh after a change: select `keep` if given, otherwise stay where we are (if the row
        went away, e.g. a linked document in /check identify or a linked entry in a -pdf list, the
        next one is selected)."""
        self._cand_cache.clear()
        self._file_cand_cache.clear()
        self._dup_cache.clear()
        for k in [k for k in self.marked if k not in self.core.bib.by_key]:
            del self.marked[k]
        self.update_header()
        self.refresh_list(keep=keep, stay=True)

    # link a document to an entry ------------------------------------------

    # groups --------------------------------------------------------------------

    # download a PDF for an entry ---------------------------------------------

    # wait for a PDF downloaded in the browser ---------------------------------
    WATCH_LIMIT = 15 * 60

    # published versions of preprints ------------------------------------------

    # edit in $EDITOR -----------------------------------------------------

    # online search ---------------------------------------------------------

    # add an online hit -----------------------------------------------------

    # review lists: ^s and /all ---------------------------------------
    def action_skip(self):
        x = self.selected()
        m = self._mode_for(x)
        if m is not None and m.skip(x):
            return

    def accept_all(self, arg: str):
        (self.modes.get(self.mode) or Mode(self)).accept_all(arg)

    # export ----------------------------------------------------------------




class BibApp(App):
    TITLE = "bibrb"
    ENABLE_COMMAND_PALETTE = False      # ^p is used for "look for the published version"
    CSS = """
    Screen { background: $background; }
    #header { height: 1; margin: 0 0 1 0; }
    #main { height: 1fr; }
    #results { width: 1fr; height: 1fr; padding: 0 1 0 1; }
    #preview { width: 44%; border-left: solid #2e2e2e; padding: 0 1 0 2; scrollbar-size-vertical: 1; }
    #busy { height: 1; padding: 0 1; display: none; }
    #status { height: 1; padding: 0 1; display: none; }
    #prompt { height: 3; border: round #555555; padding: 0 1; margin: 0 0 0 0; }
    #prompt:focus-within { border: round #888888; }
    #chip { width: auto; height: 1; margin: 0 1 0 0; }
    #caret { width: 2; color: $primary; text-style: bold; }
    #input { border: none; height: 1; padding: 0; background: $background; }
    #input:focus { border: none; background-tint: transparent; }
    #input > .input--placeholder { color: #666666; }
    #hints { height: 1; padding: 0 2; }
    #hint-left { width: 1fr; }
    #hint-right { width: auto; }

    ModalScreen { align: center middle; background: black 50%; }
    #dialog { width: 90; max-width: 95%; height: auto; max-height: 90%; border: round $primary;
              background: $surface; padding: 0 2; }
    #dialog.wide { width: 120; }
    #dlg-title { margin: 1 0 0 0; }
    #dlg-sub { margin: 0 0 1 0; }
    #dlg-body { height: auto; max-height: 30; margin: 1 0; }
    #dlg-choices { height: auto; }
    #dlg-hint { margin: 1 0 1 0; }
    #pick-prompt { height: 3; border: round #555555; padding: 0 1; }
    #pick-caret { width: 2; color: $primary; text-style: bold; }
    #pick-input { border: none; height: 1; padding: 0; background: $surface; }
    #pick-list { height: 20; }
    """

    def __init__(self, core: Core):
        super().__init__()
        self.core = core

    def on_mount(self):
        self.register_theme(THEME)
        self.theme = "bibrb"
        self.push_screen(Main(self.core))

    def on_app_focus(self, event):
        # back from the browser / another window: put the cursor into the prompt again
        if isinstance(self.screen, Main):
            self.screen.input.focus()

    async def action_quit(self):
        # ^q: route through the commit-before-quit check
        for scr in self.screen_stack:
            if isinstance(scr, Main):
                if self.screen is scr:
                    scr.request_quit()
                return
        self.exit()


def main():
    import argparse

    ap = argparse.ArgumentParser(prog="bibrb", description="Terminal UI for a BibTeX library.")
    ap.add_argument("--config", default=configmod.CONFIG_PATH)
    ap.add_argument("--bib", help="BibTeX file (overrides config)")
    ap.add_argument("--library", help="library root (overrides config)")
    ap.add_argument("--print-config", action="store_true", help="print an example config and exit")
    ap.add_argument("--mathscinet-login", action="store_true",
                    help="pair bibrb with your institution's MathSciNet subscription (AMS remote access); "
                         "run once while on the institution's network / VPN / sshuttle")
    a = ap.parse_args()
    if a.print_config:
        print(configmod.EXAMPLE)
        return
    try:
        cfg = configmod.load(a.config)
    except configmod.ConfigError as ex:
        raise SystemExit(f"bibrb: {ex}")
    if a.mathscinet_login:
        from . import msnlogin
        raise SystemExit(msnlogin.run(a.config, ipv4=cfg.mathscinet_ipv4))
    if a.library:
        cfg.library = a.library
    if a.bib:
        cfg.bibfile = os.path.abspath(os.path.expanduser(a.bib))
    BibApp(Core(cfg)).run()


if __name__ == "__main__":
    main()
