"""bibrb — a snappy terminal UI for a BibTeX library of papers and books."""

from __future__ import annotations

import os
import shlex
import subprocess
import tempfile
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

from . import config as configmod
from . import latex
from .bibfile import BibParseError, Entry
from .core import BusyError, ConflictError, Core
from .journals import Group as JGroup
from . import eprints as ep
from . import publish as pub
from . import versions as vers
from .duplicates import DupGroup
from .lookup import Proposal
from . import filters as flt
from .pdfs import DocFile
from .sources import Hit, friendly_error
from .sources import arxiv
from .widgets import VList

from .ui.commands import (CHECK_BY_NAME, CHECKS, CMD_BY_NAME, MODE_LABEL, PLACEHOLDER, Command, CommandGroup,
                          Completion, menu)
from .ui.dialogs import Choice, Help, Picker
from .ui.modes.files import FilesMode
from .ui.modes.base import Mode
from .ui.modes.find import FindMode
from .ui.modes.match import MatchMode
from .ui.modes.journals import JournalsMode
from .ui.modes.dups import DupsMode
from .ui.modes.publish import PublishMode
from .ui.modes.eprints import EprintsMode
from .ui.modes.versions import VersionsMode
from .ui.modes.mismatches import MismatchesMode
from .ui.modes.cites import CitesMode
from .ui.modes.check import CheckMode, CheckRow
from .ui.modes.text import TextHit, TextMode
from .fulltext import FullText, default_path as fulltext_path
from .cites import Cited
from .mismatches import Mismatch
from .ui.style import (BLUE, CORAL, GREEN, MUTED, RED, SPINNER, THEME, YELLOW, _ellip, bib_highlight,
                       open_external, page_command)

# ═════════════════════════════════════════════════════════════════ main
def _mode_attr(mode: str, attr: str):
    """main.<attr> is the state of a mode (kept for shared code and tests)."""
    return property(lambda self: getattr(self.modes[mode], attr),
                    lambda self, v: setattr(self.modes[mode], attr, v))


RETURNING = ("files", "cites")        # lists that /mr and /arxiv searches return to


class Main(Screen):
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
        self._warm_worker()
        self.update_header()
        self.set_mode("library")
        if self.core.repo:
            self._remote_check_worker()
        if self.core.bib.errors:
            self.notify(f"{len(self.core.bib.errors)} entries could not be parsed: {self.core.bib.errors[0]}",
                        severity="warning", timeout=10)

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
        """Rebuild the list.  `keep`: select this item.  `stay`: keep the selected item selected
        and on the same screen line (for results arriving in the background)."""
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
        idx = 0
        if keep is not None:
            for i, x in enumerate(self.items):
                if x is keep or (isinstance(x, Entry) and (
                        (isinstance(keep, str) and x.key == keep) or (isinstance(keep, Entry) and x.key == keep.key))):
                    idx = i
                    break
        self.results.set_empty(self.modes[mode].empty_text() if mode in self.modes else
                               "⏎ to search" if mode in ("arxiv", "mr") else
                               "no matches")
        top = 0
        if stay:
            want = self._item_id(sel) if sel is not None else None
            found = next((i for i, x in enumerate(self.items) if self._item_id(x) == want), None)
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
    def _git_body(self, message: str) -> Text:
        t = Text()
        repo = self.core.repo
        t.append(f"{repo.top.replace(os.path.expanduser('~'), '~')}", style=BLUE)
        info = repo.branch_info()
        if info:
            t.append(f"  ({info})", style=MUTED)
        t.append("\n\n")
        for p in self.core.git_dirty():
            t.append("M ", style=YELLOW)
            t.append(os.path.relpath(p, repo.top) + "\n")
        t.append("\n" + message + "\n", style="")
        return t

    def commit_dialog(self, message: str = ""):
        if not self.core.repo:
            self.notify(f"{self.core.cfg.bibpath} is not in a git repository "
                        "(set bibfile in the config to a file inside a repo)", severity="warning", timeout=6)
            return
        if not self.core.git_dirty():
            self.notify("nothing to commit", timeout=2)
            return
        msg = message or self.core.commit_message()
        self.app.push_screen(
            Choice("Commit to git", self._git_body(msg),
                   [("Commit and push", "push"), ("Commit only", "commit"), ("Cancel", None)]),
            lambda c: c and self._run_git(msg, push=(c == "push"), quit_after=False))

    @work(thread=True, exclusive=True, group="git-check")
    def _remote_check_worker(self):
        """On start: fetch; if the remote is ahead, pull right away (git_pull_on_start), unless the
        bib file has uncommitted changes here."""
        n = self.core.git_behind()
        if not n:
            return
        if not self.core.cfg.git_pull_on_start or self.core.git_dirty():
            self.app.call_from_thread(self._offer_pull, n)
            return
        try:
            ok, out = self.core.pull()
        except Exception as ex:  # noqa: BLE001
            ok, out = False, str(ex)
        self.app.call_from_thread(self._pulled_on_start, n, ok, out)

    def _pulled_on_start(self, n: int, ok: bool, out: str):
        if ok:
            self.after_change(keep=self._sel_key())
            self.notify(f"pulled {n} new commit{'s' if n != 1 else ''} from the remote", title="git", timeout=5)
        else:
            self.notify(out, title="git pull", severity="error", timeout=12)

    def _offer_pull(self, n: int):
        name = os.path.basename(self.core.bib.path)
        if self.core.git_dirty():
            self.notify(f"the remote has {n} new commit(s), but {name} has uncommitted changes here: "
                        "/commit, then /pull", title="git", severity="warning", timeout=12)
            return
        self.app.push_screen(
            Choice(f"{name} is {n} commit(s) behind the remote",
                   Text("Changes were pushed from another machine. Pull them before editing,\n"
                        "so you don't work on a stale file.", style=MUTED),
                   [("Pull now", True), ("Not now", False)]),
            lambda ok: ok and self.start_pull())

    def start_pull(self):
        if not self.core.repo:
            self.notify("not in a git repository", severity="warning")
            return
        self.busy_msg = "Pulling…"
        self._pull_worker()

    @work(thread=True, exclusive=True, group="git")
    def _pull_worker(self):
        try:
            ok, out = self.core.pull()
        except Exception as ex:  # noqa: BLE001
            ok, out = False, str(ex)
        self.app.call_from_thread(self._pull_done, ok, out)

    def _pull_done(self, ok: bool, out: str):
        self.busy_msg = ""
        self.after_change(keep=self._sel_key())
        self.notify(out, title="git pull", severity="information" if ok else "error", timeout=6 if ok else 12)

    def request_quit(self):
        """Quit; first /export if the bib file changed (export_on_quit), then offer to commit /
        push uncommitted changes, so the commit includes the fresh export."""
        if self.core.cfg.export_on_quit and not self._quit_exported and self.core.needs_export():
            self._quit_exported = True
            self.busy_msg = "Exporting before quitting…"
            self._quit_export_worker()
            return
        if not self.core.repo or not self.core.git_dirty():
            self.app.exit()
            return
        msg = self.core.commit_message()

        def done(c):
            if c is None:
                return
            if c == "quit":
                self.app.exit()
            else:
                self._run_git(msg, push=(c == "push"), quit_after=True)
        self.app.push_screen(
            Choice(f"Uncommitted changes in {os.path.basename(self.core.bib.path)}", self._git_body(msg),
                   [("Commit and push, then quit", "push"), ("Commit, then quit", "commit"),
                    ("Quit without committing", "quit"), ("Cancel", None)]), done)

    @work(thread=True, exclusive=True, group="export")
    def _quit_export_worker(self):
        try:
            code, out = self.core.export()
        except Exception as ex:  # noqa: BLE001
            code, out = 1, str(ex)
        self.app.call_from_thread(self._quit_export_done, code, out)

    def _quit_export_done(self, code: int, out: str):
        self.busy_msg = ""
        if code == 0:
            self.update_header()
            self.request_quit()
            return
        self.app.push_screen(Choice("Export failed", Text(out[-800:], style=RED),
                                    [("Continue quitting", True), ("Stay", False)]),
                             lambda go: go and self.request_quit())

    def _run_git(self, msg: str, push: bool, quit_after: bool):
        self.busy_msg = "Committing and pushing…" if push else "Committing…"
        self._git_worker(msg, push, quit_after)

    @work(thread=True, exclusive=True, group="git")
    def _git_worker(self, msg: str, push: bool, quit_after: bool):
        try:
            ok, out = self.core.commit(msg, push=push)
        except Exception as ex:  # noqa: BLE001
            ok, out = False, str(ex)
        self.app.call_from_thread(self._git_done, ok, out, quit_after)

    def _git_done(self, ok: bool, out: str, quit_after: bool):
        self.busy_msg = ""
        self.update_header()
        if ok:
            if quit_after:
                self.app.exit(message=out)
                return
            self.notify(out, title="git", timeout=5)
            return
        if quit_after:
            self.app.push_screen(Choice("Git problem", Text(out, style=RED),
                                        [("Quit anyway", True), ("Stay", False)]),
                                 lambda q: q and self.app.exit(message=out))
        else:
            self.notify(out, title="git", severity="error", timeout=12)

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
        from . import cites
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
        """Refresh after a change: select `keep` if given, otherwise stay where we are (if the
        selected row went away, e.g. a linked document in /check identify, the next one is selected)."""
        self._cand_cache.clear()
        self._file_cand_cache.clear()
        self._dup_cache.clear()
        for k in [k for k in self.marked if k not in self.core.bib.by_key]:
            del self.marked[k]
        self.update_header()
        if keep is None:
            self.refresh_list(stay=True)
        else:
            self.refresh_list(keep=keep)

    # link a document to an entry ------------------------------------------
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
                                    open_external(self.core.cfg.viewer, it[0].path)), done)

    # groups --------------------------------------------------------------------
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

    # download a PDF for an entry ---------------------------------------------
    def action_download(self):
        """^d: download the PDF of the selected entry (same as /download), or of all marked ones."""
        if self._use_marks():
            self.download_marked()
            return
        if self.effective_mode == "library" and isinstance(self.selected(), Entry):
            self.download_entry()

    def download_entry(self, e: Entry | None = None):
        """Publisher via DOI first; if that fails (or there is no DOI), offer the arXiv version or
        the browser (then the PDF is picked up from the downloads folder)."""
        e = e or self._sel_entry()
        if e is None:
            return
        if self.core.status.get(e.key) == "ok" and e.key not in self._replacing:
            cur = os.path.relpath(self.core.entry_path(e), self.core.cfg.root)

            def again(ok):
                if ok:
                    self._replacing.add(e.key)
                    self.download_entry(e)
            self.app.push_screen(Choice(f"{e.key} already has a PDF", Text(cur, style=MUTED),
                                        [("Download again (the current PDF goes to the trash once the new one "
                                          "is there)", True), ("Cancel", False)]), again)
            return
        if self.core.entry_doi(e):
            self._run_download(e.key, "doi")
        else:
            self._download_options(e.key, "the entry has no DOI")

    def _run_download(self, key: str, source: str):
        self.busy_msg = (f"Downloading the PDF of {key} via its DOI…" if source == "doi"
                         else f"Downloading the arXiv version of {key}…")
        self._download_worker(key, source)

    @staticmethod
    def _find_arxiv(e: Entry) -> str:
        """The arXiv id of an entry without one, by searching arXiv for the same paper."""
        from .lookup import same_paper, _sig_words, query
        from .sources import Hit as _Hit
        me = _Hit("bib", e.key, e.title, e.authors, e.year)
        au = latex.strip_accents(e.last_names[0]).split()[-1] if e.last_names else ""
        for h in arxiv.search(query(au, _sig_words(e.title, 6), "arxiv"))[0]:
            if same_paper(h, me):
                return h.arxiv
        return ""

    @work(thread=True, exclusive=True, group="download")
    def _download_worker(self, key: str, source: str):
        try:
            rel, url = self.core.download_pdf(key, source, self._find_arxiv, replace=key in self._replacing)
            err = None
        except Exception as ex:  # noqa: BLE001
            rel, url, err = "", "", friendly_error(ex)
        self.app.call_from_thread(self._download_done, key, rel, url, err, source)

    def _download_done(self, key: str, rel: str, url: str, err: str | None, source: str = "doi"):
        self.busy_msg = ""
        if not err:
            self._replacing.discard(key)
            how = "arXiv version" if "arxiv.org" in url else "publisher"
            self.notify(f"{key} → {rel}\n({how}: {url[:80]})", title="downloaded", timeout=6)
            self.after_change(keep=key)
            return
        self._download_options(key, err, arxiv_tried=(source == "arxiv"))

    def _browser_url(self, e: Entry) -> tuple[str, str]:
        doi = self.core.entry_doi(e)
        if doi:
            return f"https://doi.org/{doi}", "the article page"
        if e.get("url"):
            return e.get("url"), "the entry's URL"
        from urllib.parse import quote_plus
        return "https://scholar.google.com/scholar?q=" + quote_plus(f"{e.title} {' '.join(e.last_names[:2])}"), \
            "a Google Scholar search"

    def _download_options(self, key: str, err: str, arxiv_tried: bool = False):
        e = self.core.bib.by_key.get(key)
        if e is None:
            return
        url, what = self._browser_url(e)
        body = Text()
        body.append("Tried: " + err.replace("; ", "\n       ") + "\n\n", style=MUTED)
        body.append("Publishers that need JavaScript or a login (Springer, Elsevier, Wiley, …) block automatic\n"
                    "downloads. In the browser you can download it yourself; bibrb then picks the PDF up from\n"
                    f"{self.core.cfg.downloads_dir} and moves it into the library.", style=MUTED)
        choices = []
        if not arxiv_tried:
            choices.append((f"Download the arXiv version (arXiv:{e.arxiv_id})" if e.arxiv_id
                            else "Look for an arXiv version and download it", "arxiv"))
        choices.append((f"Open {what} in the browser and pick up the downloaded PDF", "browser"))
        choices.append(("Cancel", None))

        def done(c):
            if c == "arxiv":
                self._run_download(key, "arxiv")
            elif c == "browser":
                self.start_download_watch(key, url)
            else:
                self._replacing.discard(key)              # cancelled: the old PDF stays
        self.app.push_screen(Choice(f"Could not download {key}", body, choices,
                                    default=0 if not arxiv_tried else len(choices) - 1), done)

    # wait for a PDF downloaded in the browser ---------------------------------
    WATCH_LIMIT = 15 * 60

    def start_download_watch(self, key: str, url: str):
        self.stop_download_watch()
        now = time.time()
        self._watch = {"key": key, "since": now - 2, "started": now, "ignore": set(), "sizes": {}}
        open_external(self.core.cfg.viewer, url)
        self.busy_msg = (f"Waiting for the PDF of {key} in {self.core.cfg.downloads_dir}: "
                         "download it in the browser")
        self._watch_timer = self.set_interval(1.0, self._poll_downloads)

    def stop_download_watch(self):
        t = getattr(self, "_watch_timer", None)
        if t is not None:
            t.stop()
        self._watch_timer = None
        if getattr(self, "_watch", None) is not None:
            self._replacing.discard(self._watch["key"])      # nothing picked up: the old PDF stays
            self._watch = None
            if self.busy_msg.startswith("Waiting for the PDF"):
                self.busy_msg = ""

    def _poll_downloads(self):
        w = getattr(self, "_watch", None)
        if not w:
            return
        if time.time() - w["started"] > self.WATCH_LIMIT:
            self.stop_download_watch()
            self.notify("stopped waiting for a download (15 min)", timeout=5)
            return
        ready = []
        for path, mtime, size in self.core.recent_downloads(w["since"]):
            if path in w["ignore"]:
                continue
            if w["sizes"].get(path) == size:          # unchanged since the last look: download finished
                ready.append((path, mtime, size))
            w["sizes"][path] = size
        if not ready:
            return
        t = self._watch_timer
        if t is not None:
            t.pause()
        self._title_check_worker(w["key"], ready)

    @work(thread=True, group="first-page")
    def _title_check_worker(self, key: str, ready):
        score = self.core.title_on_first_page(key, ready[0][0])
        self.app.call_from_thread(self._suggest_download, key, ready, score)

    def _suggest_download(self, key: str, ready, score: int | None = None):
        e = self.core.bib.by_key.get(key)
        if e is None:
            self.stop_download_watch()
            return
        dest = os.path.relpath(self.core.canonical_path(e, ".pdf"), self.core.cfg.root)
        path, mtime, size = ready[0]
        body = Text()
        body.append(os.path.basename(path), style="bold")
        body.append(f"\n{size / 1e6:.1f} MB · {time.strftime('%H:%M:%S', time.localtime(mtime))}\n", style=MUTED)
        if score is None:
            body.append("could not read the first page to compare the title\n", style=YELLOW)
        elif score >= 85:
            body.append(f"✓ the first page contains the title of {key}\n", style=GREEN)
        else:
            body.append(f"? the first page does not seem to contain the title of {key} ({score}%)\n", style=YELLOW)
        body.append(f"\n→ {dest}", style=CORAL)
        choices = [(f"Move {_ellip(os.path.basename(path), 50)} into the library and link it", ("take", path))]
        for p, _, _ in ready[1:4]:
            choices.append((f"Use {_ellip(os.path.basename(p), 50)} instead", ("take", p)))
        choices += [("Not this file: keep waiting", ("ignore", path)), ("Stop waiting", None)]

        def done(c):
            w = getattr(self, "_watch", None)
            if c is None:
                self.stop_download_watch()
                return
            what, p = c
            if what == "ignore":
                if w is not None:
                    w["ignore"].add(p)
                    if self._watch_timer is not None:
                        self._watch_timer.resume()
                return
            replace = key in self._replacing
            self.stop_download_watch()
            try:
                rel = self.core.take_download(key, p, replace=replace)
            except Exception as ex:  # noqa: BLE001
                self.notify(str(ex), title="could not use the file", severity="error", timeout=8)
                return
            self._replacing.discard(key)
            self.notify(f"{key} → {rel}", title="downloaded via the browser", timeout=6)
            self.after_change(keep=key)
        self.app.push_screen(Choice(f"New PDF in {self.core.cfg.downloads_dir}", body, choices), done)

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

    # published versions of preprints ------------------------------------------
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

    # edit in $EDITOR -----------------------------------------------------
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

    # online search ---------------------------------------------------------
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

    # add an online hit -----------------------------------------------------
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

    # review lists: ^s and /all ---------------------------------------
    def action_skip(self):
        x = self.selected()
        m = self._mode_for(x)
        if m is not None and m.skip(x):
            return

    def accept_all(self, arg: str):
        (self.modes.get(self.mode) or Mode(self)).accept_all(arg)

    # export ----------------------------------------------------------------
    def export(self):
        c = self.core.cfg
        self.busy_msg = f"Exporting to {c.export_file}…" + (f" then {c.export_run}" if c.export_run else "")
        self._export_worker()

    @work(thread=True, exclusive=True, group="export")
    def _export_worker(self):
        try:
            code, out = self.core.export()
        except Exception as ex:  # noqa: BLE001
            code, out = -1, str(ex)
        self.app.call_from_thread(self._export_done, code, out)

    def _export_done(self, code, out):
        self.busy_msg = ""
        if code == 0:
            self.notify(out[-500:] or "all.bib written", title="export ok", timeout=4)
        else:
            self.notify(out[-800:] or f"exit code {code}", title="export failed", severity="error", timeout=12)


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
