"""bibrb — a snappy terminal UI for a BibTeX library of papers and books."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass

from rich.console import Group
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.theme import Theme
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
from .lookup import RateLimit
from .lookup import Finder, Proposal
from . import filters as flt
from .pdfs import DocFile
from .sources import Hit, friendly_error
from .sources import arxiv
from .widgets import VList

CORAL = "#D97757"
MUTED = "#8a8a8a"
GREEN = "#7FB685"
RED = "#E06C75"
YELLOW = "#E5C07B"
BLUE = "#7AA2F7"
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

THEME = Theme(
    name="bibrb", primary=CORAL, secondary=BLUE, accent=CORAL, foreground="#E4E4E4",
    background="#151515", surface="#1d1d1d", panel="#2a2a2a", success=GREEN,
    warning=YELLOW, error=RED, dark=True,
)


@dataclass
class Command:
    name: str
    args: str
    help: str
    alias: tuple[str, ...] = ()


COMMANDS = [
    Command("filter", "[au: y: j: g:]", "filter by author, year, journal, group (tab completes; empty clears)", ("f",)),
    Command("groups", "", "add / remove groups of the selected entry                ^g", ("group",)),
    Command("sort", "[author|year]", "sort by last name then year, or year then last name"),
    Command("arxiv", "[query]", "search arXiv (empty: use selected entry / file)", ("a",)),
    Command("mr", "[query]", "search MathSciNet (au: ti: y:, or MR number)", ("mathscinet", "m")),
    Command("uniformize", "[all]", "unify spellings of journal names (recommends ISO 4)", ("journals",)),
    Command("as", "<journal>", "uniformize: use this name for the selected journal"),
    Command("files", "", "documents not linked to any entry"),
    Command("find", "[words]", "unlinked documents: ⏎ finds BibTeX online; with words (papers, books, inbox) all"),
    Command("match", "", "suggest entry ↔ file links for unlinked PDFs"),
    Command("library", "", "back to the library", ("lib", "l")),
    Command("nopdf", "", "library: entries without a file  (same as typing -pdf)"),
    Command("broken", "", "library: entries whose file is missing  (!pdf)"),
    Command("link", "", "link a document to the selected entry          ^l"),
    Command("open", "", "open the selected document                     ^o"),
    Command("edit", "", "edit the selected entry in $EDITOR             ^e"),
    Command("copy", "", "copy the citation key                          ^y"),
    Command("download", "", "download the PDF of the selected entry (DOI, else arXiv)         ^d"),
    Command("published", "[words]", "find published versions (MathSciNet) of arXiv preprints and replace them"),
    Command("versions", "[words]", "check linked arXiv PDFs for newer arXiv versions and replace them"),
    Command("eprints", "[words]", "find missing arXiv ids (eprint) for entries: MathSciNet, then arXiv"),
    Command("unlink", "", "remove the file field of the selected entry"),
    Command("duplicates", "", "find duplicate entries and merge them", ("dups",)),
    Command("acceptall", "[score]", "accept all suggestions of the current review list (asks first)"),
    Command("export", "", "write all.bib for LaTeX (export_file) and the iPad index (index_file)"),
    Command("reload", "", "re-read papers.bib and rescan document folders  ^r"),
    Command("help", "", "keys and commands", ("?",)),
    Command("commit", "[message]", "git: commit papers.bib (and push)"),
    Command("pull", "", "git: get changes pushed from other machines"),
    Command("quit", "", "exit (offers to commit and push first)", ("q", "exit")),
]
CMD_BY_NAME = {n: c for c in COMMANDS for n in (c.name, *c.alias)}


@dataclass
class Completion:
    label: str
    insert: str | None   # full new prompt text, None = not insertable (just a hint)
    detail: str = ""

MODE_LABEL = {
    "library": "",
    "arxiv": "arXiv",
    "mr": "MathSciNet",
    "files": "files",
    "match": "match",
    "journals": "journals",
    "find": "find",
    "dups": "duplicates",
    "eprints": "arXiv ids",
    "versions": "versions",
    "publish": "published",
    "cmd": "",
}
PLACEHOLDER = {
    "library": "Search papers.bib  ·  / for commands",
    "arxiv": "Search arXiv — words, au:name, ti:word, cat:math.PR, or an arXiv id",
    "mr": "Search MathSciNet — au:name ti:words y:2020, or an MR number",
    "files": "Filter unlinked documents",
    "match": "Filter suggestions",
    "journals": "Filter journals",
    "find": "Filter documents",
    "dups": "Filter duplicates",
    "eprints": "Filter entries",
    "versions": "Filter entries",
    "publish": "Filter entries",
}


def _ellip(s: str, n: int) -> str:
    return s if len(s) <= n else s[: max(0, n - 1)] + "…"


_HEAD_RE = re.compile(r"^(\s*@\s*)(\w+)(\s*[{(]\s*)([^,\s]*)(.*)$")
_FIELD_RE = re.compile(r"^(\s*)([\w\-:.+/]+)(\s*=\s*)(.*)$")


def bib_highlight(raw: str) -> Text:
    out = Text()
    for i, line in enumerate(raw.rstrip().split("\n")):
        if i:
            out.append("\n")
        m = _HEAD_RE.match(line) if i == 0 else None
        if m:
            out.append(m.group(1) + m.group(2), style=MUTED)
            out.append(m.group(3), style=MUTED)
            out.append(m.group(4), style=f"bold {CORAL}")
            out.append(m.group(5), style=MUTED)
            continue
        m = _FIELD_RE.match(line)
        if m:
            out.append(m.group(1))
            out.append(m.group(2), style=BLUE)
            out.append(m.group(3), style=MUTED)
            out.append(m.group(4), style="#c8b48a")
        else:
            out.append(line, style="#c8b48a" if line.strip() not in ("}", ")") else MUTED)
    return out


def open_external(viewer: str, target: str):
    # stdin must not be the terminal: a browser / viewer reading or reconfiguring it would steal
    # (or garble) the keystrokes of the TUI
    subprocess.Popen(shlex.split(viewer) + [target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


# ═════════════════════════════════════════════════════════════════ modals
class Choice(ModalScreen):
    """Claude-Code style prompt: a body and a numbered list of choices."""

    BINDINGS = [Binding("escape", "dismiss(None)", "cancel"),
                Binding("up", "move(-1)", show=False), Binding("down", "move(1)", show=False),
                Binding("enter", "pick", show=False)]

    def __init__(self, title: str, body, choices: list[tuple[str, object]], default: int = 0):
        super().__init__()
        self.title_ = title
        self.body = body
        self.choices = choices
        self.default = default

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Static(Text(self.title_, style=f"bold {CORAL}"), id="dlg-title")
            with VerticalScroll(id="dlg-body"):
                yield Static(self.body)
            yield VList(self._render_choice, id="dlg-choices", cursor_style="")
            yield Static(Text("⏎ select · 1-9 choose · esc cancel", style=MUTED), id="dlg-hint")

    def on_mount(self):
        vl = self.query_one(VList)
        vl.styles.height = len(self.choices)
        vl.set_items(list(range(len(self.choices))), self.default)

    def _render_choice(self, i: int, width: int) -> Text:
        sel = self.is_mounted and self.query_one(VList).cursor == i
        label = self.choices[i][0]
        if sel:
            return Text.assemble(("❯ ", f"bold {CORAL}"), (f"{i + 1}. {label}", f"bold {CORAL}"))
        return Text(f"  {i + 1}. {label}")

    def action_move(self, d: int):
        vl = self.query_one(VList)
        vl.cursor = ((vl.cursor or 0) + d) % len(self.choices)

    def action_pick(self):
        self.dismiss(self.choices[self.query_one(VList).cursor or 0][1])

    def on_key(self, event):
        if event.character and event.character.isdigit():
            i = int(event.character) - 1
            if 0 <= i < len(self.choices):
                event.stop()
                self.dismiss(self.choices[i][1])

    @on(VList.Selected)
    def _clicked(self, ev: VList.Selected):
        self.dismiss(self.choices[ev.item][1])


class Picker(ModalScreen):
    """Filterable list (used to choose a file for an entry or an entry for a file)."""

    BINDINGS = [Binding("escape", "dismiss(None)", show=False),
                Binding("up", "move(-1)", show=False, priority=True),
                Binding("down", "move(1)", show=False, priority=True),
                Binding("pageup", "move(-10)", show=False, priority=True),
                Binding("pagedown", "move(10)", show=False, priority=True),
                Binding("ctrl+o", "open", show=False, priority=True)]

    def __init__(self, title: str, subtitle, initial, filter_fn, render_fn, open_fn=None):
        super().__init__()
        self.title_, self.subtitle = title, subtitle
        self.initial, self.filter_fn, self.render_fn, self.open_fn = initial, filter_fn, render_fn, open_fn
        self.items: list = []

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog", classes="wide"):
            yield Static(Text(self.title_, style=f"bold {CORAL}"), id="dlg-title")
            yield Static(self.subtitle, id="dlg-sub")
            with Horizontal(id="pick-prompt"):
                yield Static("›", id="pick-caret")
                yield Input(placeholder="type to search all", id="pick-input")
            yield VList(self.render_fn, id="pick-list", cursor_style="on #333333",
                        empty="nothing found")
            yield Static(Text("⏎ choose · ^o open · esc cancel", style=MUTED), id="dlg-hint")

    def on_mount(self):
        self.show(self.initial)
        self.query_one(Input).focus()

    def show(self, items):
        self.items = list(items)
        self.query_one(VList).set_items(self.items)

    @on(Input.Changed)
    def _changed(self, ev: Input.Changed):
        q = ev.value.strip()
        self.show(self.filter_fn(q) if q else self.initial)

    @on(Input.Submitted)
    def _submit(self, ev):
        x = self.query_one(VList).selected
        if x is not None:
            self.dismiss(x)

    @on(VList.Selected)
    def _clicked(self, ev: VList.Selected):
        self.dismiss(ev.item)

    def action_move(self, d: int):
        self.query_one(VList).move(d)

    def action_open(self):
        x = self.query_one(VList).selected
        if self.open_fn and x is not None:
            self.open_fn(x)


class Help(ModalScreen):
    BINDINGS = [Binding("escape,q,enter,question_mark", "dismiss(None)", show=False)]

    def compose(self) -> ComposeResult:
        t = Text()
        t.append("Keys\n", style=f"bold {CORAL}")
        for k, d in [("type", "search / filter (accent-insensitive; all words must match)"),
                     ("↑ ↓ PgUp PgDn", "move selection"),
                     ("⏎", "library: open PDF (or link one) · arXiv/MR: search, then add · files: link to entry · match: accept"),
                     ("^o", "open document (or the abstract page for online hits)"),
                     ("^l", "link a document to the selected entry"),
                     ("^e", "edit entry in $EDITOR"),
                     ("^y", "copy citation key"),
                     ("^p", "arXiv preprint: look for the published version (MathSciNet)"),
                     ("^d", "download the PDF of the selected entry (DOI, else arXiv)"),
                     ("^g", "add / remove groups of the selected entry"),
                     ("del", "delete the selected entry (asks; the PDF can go to the trash)"),
                     ("^s", "match: skip suggestion"),
                     ("^r", "reload papers.bib and rescan folders"),
                     ("tab", "complete /command"),
                     ("esc", "clear prompt · back to library"),
                     ("^c", "clear prompt · quit")]:
            t.append(f"  {k:<15}", style="bold")
            t.append(d + "\n")
        t.append("\nFilters\n", style=f"bold {CORAL}")
        t.append("  +pdf  has a file    -pdf  no file    !pdf  file missing on disk\n")
        t.append("  /filter au:Bauerschmidt au:Bodineau y:2020-2024 j:Comm. Math. Phys. g:RG\n")
        t.append("      authors must all match · y:2020, 2020-, -1990 · several j: are OR-ed · tab completes\n",
                 style=MUTED)
        t.append("  /sort author | author desc | year | year desc | default\n")
        t.append("\nCommands\n", style=f"bold {CORAL}")
        for c in COMMANDS:
            t.append(f"  /{c.name:<9}", style="bold")
            t.append(f"{c.args:<8}", style=MUTED)
            t.append(c.help + "\n")
        with Vertical(id="dialog", classes="wide"):
            with VerticalScroll(id="dlg-body"):
                yield Static(t)
            yield Static(Text("esc close", style=MUTED), id="dlg-hint")


# ═════════════════════════════════════════════════════════════════ main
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
    ]

    def __init__(self, core: Core):
        super().__init__()
        self.core = core
        self.mode = "library"
        self.items: list = []
        self.total = 0
        self.hits: dict[str, list[Hit]] = {"arxiv": [], "mr": []}
        self.last_query: dict[str, str] = {"arxiv": "", "mr": ""}
        self.saved_input: dict[str, str] = {}
        self.pending_file: DocFile | None = None
        self.match_pairs: list[tuple[Entry, DocFile, float]] = []
        self.busy_msg = ""
        self._spin = 0
        self._last_ctrl_c = 0.0
        self._cand_cache: dict[str, list] = {}
        self._preview_timer = None
        self._dup_cache: dict = {}
        self.filter = flt.Filter()
        self.sort: tuple[str, bool] | None = None
        self.journal_groups: list[JGroup] = []
        self._anchor = None   # last selected entry / file / group (survives typing a /command)
        self.proposals: list[Proposal] = []
        self.dup_groups: list[DupGroup] = []
        self.eprint_props: list[ep.EprintProposal] = []
        self.version_checks: list[vers.VersionCheck] = []
        self.publish_props: list[pub.PublishProposal] = []
        self._quit_exported = False
        self._replacing: set[str] = set()     # entries whose current PDF is replaced by the download
        self._from_find = False               # an /mr or /arxiv search started from a /find row
        self._finder: Finder | None = None
        self._cancel = {job: threading.Event() for job in ("find", "publish", "eprints")}
        self._find_current: Proposal | None = None

    # ---------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        yield Static(id="header")
        with Horizontal(id="main"):
            yield VList(self.render_item, id="results", empty="no matches")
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
        self.update_header()
        self.set_mode("library")
        if self.core.repo:
            self._remote_check_worker()
        if self.core.bib.errors:
            self.notify(f"{len(self.core.bib.errors)} entries could not be parsed: {self.core.bib.errors[0]}",
                        severity="warning", timeout=10)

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
        h = {
            "library": "⏎ open pdf · ^l link · ^d download · ^g groups · ^e edit · ^y key · ^p published? · del delete · ? help",
            "arxiv": "⏎ search · ⏎ again to add selected · ^o abstract · esc back",
            "mr": "⏎ search · ⏎ again to add selected · ^o MathSciNet page · esc back",
            "files": "⏎ link to entry · ^o open · /arxiv /mr find online for this file · esc back",
            "match": "⏎ accept link · ^s skip · ^o open file · /acceptall 95 · esc back",
            "journals": "⏎ choose name · /as <name> custom · ^s skip · /uniformize all · esc back",
            "publish": "⏎ replace by published version · ^s skip · ^o MathSciNet page · /acceptall replace all ✓ · esc stop/back",
            "versions": "⏎ download newer version and replace · ^o open arXiv page · ^s skip · /acceptall update all · esc back",
            "eprints": "⏎ add arXiv id · ^s skip · ^o open arXiv page · /acceptall add all found · esc stop/back",
            "dups": "⏎ choose which to keep · ^s not duplicates · /acceptall merge ■ groups · esc back",
            "find": "⏎ add / link (no match: search MathSciNet / arXiv) · ^s skip · ^o open file · /acceptall 95 · esc stop/back",
            "cmd": "⏎ run · tab complete · esc cancel",
        }[self.effective_mode]
        if self.effective_mode == "cmd" and isinstance(self.selected(), Completion):
            h = "tab complete · ⏎ apply · ↑↓ choose · esc cancel"
        if self.mode in ("arxiv", "mr") and self.pending_file:
            h = f"adding for file: {self.pending_file.name} · " + h
        self.query_one("#hint-left", Static).update(Text(h, style=MUTED))
        if self.effective_mode in ("arxiv", "mr", "cmd"):
            right = f"{len(self.items)}"
        else:
            right = f"{min(len(self.items), self.total)} / {self.total}" if self.total > len(self.items) else f"{self.total}"
        self.query_one("#hint-right", Static).update(Text(right, style=MUTED))

    def _tick(self):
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

    def set_mode(self, mode: str, text: str | None = None):
        if self.mode in ("library", "files", "match") and not self.input.value.startswith("/"):
            self.saved_input[self.mode] = self.input.value
        if mode not in ("arxiv", "mr"):
            self.pending_file = None
        self.mode = mode
        chip = self.query_one("#chip", Static)
        label = MODE_LABEL[mode]
        chip.update(Text(f" {label} ", style=f"bold #151515 on {CORAL}") if label else "")
        chip.display = bool(label)
        self.input.placeholder = PLACEHOLDER[mode]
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
                CMD_BY_NAME["filter"], CMD_BY_NAME["sort"]):
            items = self.completions(q)
            self.items, self.total = items, len(items)
        elif mode == "cmd":
            name = q[1:].split(" ")[0].lower()
            items = [c for c in COMMANDS if c.name.startswith(name) or any(a.startswith(name) for a in c.alias)]
            if name in CMD_BY_NAME and CMD_BY_NAME[name] in items:
                items.remove(CMD_BY_NAME[name])
                items.insert(0, CMD_BY_NAME[name])
            self.items, self.total = items, len(items)
        elif mode == "library":
            self.items, self.total = self.core.search(q, limit=1_000_000, flt=self.filter, sort=self.sort)
        elif mode in ("arxiv", "mr"):
            self.items = self.hits[mode]
            self.total = len(self.items)
        elif mode == "files":
            files = self.core.unlinked_files()
            files.sort(key=lambda d: (d.folder != "", d.rel.lower()))
            terms = latex.normalize(q).split()
            self.items = [d for d in files if all(t in latex.normalize(d.rel) for t in terms)]
            self.total = len(self.items)
        elif mode == "publish":
            terms = latex.normalize(q).split()
            by = self.core.bib.by_key
            order = {"found": 0, "exists": 1, "pending": 2, "error": 3, "none": 4}
            self.items = sorted((p for p in self.publish_props if p.key in by and all(
                t in latex.normalize(p.key + " " + by[p.key].title) for t in terms)),
                key=lambda p: (order[p.status], not p.certain))
            self.total = len(self.items)
        elif mode == "versions":
            terms = latex.normalize(q).split()
            by = self.core.bib.by_key
            order = {"newer": 0, "pending": 1, "error": 2, "current": 3}
            self.items = sorted((c for c in self.version_checks if c.key in by and all(
                t in latex.normalize(c.key + " " + by[c.key].title) for t in terms)),
                key=lambda c: order[c.status])
            self.total = len(self.items)
        elif mode == "eprints":
            terms = latex.normalize(q).split()
            by = self.core.bib.by_key
            order = {"found": 0, "pending": 1, "error": 2, "none": 3}
            self.items = sorted((p for p in self.eprint_props if p.key in by and all(
                t in latex.normalize(p.key + " " + by[p.key].title + " " + p.arxiv) for t in terms)),
                key=lambda p: order[p.status])
            self.total = len(self.items)
        elif mode == "dups":
            terms = latex.normalize(q).split()
            by = self.core.bib.by_key
            self.items = [g for g in self.dup_groups if all(k in by for k in g.keys) and all(
                t in latex.normalize(" ".join(g.keys) + " " + by[g.keys[0]].title) for t in terms)]
            self.total = len(self.items)
        elif mode == "find":
            terms = latex.normalize(q).split()
            self.items = [p for p in self.proposals
                          if all(t in latex.normalize(p.file.rel + " " + (p.hit.title if p.hit else "")) for t in terms)]
            self.total = len(self.items)
        elif mode == "journals":
            terms = latex.normalize(q).split()
            self.items = [g for g in self.journal_groups
                          if all(t in latex.normalize(" ".join(g.variants) + " " + g.target) for t in terms)]
            self.total = len(self.items)
        elif mode == "match":
            terms = latex.normalize(q).split()
            self.items = [p for p in self.match_pairs if p[0].key in self.core.bib.by_key
                          and all(t in (p[0].haystack + " " + latex.normalize(p[1].rel)) for t in terms)]
            self.total = len(self.items)
        idx = 0
        if keep is not None:
            for i, x in enumerate(self.items):
                if x is keep or (isinstance(x, Entry) and (
                        (isinstance(keep, str) and x.key == keep) or (isinstance(keep, Entry) and x.key == keep.key))):
                    idx = i
                    break
        self.results.set_empty("⏎ to search" if mode in ("arxiv", "mr") else
                               ("working…" if mode == "match" and self.busy_msg else "no matches"))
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

    def render_item(self, x, width: int) -> Text:
        t = Text(no_wrap=True, overflow="ellipsis")
        if isinstance(x, Completion):
            t.append(f"{x.label}", style=f"bold {CORAL}" if x.insert is not None else MUTED)
            if x.detail:
                t.append(f"  {x.detail}", style=MUTED)
        elif isinstance(x, Command):
            t.append(f"/{x.name:<10}", style=f"bold {CORAL}")
            t.append(f"{x.args:<14}", style=MUTED)
            t.append(x.help, style=MUTED)
        elif isinstance(x, Entry):
            st = self.core.status.get(x.key)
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
        elif isinstance(x, DocFile):
            t.append("⇣ " if x.folder == "" else "  ", style=YELLOW)
            t.append(x.rel, style="" if x.folder else YELLOW)
        elif isinstance(x, pub.PublishProposal):
            e = self.core.bib.by_key.get(x.key)
            icon, style = {"pending": ("·", MUTED), "found": ("+", GREEN), "exists": ("⇢", BLUE),
                           "none": ("–", MUTED), "error": ("!", RED)}[x.status]
            t.append(f"{icon} ", style=style)
            t.append(f"{_ellip(x.key, 16):<16} ", style=CORAL if x.hit else MUTED)
            if x.hit:
                t.append(f"→ {x.hit.key:<11} ", style=f"bold {GREEN if x.certain else YELLOW}")
                t.append(f"{'✓ arXiv id' if x.certain else '≈ title':<11}", style=GREEN if x.certain else YELLOW)
                t.append(f"{x.hit.venue}  ", style=MUTED)
            else:
                t.append(" " * 26)
            t.append(e.title if e else "", style="" if x.hit else MUTED)
        elif isinstance(x, vers.VersionCheck):
            e = self.core.bib.by_key.get(x.key)
            icon, style = {"pending": ("·", MUTED), "newer": ("↑", GREEN), "current": ("✓", MUTED),
                           "error": ("!", RED)}[x.status]
            t.append(f"{icon} ", style=style)
            t.append(f"{_ellip(x.key, 16):<16} ", style=CORAL if x.status == "newer" else MUTED)
            t.append(f"{x.arxiv:<16} ", style=MUTED)
            t.append(f"{x.label:<10} ", style=f"bold {GREEN}" if x.status == "newer" else MUTED)
            t.append(e.title if e else "", style="" if x.status == "newer" else MUTED)
        elif isinstance(x, ep.EprintProposal):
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
        elif isinstance(x, DupGroup):
            by = self.core.bib.by_key
            t.append("■ " if x.strong else "□ ", style=CORAL if x.strong else MUTED)
            t.append(f"{len(x.keys)}× ", style=YELLOW)
            for i, k in enumerate(x.keys):
                t.append(("" if i == 0 else " · ") + k, style=f"bold {GREEN}" if k == x.keep else MUTED)
            t.append(f"  {by[x.keys[0]].title}", style="")
        elif isinstance(x, Proposal):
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
        elif isinstance(x, JGroup):
            t.append(f"{x.n_change:4} ", style=YELLOW)
            t.append(x.target, style=f"bold {CORAL}")
            t.append("  ←  ", style=MUTED)
            t.append(" · ".join(v for v, _ in x.variants.most_common() if v != x.target), style=MUTED)
        elif isinstance(x, tuple):
            e, d, s = x
            t.append(f"{s:3.0f} ", style=GREEN if s >= 95 else (YELLOW if s >= 85 else MUTED))
            left = f"{latex.short_authors(e.last_names, 2)} {e.year} {e.title}"
            half = max(20, (width - 8) // 2)
            t.append(f"{_ellip(left, half):<{half}}")
            t.append(" ⟷ ", style=CORAL)
            t.append(d.name, style=MUTED)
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
        if isinstance(x, Command):
            body.update(Text.assemble((f"/{x.name} {x.args}\n\n", f"bold {CORAL}"), x.help))
        elif isinstance(x, Entry):
            body.update(self.preview_entry(x))
        elif isinstance(x, Hit):
            body.update(self.preview_hit(x))
        elif isinstance(x, DocFile):
            body.update(self.preview_file(x))
        elif isinstance(x, JGroup):
            body.update(self.preview_group(x))
        elif isinstance(x, Proposal):
            body.update(self.preview_proposal(x))
        elif isinstance(x, DupGroup):
            body.update(self.preview_dups(x))
        elif isinstance(x, pub.PublishProposal):
            e = self.core.bib.by_key.get(x.key)
            if x.hit:
                t = Text()
                t.append(f"{x.key} → {x.hit.key}", style=f"bold {CORAL}")
                t.append(f"   ({'MathSciNet links it to arXiv:' + e.arxiv_id if x.certain else 'same title and author'})\n",
                         style=GREEN if x.certain else YELLOW)
                if x.status == "exists":
                    t.append(f"{x.hit.key} is already in the library: ⏎ merges the preprint into it\n", style=BLUE)
                else:
                    t.append("⏎ replaces the preprint (keeps file, groups and the arXiv id as eprint)\n", style=MUTED)
                body.update(Group(t, self.preview_hit(x.hit)))
            else:
                t = Text({"pending": "looking…", "none": x.note, "error": "lookup failed: " + x.note}[x.status]
                         + "\n\n", style=MUTED)
                body.update(Group(t, self.preview_entry(e)) if e else t)
        elif isinstance(x, vers.VersionCheck):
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
            body.update(Group(t, Text(""), self.preview_entry(e)) if e else t)
        elif isinstance(x, ep.EprintProposal):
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
            body.update(Group(t, self.preview_entry(e)) if e else t)
        elif isinstance(x, tuple):
            e, d, s = x
            body.update(Group(Text.assemble(("Suggested link  ", f"bold {CORAL}"), (f"{s:.0f}%\n", MUTED)),
                              Text.assemble(("file  ", MUTED), (d.rel + "\n", YELLOW)),
                              self.preview_entry(e)))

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
            t.append("\n⏎ choose name · /as <name> custom · ^s skip · /uniformize all\n", style=MUTED)
        t.append("Spelled-out names that get replaced are kept in fjournal.", style=MUTED)
        return t

    def preview_dups(self, g: DupGroup):
        by = self.core.bib.by_key
        head = Text()
        head.append(("same identifier: " if g.strong else "similar title: ") + ", ".join(g.reasons) + "\n",
                    style=CORAL if g.strong else YELLOW)
        head.append("✓ = recommended to keep (published > has file > more fields)\n", style=MUTED)
        parts = [head]
        for k in sorted(g.keys, key=lambda k: k != g.keep):
            e = by[k]
            t = Text("\n")
            t.append("✓ " if k == g.keep else "  ", style=GREEN)
            t.append(k, style=f"bold {GREEN if k == g.keep else CORAL}")
            t.append(f"  @{e.type}  {e.venue} {e.year}\n", style=MUTED)
            st = self.core.status[k]
            t.append({"ok": "  ● ", "missing": "  ✗ ", "none": "  ○ no file"}[st],
                     style={"ok": GREEN, "missing": RED, "none": MUTED}[st])
            if e.files:
                t.append(", ".join(e.files))
            t.append("\n")
            parts += [t, self._bib_syntax(e.raw)]
        return Group(*parts)

    def preview_proposal(self, p: Proposal):
        t = Text()
        t.append(p.file.name + "\n", style="bold")
        t.append(p.file.rel + "\n", style=MUTED)
        if p.file.folder == "":
            t.append("in library root: will be moved to papers/ when linked\n", style=YELLOW)
        msg = {"pending": "waiting for lookup…" if self.busy_msg else "⏎ looks it up", "none": "no convincing match",
               "error": "lookup failed", "add": "⏎ add this entry and link the file",
               "existing": f"already in the library as {p.entry_key}: ⏎ link the file to it",
               "dup": f"already in the library as {p.entry_key}, which has a file (duplicate PDF?)"}[p.status]
        t.append("\n" + msg + "\n", style=GREEN if p.status in ("add", "existing") else MUTED)
        if p.note:
            t.append(p.note + "\n", style=MUTED)
        if p.hit:
            t.append(f"score {p.score:.0f}\n", style=MUTED)
            return Group(t, Text(""), self.preview_hit(p.hit))
        t.append("\n⏎ to search MathSciNet or arXiv for this file.", style=MUTED)
        return t

    def preview_file(self, d: DocFile):
        t = Text()
        t.append(d.name + "\n", style="bold")
        try:
            stt = os.stat(d.path)
            t.append(f"{d.rel}\n{stt.st_size / 1e6:.1f} MB · {time.strftime('%Y-%m-%d', time.localtime(stt.st_mtime))}\n",
                     style=MUTED)
        except OSError:
            pass
        if d.folder == "":
            t.append("in library root — will be moved to papers/ when linked\n", style=YELLOW)
        if d.arxiv:
            t.append(f"arXiv id in name: {d.arxiv}\n", style=CORAL)
        t.append("\nBest matching entries (⏎ to choose):\n", style=MUTED)
        for e, s in self.core.lib.entry_candidates_for_file(d, self.core.entries, limit=6):
            st = self.core.status[e.key]
            t.append(f" {s:3.0f} ", style=GREEN if s >= 90 else MUTED)
            t.append({"ok": "● ", "missing": "✗ ", "none": "○ "}[st],
                     style={"ok": GREEN, "missing": RED, "none": "#555555"}[st])
            t.append(f"{latex.short_authors(e.last_names)} {e.year}  ", style=BLUE)
            t.append(f"{e.title}\n")
        t.append("\nNo match? /arxiv or /mr searches online using the file name.", style=MUTED)
        return t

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
        if isinstance(x, Entry):
            if self.core.status[x.key] == "ok":
                self.action_open()
            else:
                self.action_link()
        elif isinstance(x, DocFile):
            self.pick_entry_for_file(x)
        elif isinstance(x, tuple):
            self.accept_match(x)
        elif isinstance(x, JGroup):
            self.choose_journal(x)
        elif isinstance(x, Proposal):
            self.accept_proposal(x)
        elif isinstance(x, DupGroup):
            self.choose_duplicate(x)
        elif isinstance(x, ep.EprintProposal):
            if x.status == "found":
                self._apply_eprints([x])
        elif isinstance(x, pub.PublishProposal):
            if x.hit:
                self.confirm_publish(x)
        elif isinstance(x, vers.VersionCheck):
            if x.status == "newer":
                self._update_versions([x])
            elif x.status == "current":
                self.notify(f"{x.key} is up to date (v{x.local})", timeout=2)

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
            self._back_to_find()
        elif self.mode != "library":
            self.set_mode("library")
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
        if n == "acceptall":
            self.accept_all(arg)
        elif n == "groups":
            self.action_groups()
        elif n == "published":
            self.start_publish(arg)
        elif n == "versions":
            self.start_versions(arg)
        elif n == "eprints":
            self.start_eprints(arg)
        elif n == "download":
            self.download_entry()
        elif n == "duplicates":
            self.start_duplicates()
        elif n == "find":
            self.start_find(arg)
        elif n == "uniformize":
            self.start_uniformize(all_=arg.lower() == "all")
        elif n == "as":
            self.journal_as(arg)
        elif n == "filter":
            self.apply_filter(arg)
        elif n == "sort":
            self.apply_sort(arg)
        elif n in ("arxiv", "mr"):
            self.start_online(n, arg)
        elif n == "files":
            self.set_mode("files")
        elif n == "match":
            self.start_match()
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
        elif n == "export":
            self.export()
        elif n == "reload":
            self.action_reload()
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

    # find missing entries online -------------------------------------------
    def _get_finder(self) -> Finder:
        if self._finder is None:
            cache = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                                 "bibrb", "lookup.json")
            self._finder = Finder(lambda q: arxiv.search(q)[0], self.core.msn.search, cache_path=cache)
        return self._finder

    def start_find(self, arg: str = ""):
        """/find: list the unlinked documents; ⏎ looks one up.  /find <words>: look up all unlinked
        documents whose path contains the words, in the background ('papers', 'books', 'inbox' =
        loose files in the library root; 'refresh' ignores cached results)."""
        words = arg.split()
        refresh = "refresh" in words
        inbox = "inbox" in words
        terms = [latex.normalize(w) for w in words if w not in ("refresh", "inbox")]
        files = sorted(self.core.unlinked_files(), key=lambda d: (d.folder != "", d.rel.lower()))
        files = [d for d in files if (not inbox or d.folder == "")
                 and all(t in latex.normalize(d.rel) for t in terms)]
        if not files:
            self.notify("no unlinked documents match", timeout=2)
            return
        self.proposals = [Proposal(d) for d in files]
        self._cancel["find"].clear()
        self.set_mode("find", "")
        if not (terms or inbox):
            # no words: just the list; cached results are shown, the rest is looked up on ⏎
            f = self._get_finder()
            if not refresh:
                self.proposals = [f.cached(d) or Proposal(d) for d in files]
                for p in self.proposals:
                    if p.status != "pending":
                        self._found(p, p, 0, 0)
                self.refresh_list()
            self.notify(f"{len(files)} unlinked documents · ⏎ looks one up · /find <words> looks up all "
                        "matching ones (e.g. /find papers, /find books, /find inbox)", title="find", timeout=8)
            return
        self.busy_msg = f"Looking up 0/{len(files)} documents…"
        self._find_worker(list(self.proposals), refresh)

    @work(thread=True, exclusive=True, group="find")
    def _find_worker(self, todo: list[Proposal], refresh: bool):
        f = self._get_finder()
        n = len(todo)
        for i, p in enumerate(todo):
            if self._cancel["find"].is_set():
                break
            new = f.lookup(p.file, refresh=refresh)
            self.app.call_from_thread(self._found, p, new, i + 1, n)
            if i % 10 == 9:
                f.save()
        f.save()
        self.app.call_from_thread(self._find_done, self._cancel["find"].is_set())

    def _found(self, old: Proposal, new: Proposal, done: int, total: int):
        if new.status == "add" and new.hit is not None:
            dups = self.core.find_duplicates(new.hit)
            if dups:
                e = dups[0][0]
                new.entry_key = e.key
                new.status = "dup" if self.core.status.get(e.key) == "ok" else "existing"
        try:
            i = self.proposals.index(old)
        except ValueError:
            return                                  # skipped meanwhile
        self.proposals[i] = new
        if self.busy_msg and total:
            self.busy_msg = f"Looking up {done}/{total} documents…"
        if self.mode == "find" and not self.input.value.startswith("/"):
            sel = self.selected()
            self.refresh_list(stay=True)
            if sel is old:
                self.update_preview()

    @work(thread=True, group="find-now")
    def _priority_lookup(self, p: Proposal):
        new = self._get_finder().lookup(p.file)
        self.app.call_from_thread(self._priority_found, p, new)

    def _priority_found(self, old: Proposal, new: Proposal):
        self._found(old, new, 0, 0)
        if new in self.proposals and self.mode == "find":
            self.results.cursor = next((i for i, x in enumerate(self.items) if x is new), self.results.cursor or 0)
            if new.status == "pending":
                return
            self.accept_proposal(new)            # add / link dialog, or the no-match options

    def _find_done(self, cancelled: bool):
        self.busy_msg = ""
        c = {s: sum(p.status == s for p in self.proposals) for s in ("add", "existing", "dup", "none", "error")}
        self.notify(("stopped · " if cancelled else "") +
                    f"{c['add']} to add · {c['existing']} to link · {c['dup']} duplicates · "
                    f"{c['none']} not found" + (f" · {c['error']} errors" if c["error"] else ""),
                    title="find", timeout=8)

    def _drop_proposal(self, p: Proposal):
        self.proposals = [q for q in self.proposals if q is not p and q.file.rel != p.file.rel]
        self.refresh_list(stay=True)

    def accept_proposal(self, p: Proposal):
        if p.status == "pending":
            # look this one up right now (next to the background lookup), then continue
            self.notify(f"looking up {p.file.name}…", timeout=2)
            self._priority_lookup(p)
            return
        if p.status in ("existing", "dup") and p.entry_key in self.core.bib.by_key:
            e = self.core.bib.by_key[p.entry_key]
            extra = f"\n(it already links {', '.join(e.files)}, which will be replaced)" if e.files else ""
            self.app.push_screen(
                Choice(f"Link to {e.key}?", Text.assemble((p.file.rel + "\n→ ", ""), (e.title, "bold"), (extra, YELLOW)),
                       [(f"Link {p.file.name} to {e.key}", True), ("Cancel", False)]),
                lambda ok: ok and (self._do_link(e, p.file), self._drop_proposal(p)))
            return
        if p.status in ("none", "error"):
            self._no_match_options(p)
            return
        self.pending_file = p.file
        self._find_current = p
        self.add_flow(p.hit)

    def _no_match_options(self, p: Proposal):
        """Nothing convincing found: add the best guess anyway, search by hand, open or skip."""
        from .lookup import file_hints, first_page, query
        au, words = file_hints(p.file, first_page(p.file.path))
        q_mr, q_ax = query(au, words, "mr"), query(au, words, "arxiv")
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
                self.pending_file = p.file
                self._find_current = p
                self.add_flow(p.hit)
            elif c in ("mr", "arxiv"):
                self._find_current = p
                self._from_find = True
                self.set_mode(c, q_mr if c == "mr" else q_ax)
                self.pending_file = p.file
                self.update_hints()
                if (q_mr if c == "mr" else q_ax):
                    self.online_search(c, q_mr if c == "mr" else q_ax)
            elif c == "open":
                open_external(self.core.cfg.viewer, p.file.path)
            elif c == "skip":
                self._drop_proposal(p)
        self.app.push_screen(Choice("No convincing match", body, choices), done)

    def _back_to_find(self, drop: Proposal | None = None):
        """Return from an /mr or /arxiv search started in /find, at the same document."""
        cur = self._find_current
        self._from_find = False
        self._find_current = None
        self.set_mode("find")
        if drop is not None:
            self._drop_proposal(drop)
        elif cur is not None:
            idx = next((i for i, x in enumerate(self.items) if x is cur), None)
            if idx is not None:
                self.results.cursor = idx

    def accept_all_found(self, thr: float):
        todo = [p for p in self.proposals if p.status in ("add", "existing") and p.hit and p.score >= thr]
        if not todo:
            self.notify(f"nothing to accept with score ≥ {thr:.0f}", timeout=2)
            return
        body = Text()
        for p in todo[:40]:
            body.append(f"{p.score:3.0f} ", style=MUTED)
            body.append("link → " + p.entry_key if p.status == "existing" else "add " + p.hit.key,
                        style=BLUE if p.status == "existing" else GREEN)
            body.append(f"  {p.file.name}\n", style=MUTED)
        if len(todo) > 40:
            body.append(f"… and {len(todo) - 40} more\n", style=MUTED)

        def done(ok):
            if not ok:
                return
            added = linked = 0
            errors = []
            for p in todo:
                try:
                    if p.status == "existing":
                        self.core.link(p.entry_key, p.file)
                        linked += 1
                    elif p.hit.key in self.core.bib.by_key:
                        continue
                    else:
                        self.core.add(p.hit, link_file=p.file)
                        added += 1
                except Exception as ex:  # noqa: BLE001
                    errors.append(f"{p.file.name}: {ex}")
            done_files = {p.file.rel for p in todo}
            self.proposals = [p for p in self.proposals if p.file.rel not in done_files]
            self.notify(f"added {added} · linked {linked}" + (f" · {len(errors)} errors" if errors else ""),
                        title="find", severity="warning" if errors else "information", timeout=6)
            self.after_change()
        self.app.push_screen(Choice(f"Accept {len(todo)} results with score ≥ {thr:.0f}?", body,
                                    [("Add / link all", True), ("Cancel", False)]), done)

    # journals ------------------------------------------------------------
    def start_uniformize(self, all_: bool = False):
        self.busy_msg = "Comparing journal names…"
        self._journal_worker(all_)

    @work(thread=True, exclusive=True, group="journals")
    def _journal_worker(self, all_: bool):
        groups = self.core.journal_groups()
        self.app.call_from_thread(self._journals_ready, groups, all_)

    def _journals_ready(self, groups, all_):
        self.busy_msg = ""
        self.journal_groups = groups
        self.set_mode("journals", "")
        n = sum(g.n_change for g in groups)
        self.notify(f"{len(groups)} journals with variant spellings · {n} entries" if groups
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
                self.action_skip()
            elif target == "__custom__":
                with self.input.prevent(Input.Changed):
                    self.input.value = f"/as {g.target}"
                    self.input.cursor_position = len(self.input.value)
                self.refresh_list(keep=g)
            else:
                self._apply_journals([(g, target)])
        self.app.push_screen(Choice("Uniformize journal name", self.preview_group(g, hints=False), choices), done)

    def journal_as(self, name: str):
        g = self.selected() if self.mode == "journals" else None
        if not isinstance(g, JGroup):
            self.notify("/as works in /uniformize: select a journal first", severity="warning")
            return
        if not name.strip():
            self.notify("usage: /as Commun. Math. Phys.", severity="warning")
            return
        self._apply_journals([(g, name.strip())])

    def _apply_journals(self, choices):
        try:
            n = self.core.uniformize(choices)
        except Exception as ex:  # noqa: BLE001
            self.notify(str(ex), title="uniformize failed", severity="error", timeout=8)
            return
        done = {id(g) for g, _ in choices}
        self.journal_groups = [g for g in self.journal_groups if id(g) not in done]
        self._cand_cache.clear()
        self.update_header()
        if self.mode != "journals":
            self.set_mode("journals", "")
        self.refresh_list(stay=True)
        what = choices[0][1] if len(choices) == 1 else f"{len(choices)} journals"
        self.notify(f"{n} entries → {what}", title="papers.bib", timeout=4)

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
        self.app.push_screen(
            Choice(f"Apply all {len(gs)} recommendations ({n} entries)?", body,
                   [("Apply all", True), ("Review one by one", False)]),
            lambda ok: ok and self._apply_journals([(g, g.target) for g in gs]))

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
        return None

    def action_open(self):
        x = self.selected()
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
        elif isinstance(x, DocFile):
            open_external(viewer, x.path)
        elif isinstance(x, tuple):
            open_external(viewer, x[1].path)
        elif isinstance(x, Proposal):
            open_external(viewer, x.file.path)
        elif isinstance(x, ep.EprintProposal) and x.arxiv:
            open_external(viewer, f"https://arxiv.org/abs/{x.arxiv}")
        elif isinstance(x, vers.VersionCheck):
            open_external(viewer, f"https://arxiv.org/abs/{x.arxiv}")
        elif isinstance(x, pub.PublishProposal) and x.hit:
            open_external(viewer, f"https://mathscinet.ams.org/mathscinet/article?mr={x.hit.mrnumber}")
        elif isinstance(x, Hit):
            url = (f"https://arxiv.org/abs/{x.arxiv}" if x.source == "arxiv"
                   else f"https://mathscinet.ams.org/mathscinet/article?mr={x.mrnumber}")
            open_external(viewer, url)

    def action_copy(self):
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

    def after_change(self, keep=None):
        """Refresh after a change: select `keep` if given, otherwise stay where we are (if the
        selected row went away, e.g. a linked document in /find, the next one is selected)."""
        self._cand_cache.clear()
        self._dup_cache.clear()
        self.update_header()
        if keep is None:
            self.refresh_list(stay=True)
        else:
            self.refresh_list(keep=keep)

    # link a document to an entry ------------------------------------------
    def action_link(self):
        e = self._sel_entry()
        if e is None:
            if isinstance(self.selected(), DocFile):
                self.pick_entry_for_file(self.selected())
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
                    if all(t in latex.normalize(d.rel) for t in terms)][:300]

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
        """^d: download the PDF of the selected entry (same as /download)."""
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

    @work(thread=True, exclusive=True, group="download")
    def _download_worker(self, key: str, source: str):
        def find_arxiv(e: Entry) -> str:
            from .lookup import same_paper, _sig_words, query
            from .sources import Hit as _Hit
            me = _Hit("bib", e.key, e.title, e.authors, e.year)
            au = latex.strip_accents(e.last_names[0]).split()[-1] if e.last_names else ""
            for h in arxiv.search(query(au, _sig_words(e.title, 6), "arxiv"))[0]:
                if same_paper(h, me):
                    return h.arxiv
            return ""
        try:
            rel, url = self.core.download_pdf(key, source, find_arxiv, replace=key in self._replacing)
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
        self._suggest_download(w["key"], ready)

    def _suggest_download(self, key: str, ready):
        e = self.core.bib.by_key.get(key)
        if e is None:
            self.stop_download_watch()
            return
        dest = os.path.relpath(self.core.canonical_path(e, ".pdf"), self.core.cfg.root)
        path, mtime, size = ready[0]
        score = self.core.title_on_first_page(key, path)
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

    def pick_entry_for_file(self, d: DocFile):
        initial = self.core.lib.entry_candidates_for_file(d, self.core.entries, limit=30)

        def filt(q):
            return [(e, None) for e in self.core.search(q, limit=200)[0]]

        def render(item, width=0):
            e, s = item
            st = self.core.status[e.key]
            t = Text(no_wrap=True, overflow="ellipsis")
            t.append(f"{s:3.0f} " if s is not None else "    ", style=GREEN if (s or 0) >= 90 else MUTED)
            t.append({"ok": "● ", "missing": "✗ ", "none": "○ "}[st],
                     style={"ok": GREEN, "missing": RED, "none": "#555555"}[st])
            t.append(f"{_ellip(latex.short_authors(e.last_names), 22):<22} ", style=BLUE)
            t.append(f"{e.year:>4}  ", style=MUTED)
            t.append(e.title)
            return t

        def done(item):
            if item is None:
                return
            e = item[0]
            if self.core.status[e.key] == "ok":
                self.app.push_screen(
                    Choice("Replace existing file?",
                           Text(f"{e.key} already links {', '.join(e.files)}"),
                           [("Replace", True), ("Cancel", False)]),
                    lambda ok: ok and self._do_link(e, d))
            else:
                self._do_link(e, d)

        sub = Text.assemble(("file  ", MUTED), (d.rel, YELLOW))
        self.app.push_screen(Picker("Link to which entry?", sub, initial, filt, render,
                                    lambda it: self.core.entry_path(it[0]) and open_external(
                                        self.core.cfg.viewer, self.core.entry_path(it[0]))), done)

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
        elif isinstance(x, (ep.EprintProposal, pub.PublishProposal, vers.VersionCheck)) and x.key in by:
            self.delete_selected(by[x.key])

    def delete_from_group(self, g: DupGroup):
        by = self.core.bib.by_key
        choices = [(f"Delete {k}   ({'published' if by[k].mrnumber else 'arXiv' if by[k].arxiv_id else by[k].type}"
                    f"{', has file' if self.core.status.get(k) == 'ok' else ''})", k) for k in g.keys if k in by]
        choices.append(("Cancel", None))
        self.app.push_screen(Choice("Delete which entry?", self.preview_dups(g), choices,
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
                self._drop_proposal(proposal)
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
    def start_publish(self, arg: str = ""):
        pool = self.core.search(arg, limit=1_000_000)[0] if arg.strip() else self.core.entries
        entries = pub.candidates(pool)
        if not entries:
            self.notify("no arXiv preprints (entries with an arXiv id and no MR number)", timeout=3)
            return
        self.publish_props = [pub.PublishProposal(e.key) for e in entries]
        self._cancel["publish"].clear()
        self.set_mode("publish", "")
        self.busy_msg = f"Asking MathSciNet about {len(entries)} preprints…"
        self._publish_worker([e.key for e in entries])

    @work(thread=True, exclusive=True, group="publish")
    def _publish_worker(self, keys: list[str]):
        rate = RateLimit(0)                 # MathSciNet's limit is enforced in MathSciNet.search
        by = self.core.bib.by_key
        for i, k in enumerate(keys):
            if self._cancel["publish"].is_set():
                break
            e = by.get(k)
            if e is None:
                continue
            rate.wait()
            p = pub.lookup(e, Core.query_for_entry(e, "mr"), self.core.msn.search, by)
            self.app.call_from_thread(self._published_found, p, f"Asking MathSciNet {i + 1}/{len(keys)}…")
        self.app.call_from_thread(self._publish_done)

    def _published_found(self, p, msg):
        idx = {q.key: i for i, q in enumerate(self.publish_props)}
        if p.key in idx:
            self.publish_props[idx[p.key]] = p
        if self.busy_msg:
            self.busy_msg = msg
        if self.mode == "publish" and not self.input.value.startswith("/"):
            self.refresh_list(stay=True)

    def _publish_done(self):
        self.busy_msg = ""
        found = [p for p in self.publish_props if p.hit]
        certain = sum(p.certain for p in found)
        note = self.core.msn.last_mode
        self.notify(f"{len(found)} published versions found ({certain} certain)"
                    + (f" · {note}" if note and note not in ("MathSciNet", "MR number") and "showing" not in note
                       else ""), title="published", timeout=8)

    def action_publish_one(self):
        """^p on an arXiv preprint: look for its published version right away."""
        e = self._sel_entry() if self.effective_mode == "library" else None
        if e is None:
            return
        if not e.arxiv_id or e.mrnumber:
            self.notify(f"{e.key} is not an arXiv preprint", timeout=2)
            return
        self.busy_msg = f"Looking for the published version of {e.key}…"
        self._publish_one_worker(e.key)

    @work(thread=True, exclusive=True, group="publish")
    def _publish_one_worker(self, key: str):
        e = self.core.bib.by_key.get(key)
        p = pub.lookup(e, Core.query_for_entry(e, "mr"), self.core.msn.search, self.core.bib.by_key)
        self.app.call_from_thread(self._publish_one_done, p)

    def _publish_one_done(self, p):
        self.busy_msg = ""
        if p.hit:
            self.confirm_publish(p)
        else:
            note = self.core.msn.last_mode
            self.notify(p.note + (f"\n{note}" if note and note not in ("MathSciNet", "MR number") else ""),
                        title=p.key, severity="error" if p.status == "error" else "information", timeout=6)

    def confirm_publish(self, p):
        e = self.core.bib.by_key.get(p.key)
        if e is None or p.hit is None:
            return
        head = Text()
        head.append(f"{p.key}", style=f"bold {CORAL}")
        head.append(f"  {e.title}\n", style=MUTED)
        head.append("→ ", style=MUTED)
        head.append(f"{p.hit.key}", style=f"bold {GREEN}")
        head.append(f"  {p.hit.venue}\n", style="")
        head.append(("✓ MathSciNet links this publication to arXiv:" + e.arxiv_id) if p.certain
                    else "≈ same title and a common author (MathSciNet has no arXiv link): please check", style=GREEN
                    if p.certain else YELLOW)
        head.append("\n\nThe kept entry gets the file, groups and keywords, and the arXiv id as eprint.\n"
                    f"The key changes from {p.key} to {p.hit.key}: update \\cite commands that use it.\n",
                    style=MUTED)
        what = (f"Merge {p.key} into the existing {p.hit.key}" if p.status == "exists"
                else f"Replace {p.key} by {p.hit.key}")
        self.app.push_screen(Choice("Published version found", Group(head, self._bib_syntax(p.hit.bibtex)),
                                    [(what, True), ("Cancel", False)]),
                             lambda ok: ok and self._apply_publish([p]))

    def _apply_publish(self, props):
        done, errors = [], []
        for p in props:
            try:
                done.append((p.key, self.core.publish(p.key, p.hit)))
            except Exception as ex:  # noqa: BLE001
                errors.append(f"{p.key}: {ex}")
        keys = {p.key for p in props}
        self.publish_props = [p for p in self.publish_props if p.key not in keys]
        self._dup_cache.clear()
        self._cand_cache.clear()
        self.update_header()
        if done and self.mode == "library":
            self.refresh_list(keep=done[0][1])
        else:
            self.refresh_list(stay=True)
        msg = (f"{done[0][0]} → {done[0][1]}" if len(done) == 1 else f"replaced {len(done)} preprints")
        self.notify(msg + (f" · {len(errors)} failed: {errors[0]}" if errors else ""), title="papers.bib",
                    severity="warning" if errors else "information", timeout=6)

    # newer arXiv versions ----------------------------------------------------
    def start_versions(self, arg: str = ""):
        keys = {e.key for e in self.core.search(arg, limit=1_000_000)[0]} if arg.strip() else None
        pdfs = [(e, p) for e, p in self.core.arxiv_pdfs() if keys is None or e.key in keys]
        if not pdfs:
            self.notify("no linked PDFs of entries with an arXiv id", timeout=3)
            return
        self.version_checks = [vers.VersionCheck(e.key, e.arxiv_id, p) for e, p in pdfs]
        self.set_mode("versions", "")
        self.busy_msg = f"Reading the arXiv stamp of {len(pdfs)} PDFs…"
        self._versions_worker(list(self.version_checks))

    @work(thread=True, exclusive=True, group="versions")
    def _versions_worker(self, checks: list[vers.VersionCheck]):
        arxiv_pdfs = []
        for c in checks:
            c.local = vers.local_version(c.path, c.arxiv)
            if c.local:
                arxiv_pdfs.append(c)
        not_arxiv = len(checks) - len(arxiv_pdfs)
        self.app.call_from_thread(self._versions_progress, arxiv_pdfs,
                                  f"Asking arXiv about {len(arxiv_pdfs)} papers…")
        try:
            latest = vers.latest_versions([c.arxiv for c in arxiv_pdfs],
                                          lambda q, n: arxiv.search(q, max_results=n)[0])
        except Exception as ex:  # noqa: BLE001
            self.app.call_from_thread(self.notify, f"arXiv: {ex}", severity="error", timeout=8)
            latest = {}
        for c in arxiv_pdfs:
            if c.arxiv in latest:
                c.latest, c.latest_date, c.latest_title = latest[c.arxiv]
                c.status = "newer" if c.latest > c.local else "current"
            else:
                c.status = "error"
        self.app.call_from_thread(self._versions_done, arxiv_pdfs, not_arxiv)

    def _versions_progress(self, checks, msg):
        self.version_checks = checks
        self.busy_msg = msg
        if self.mode == "versions":
            self.refresh_list()

    def _versions_done(self, checks, not_arxiv: int):
        self.busy_msg = ""
        self.version_checks = checks
        if self.mode == "versions":
            self.refresh_list()
        n = sum(c.status == "newer" for c in checks)
        self.notify(f"{n} of {len(checks)} arXiv PDFs have a newer version"
                    + (f" · {not_arxiv} linked PDFs are not arXiv PDFs (journal versions), left alone"
                       if not_arxiv else ""), title="versions", timeout=8)

    def _update_versions(self, checks):
        self.busy_msg = f"Downloading {len(checks)} newer version{'s' if len(checks) != 1 else ''}…"
        self._update_versions_worker(list(checks))

    @work(thread=True, exclusive=True, group="download")
    def _update_versions_worker(self, checks):
        done, errors = [], []
        for c in checks:
            try:
                self.core.update_arxiv_pdf(c.key, c.arxiv, c.latest, c.path)
                done.append(c)
            except Exception as ex:  # noqa: BLE001
                errors.append(f"{c.key}: {ex}")
        self.app.call_from_thread(self._versions_updated, done, errors)

    def _versions_updated(self, done, errors):
        self.busy_msg = ""
        for c in done:
            c.local, c.status = c.latest, "current"
        if self.mode == "versions":
            self.refresh_list(stay=True)
        msg = (f"{done[0].key}: replaced by arXiv v{done[0].latest}" if len(done) == 1
               else f"replaced {len(done)} PDFs by their latest arXiv version")
        self.notify(msg + (f" · {len(errors)} failed: {errors[0]}" if errors else ""), title="versions",
                    severity="warning" if errors else "information", timeout=6)

    # missing arXiv ids -------------------------------------------------------
    def start_eprints(self, arg: str = ""):
        entries = ep.candidates(self.core.search(arg, limit=1_000_000)[0] if arg.strip() else self.core.entries)
        if not entries:
            self.notify("all matching entries have an arXiv id", timeout=3)
            return
        self.eprint_props = [ep.EprintProposal(e.key) for e in entries]
        self._cancel["eprints"].clear()
        self.set_mode("eprints", "")
        self.busy_msg = f"Asking MathSciNet about {sum(1 for e in entries if e.mrnumber)} MR entries…"
        self._eprint_worker([e.key for e in entries])

    @work(thread=True, exclusive=True, group="eprints")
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
            self.app.call_from_thread(self.notify, f"MathSciNet: {ex}", severity="warning")
        if m is None and mrs:
            self.app.call_from_thread(self.notify, "no MathSciNet access (VPN / sshuttle / pairing?): "
                                      "using arXiv search only", severity="warning", timeout=8)
        updates = []
        for e in mrs:
            if m and e.mrnumber in m:
                updates.append(ep.EprintProposal(e.key, "found", m[e.mrnumber], "MathSciNet"))
        self.app.call_from_thread(self._eprints_found, updates)
        # 2. arXiv search for the rest
        done_keys = {u.key for u in updates}
        rest = [e for e in entries if e.key not in done_keys]
        todo = [e for e in rest if ep.worth_arxiv_search(e)]
        self.app.call_from_thread(self._eprints_found,
                                  [ep.EprintProposal(e.key, "none", note=f"before {ep.ARXIV_START}")
                                   for e in rest if not ep.worth_arxiv_search(e)])
        rate = RateLimit(0)                 # arXiv's 3 s limit is enforced in arxiv.search
        search = lambda q: arxiv.search(q)[0]  # noqa: E731
        for i, e in enumerate(todo):
            if self._cancel["eprints"].is_set():
                break
            p = cache.get(e)
            if p is None:
                p = ep.search_one(e, search, rate)
                cache.put(e, p)
                if i % 10 == 9:
                    cache.save()
            self.app.call_from_thread(self._eprints_found, [p], f"Searching arXiv {i + 1}/{len(todo)}…")
        cache.save()
        self.app.call_from_thread(self._eprints_done)

    def _eprints_found(self, updates, msg: str | None = None):
        idx = {p.key: i for i, p in enumerate(self.eprint_props)}
        for u in updates:
            if u.key in idx:
                self.eprint_props[idx[u.key]] = u
        if msg and self.busy_msg:
            self.busy_msg = msg
        if self.mode == "eprints" and not self.input.value.startswith("/"):
            self.refresh_list(stay=True)

    def _eprints_done(self):
        self.busy_msg = ""
        n = sum(p.status == "found" for p in self.eprint_props)
        self.notify(f"{n} arXiv ids found · /acceptall adds them all", title="arXiv ids", timeout=8)

    def _apply_eprints(self, props):
        try:
            n = self.core.add_eprints({p.key: (p.arxiv, p.primaryclass) for p in props})
        except Exception as ex:  # noqa: BLE001
            self.notify(str(ex), title="could not add arXiv ids", severity="error", timeout=8)
            return
        keys = {p.key for p in props}
        self.eprint_props = [p for p in self.eprint_props if p.key not in keys]
        self._dup_cache.clear()
        self.update_header()
        self.refresh_list(stay=True)
        self.notify(f"added {n} arXiv id{'s' if n != 1 else ''}", title="papers.bib", timeout=4)

    # duplicates ------------------------------------------------------------
    def start_duplicates(self):
        self.dup_groups = self.core.duplicate_groups()
        self.set_mode("dups", "")
        n = sum(g.strong for g in self.dup_groups)
        self.notify(f"{len(self.dup_groups)} groups of duplicates · {n} with the same arXiv id / MR number / DOI"
                    if self.dup_groups else "no duplicates found", timeout=5)

    def _merge_text(self, g: DupGroup, keep: str) -> str:
        others = [k for k in g.keys if k != keep]
        return f"Keep {keep}, delete {', '.join(others)}"

    def choose_duplicate(self, g: DupGroup):
        by = self.core.bib.by_key
        choices = []
        for k in sorted(g.keys, key=lambda k: k != g.keep):
            e = by[k]
            desc = "published" if e.mrnumber else ("arXiv" if e.arxiv_id else e.type)
            if self.core.status[k] == "ok":
                desc += ", has file"
            choices.append((self._merge_text(g, k) + f"   ({desc}{', recommended' if k == g.keep else ''})", k))
        choices += [("Not duplicates (skip)", "__skip__"), ("Cancel", None)]
        body = Group(self.preview_dups(g), Text(
            "\nThe kept entry gets the file, groups, keywords and arXiv info the others have.\n"
            "Deleted keys disappear: update \\cite commands that use them.", style=YELLOW))

        def done(keep):
            if keep is None:
                return
            if keep == "__skip__":
                self.action_skip()
                return
            self._merge([(g, keep)])
        self.app.push_screen(Choice(f"Duplicates: {', '.join(g.reasons)}", body, choices), done)

    def _merge(self, todo: list[tuple[DupGroup, str]]):
        n, errors = 0, []
        for g, keep in todo:
            try:
                self.core.merge(keep, [k for k in g.keys if k != keep])
                n += 1
            except Exception as ex:  # noqa: BLE001
                errors.append(f"{keep}: {ex}")
        done = {id(g) for g, _ in todo}
        self.dup_groups = [g for g in self.dup_groups if id(g) not in done]
        self._cand_cache.clear()
        self.update_header()
        self.refresh_list(stay=True)
        msg = (self._merge_text(todo[0][0], todo[0][1]) if n == 1 and len(todo) == 1
               else f"merged {n} groups")
        self.notify(msg + (f" · {len(errors)} errors: {errors[0]}" if errors else ""), title="papers.bib",
                    severity="warning" if errors else "information", timeout=6)

    def merge_all_strong(self):
        todo = [g for g in self.dup_groups if g.strong]
        if not todo:
            self.notify("no groups with the same arXiv id / MR number / DOI", timeout=3)
            return
        body = Text()
        for g in todo:
            body.append(f"keep {g.keep:<16}", style=GREEN)
            body.append(" delete " + ", ".join(k for k in g.keys if k != g.keep) + f"   ({', '.join(g.reasons)})\n",
                        style=MUTED)
        body.append("\nTitle-only groups (□) are left for you to review.", style=MUTED)
        self.app.push_screen(Choice(f"Merge {len(todo)} groups with the same identifier?", body,
                                    [("Merge all, keeping the recommended entry", True), ("Cancel", False)]),
                             lambda ok: ok and self._merge([(g, g.keep) for g in todo]))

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
            self._back_to_find(drop=self._find_current)
            return
        if self._find_current is not None and self.mode == "find":
            self._drop_proposal(self._find_current)
            self._find_current = None
            return
        self.saved_input["library"] = key
        self.set_mode("library", key)

    # auto-match ------------------------------------------------------------
    def start_match(self):
        self.set_mode("match")
        self.busy_msg = "Matching entries without files against unlinked documents…"
        self._match_worker()

    @work(thread=True, exclusive=True, group="match")
    def _match_worker(self):
        entries = [e for e in self.core.entries if self.core.status[e.key] == "none"]
        files = self.core.unlinked_files()
        pairs = self.core.lib.auto_match(entries, files, threshold=75)
        self.app.call_from_thread(self._match_done, pairs)

    def _match_done(self, pairs):
        self.busy_msg = ""
        self.match_pairs = pairs
        if self.mode == "match":
            self.refresh_list()
        self.notify(f"{len(pairs)} suggestions", timeout=3)

    def accept_match(self, p):
        e, d, s = p
        try:
            self.core.link(e.key, d)
        except Exception as ex:  # noqa: BLE001
            self.notify(f"link failed: {ex}", severity="error")
            return
        self.match_pairs = [q for q in self.match_pairs if q is not p and q[1].rel != d.rel and q[0].key != e.key]
        self.notify(f"{e.key} → {d.name}", title="linked", timeout=2)
        self.update_header()
        self.refresh_list(stay=True)

    def action_skip(self):
        x = self.selected()
        if self.mode == "find" and isinstance(x, Proposal):
            self._drop_proposal(x)
            return
        if self.mode == "publish" and isinstance(x, pub.PublishProposal):
            self.publish_props = [p for p in self.publish_props if p is not x]
            self.refresh_list(stay=True)
            return
        if self.mode == "versions" and isinstance(x, vers.VersionCheck):
            self.version_checks = [c for c in self.version_checks if c is not x]
            self.refresh_list(stay=True)
            return
        if self.mode == "eprints" and isinstance(x, ep.EprintProposal):
            self.eprint_props = [p for p in self.eprint_props if p is not x]
            self.refresh_list(stay=True)
            return
        if self.mode == "dups" and isinstance(x, DupGroup):
            self.dup_groups = [g for g in self.dup_groups if g is not x]
            self.refresh_list(stay=True)
            return
        if self.mode == "journals" and isinstance(x, JGroup):
            self.journal_groups = [g for g in self.journal_groups if g is not x]
            self.refresh_list(stay=True)
            return
        if self.mode == "match" and isinstance(x, tuple):
            self.match_pairs = [q for q in self.match_pairs if q is not x]
            self.refresh_list(stay=True)

    def accept_all(self, arg: str):
        try:
            thr = float(arg or 95)
        except ValueError:
            self.notify("usage: /acceptall 95", severity="error")
            return
        if self.mode == "find":
            self.accept_all_found(thr)
            return
        if self.mode == "dups":
            self.merge_all_strong()
            return
        if self.mode == "publish":
            todo = [p for p in self.publish_props if p.hit and p.certain]
            if not todo:
                self.notify("no certain matches (✓ arXiv id) to replace; review ≈ title matches one by one",
                            timeout=4)
                return
            body = Text()
            for p in todo[:40]:
                body.append(f"{p.key:<16} → ", style=CORAL)
                body.append(f"{p.hit.key:<12}", style=GREEN)
                body.append(f" {p.hit.venue}\n", style=MUTED)
            if len(todo) > 40:
                body.append(f"… and {len(todo) - 40} more\n", style=MUTED)
            body.append("\nThe keys change: update \\cite commands that use the arXiv keys.", style=YELLOW)
            self.app.push_screen(Choice(f"Replace {len(todo)} preprints by their published versions?", body,
                                        [("Replace all", True), ("Cancel", False)], default=1),
                                 lambda ok: ok and self._apply_publish(todo))
            return
        if self.mode == "versions":
            newer = [c for c in self.version_checks if c.status == "newer"]
            if not newer:
                self.notify("all checked arXiv PDFs are up to date", timeout=2)
                return
            body = Text()
            for c in newer[:40]:
                body.append(f"{c.key:<16} ", style=CORAL)
                body.append(f"{c.arxiv:<16} {c.label}\n", style=GREEN)
            self.app.push_screen(Choice(f"Replace {len(newer)} PDFs by their latest arXiv version?", body,
                                        [("Download and replace all (old versions to the trash)", True),
                                         ("Cancel", False)]),
                                 lambda ok: ok and self._update_versions(newer))
            return
        if self.mode == "eprints":
            found = [p for p in self.eprint_props if p.status == "found"]
            if not found:
                self.notify("no arXiv ids found (yet)", timeout=2)
                return
            body = Text()
            for p in found[:40]:
                body.append(f"{p.key:<16} ", style=CORAL)
                body.append(f"arXiv:{p.arxiv:<16}", style=GREEN)
                body.append(f" {p.source}\n", style=MUTED)
            if len(found) > 40:
                body.append(f"… and {len(found) - 40} more\n", style=MUTED)
            self.app.push_screen(Choice(f"Add {len(found)} arXiv ids?", body, [("Add all", True), ("Cancel", False)]),
                                 lambda ok: ok and self._apply_eprints(found))
            return
        if self.mode != "match":
            self.notify("/acceptall works in the review lists: /match, /find, /duplicates, /eprints, "
                        "/published, /versions", timeout=5)
            return
        todo = [p for p in self.match_pairs if p[2] >= thr]
        if not todo:
            self.notify(f"no suggestions ≥ {thr:.0f}", timeout=2)
            return
        body = Text()
        for e, d, s in todo[:40]:
            body.append(f"{s:3.0f} {e.key:<14} ", style=MUTED)
            body.append(d.name + "\n")
        if len(todo) > 40:
            body.append(f"… and {len(todo) - 40} more\n", style=MUTED)

        def done(ok):
            if not ok:
                return
            n, errors = 0, []
            for p in todo:
                try:
                    self.core.link(p[0].key, p[1])
                    n += 1
                except Exception as ex:  # noqa: BLE001
                    errors.append(f"{p[0].key}: {ex}")
            done_keys = {p[0].key for p in todo} - {e.split(":")[0] for e in errors}
            self.match_pairs = [p for p in self.match_pairs if p[0].key not in done_keys]
            self.notify(f"linked {n} documents" + (f" · {len(errors)} failed: {errors[0]}" if errors else ""),
                        severity="warning" if errors else "information", timeout=6)
            self.after_change()
        self.app.push_screen(Choice(f"Link all {len(todo)} suggestions with score ≥ {thr:.0f}?", body,
                                    [("Link all", True), ("Cancel", False)]), done)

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
