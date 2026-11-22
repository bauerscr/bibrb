"""bibrb — a snappy terminal UI for a BibTeX library of papers and books."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import tempfile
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
from .core import Core
from .pdfs import DocFile
from .sources import Hit
from .sources import arxiv
from .widgets import VList

CORAL = "#D97757"
MUTED = "#8a8a8a"
GREEN = "#7FB685"
RED = "#E06C75"
YELLOW = "#E5C07B"
BLUE = "#7AA2F7"
SPINNER = "·✢✳✶✻✽✻✶✳✢"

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
    Command("arxiv", "[query]", "search arXiv (empty: use selected entry / file)", ("a",)),
    Command("mr", "[query]", "search MathSciNet (au: ti: y:, or MR number)", ("mathscinet", "m")),
    Command("files", "", "documents not linked to any entry"),
    Command("match", "", "suggest entry ↔ file links for unlinked PDFs"),
    Command("library", "", "back to the library", ("lib", "l")),
    Command("nopdf", "", "library: entries without a file  (same as typing -pdf)"),
    Command("broken", "", "library: entries whose file is missing  (!pdf)"),
    Command("link", "", "link a document to the selected entry          ^l"),
    Command("open", "", "open the selected document                     ^o"),
    Command("edit", "", "edit the selected entry in $EDITOR             ^e"),
    Command("copy", "", "copy the citation key                          ^y"),
    Command("unlink", "", "remove the file field of the selected entry"),
    Command("delete", "", "delete the selected entry (asks first)"),
    Command("export", "", "run make-all-bibtex → all.bib"),
    Command("reload", "", "re-read papers.bib and rescan document folders  ^r"),
    Command("help", "", "keys and commands", ("?",)),
    Command("quit", "", "exit", ("q", "exit")),
]
CMD_BY_NAME = {n: c for c in COMMANDS for n in (c.name, *c.alias)}

MODE_LABEL = {
    "library": "",
    "arxiv": "arXiv",
    "mr": "MathSciNet",
    "files": "files",
    "match": "match",
    "cmd": "",
}
PLACEHOLDER = {
    "library": "Search papers.bib  ·  / for commands",
    "arxiv": "Search arXiv — words, au:name, ti:word, cat:math.PR, or an arXiv id",
    "mr": "Search MathSciNet — au:name ti:words y:2020, or an MR number",
    "files": "Filter unlinked documents",
    "match": "Filter suggestions",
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
    subprocess.Popen(shlex.split(viewer) + [target], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


# ═════════════════════════════════════════════════════════════════ modals
class Choice(ModalScreen):
    """Claude-Code style prompt: a body and a numbered list of choices."""

    BINDINGS = [Binding("escape", "dismiss(None)", "cancel"),
                Binding("up", "move(-1)", show=False), Binding("down", "move(1)", show=False),
                Binding("enter", "pick", show=False)]

    def __init__(self, title: str, body, choices: list[tuple[str, object]]):
        super().__init__()
        self.title_ = title
        self.body = body
        self.choices = choices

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
        vl.set_items(list(range(len(self.choices))))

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
                     ("^s", "match: skip suggestion"),
                     ("^r", "reload papers.bib and rescan folders"),
                     ("tab", "complete /command"),
                     ("esc", "clear prompt · back to library"),
                     ("^c", "clear prompt · quit")]:
            t.append(f"  {k:<15}", style="bold")
            t.append(d + "\n")
        t.append("\nFilters\n", style=f"bold {CORAL}")
        t.append("  +pdf  has a file    -pdf  no file    !pdf  file missing on disk\n")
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

    # ---------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        yield Static(id="header")
        with Horizontal(id="main"):
            yield VList(self.render_item, id="results", empty="no matches")
            with VerticalScroll(id="preview"):
                yield Static(id="preview-body")
        yield Static(id="busy")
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
        self.query_one("#header", Static).update(t)

    def update_hints(self):
        h = {
            "library": "⏎ open pdf · ^l link · ^e edit · ^y copy key · /arxiv /mr add · /files · ? help",
            "arxiv": "⏎ search · ⏎ again to add selected · ^o abstract · esc back",
            "mr": "⏎ search · ⏎ again to add selected · ^o MathSciNet page · esc back",
            "files": "⏎ link to entry · ^o open · /arxiv /mr find online for this file · esc back",
            "match": "⏎ accept link · ^s skip · ^o open file · /acceptall 95 · esc back",
            "cmd": "⏎ run · tab complete · esc cancel",
        }[self.effective_mode]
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
    def refresh_list(self, keep: object = None):
        q = self.input.value
        mode = self.effective_mode
        if mode == "cmd":
            name = q[1:].split(" ")[0].lower()
            items = [c for c in COMMANDS if c.name.startswith(name) or any(a.startswith(name) for a in c.alias)]
            if name in CMD_BY_NAME and CMD_BY_NAME[name] in items:
                items.remove(CMD_BY_NAME[name])
                items.insert(0, CMD_BY_NAME[name])
            self.items, self.total = items, len(items)
        elif mode == "library":
            self.items, self.total = self.core.search(q, limit=1_000_000)
        elif mode in ("arxiv", "mr"):
            self.items = self.hits[mode]
            self.total = len(self.items)
        elif mode == "files":
            files = self.core.unlinked_files()
            files.sort(key=lambda d: (d.folder != "", d.rel.lower()))
            terms = latex.normalize(q).split()
            self.items = [d for d in files if all(t in latex.normalize(d.rel) for t in terms)]
            self.total = len(self.items)
        elif mode == "match":
            terms = latex.normalize(q).split()
            self.items = [p for p in self.match_pairs
                          if all(t in (p[0].haystack + " " + latex.normalize(p[1].rel)) for t in terms)]
            self.total = len(self.items)
        idx = 0
        if keep is not None:
            for i, x in enumerate(self.items):
                if x is keep or (isinstance(x, Entry) and isinstance(keep, str) and x.key == keep):
                    idx = i
                    break
        self.results.set_empty("⏎ to search" if mode in ("arxiv", "mr") else
                               ("working…" if mode == "match" and self.busy_msg else "no matches"))
        self.results.set_items(self.items, idx)
        self.update_hints()

    def on_resize(self, ev):
        self.query_one("#preview").display = self.size.width >= 100

    def render_item(self, x, width: int) -> Text:
        t = Text(no_wrap=True, overflow="ellipsis")
        if isinstance(x, Command):
            t.append(f"/{x.name:<10}", style=f"bold {CORAL}")
            t.append(f"{x.args:<9}", style=MUTED)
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

    def action_move(self, d: int):
        self.results.move(d)

    def action_escape(self):
        if self.busy_msg:
            self.busy_msg = ""
        elif self.input.value:
            self.input.value = ""
            if self.mode in ("arxiv", "mr"):
                self.refresh_list()
        elif self.mode != "library":
            self.set_mode("library")

    def action_ctrl_c(self):
        if self.input.value:
            self.input.value = ""
            return
        now = time.monotonic()
        if now - self._last_ctrl_c < 1.5:
            self.app.exit()
        else:
            self._last_ctrl_c = now
            self.notify("Press ^c again to exit", timeout=1.5)

    def action_complete(self):
        q = self.input.value
        if q.startswith("/") and " " not in q:
            x = self.selected()
            if isinstance(x, Command):
                self.input.value = f"/{x.name} "
                self.input.cursor_position = len(self.input.value)

    # ---------------------------------------------------------- commands
    def run_command(self, q: str):
        name, _, arg = q[1:].partition(" ")
        cmd = CMD_BY_NAME.get(name.lower())
        if cmd is None:
            x = self.selected()
            if isinstance(x, Command):
                cmd = x
            else:
                if name.lower() == "acceptall":
                    self.input.value = ""
                    self.accept_all(arg)
                    return
                self.notify(f"unknown command /{name}", severity="error")
                return
        arg = arg.strip()
        with self.input.prevent(Input.Changed):
            self.input.value = ""
        n = cmd.name
        if n in ("arxiv", "mr"):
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
            self.refresh_list(); self.action_link()
        elif n == "open":
            self.refresh_list(); self.action_open()
        elif n == "edit":
            self.refresh_list(); self.action_edit()
        elif n == "copy":
            self.refresh_list(); self.action_copy()
        elif n == "unlink":
            self.refresh_list(); self.unlink_selected()
        elif n == "delete":
            self.refresh_list(); self.delete_selected()
        elif n == "export":
            self.refresh_list(); self.export()
        elif n == "reload":
            self.action_reload()
        elif n == "help":
            self.refresh_list(); self.app.push_screen(Help())
        elif n == "quit":
            self.app.exit()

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

    def action_reload(self):
        self.core.refresh(rescan=True)
        self._cand_cache.clear()
        self.update_header()
        self.refresh_list(keep=self._sel_key())
        self.notify("reloaded", timeout=1.5)

    def _sel_key(self):
        e = self._sel_entry()
        return e.key if e else None

    def after_change(self, keep=None):
        self._cand_cache.clear()
        self._dup_cache.clear()
        self.update_header()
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

        def filt(q):
            terms = latex.normalize(q).split()
            return [(d, None) for d in self.core.lib.files
                    if all(t in latex.normalize(d.rel) for t in terms)][:300]

        def render(item, width=0):
            d, s = item
            t = Text(no_wrap=True, overflow="ellipsis")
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
            try:
                rel = self.core.link(e.key, d)
            except Exception as ex:  # noqa: BLE001
                self.notify(f"link failed: {ex}", severity="error")
                return
            self.notify(f"{e.key} → {rel}", title="linked", timeout=3)
            self.after_change(keep=e.key)

        self.app.push_screen(Picker("Link a document", sub, initial, filt, render,
                                    lambda it: open_external(self.core.cfg.viewer, it[0].path)), done)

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
                             lambda ok: ok and (self.core.unlink(e.key), self.after_change(keep=e.key)))

    def delete_selected(self):
        e = self._sel_entry()
        if not e:
            return

        def done(ok):
            if ok:
                self.core.delete(e.key)
                self.notify(f"deleted {e.key} (backup: papers.bib.bak)", timeout=4)
                self.after_change()
        self.app.push_screen(Choice(f"Delete {e.key}?", self._bib_syntax(e.raw),
                                    [("Delete entry", True), ("Cancel", False)]), done)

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

    def _edit_loop(self, key: str, text: str):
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
        try:
            newkey = self.core.replace_raw(key, new)
        except (BibParseError, KeyError, ValueError) as ex:
            self.app.push_screen(Choice("Could not save entry", Text(str(ex), style=RED),
                                        [("Edit again", True), ("Discard changes", False)]),
                                 lambda again: again and self._edit_loop(key, new))
            return
        self.notify(f"saved {newkey}", timeout=2)
        self.after_change(keep=newkey)

    # online search ---------------------------------------------------------
    def start_online(self, source: str, arg: str):
        sel = self.selected() if self.mode in ("library", "files", "match") else None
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
            self.app.call_from_thread(self._search_failed, source, str(ex))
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
        if note and note not in ("MathSciNet", "MR number"):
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
            key, err = (h.key if h.key in self.core.bib.by_key else None), str(ex)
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
        i = self.results.cursor or 0
        self.match_pairs = [q for q in self.match_pairs if q is not p and q[1].rel != d.rel and q[0].key != e.key]
        self.notify(f"{e.key} → {d.name}", title="linked", timeout=2)
        self.update_header()
        self.refresh_list()
        self.results.cursor = i

    def action_skip(self):
        x = self.selected()
        if self.mode == "match" and isinstance(x, tuple):
            i = self.results.cursor or 0
            self.match_pairs = [q for q in self.match_pairs if q is not x]
            self.refresh_list()
            self.results.cursor = i

    def accept_all(self, arg: str):
        try:
            thr = float(arg or 95)
        except ValueError:
            self.notify("usage: /acceptall 95", severity="error")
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
            n = 0
            for p in todo:
                try:
                    self.core.link(p[0].key, p[1])
                    n += 1
                except Exception:  # noqa: BLE001
                    pass
            self.match_pairs = [p for p in self.match_pairs if p not in todo]
            self.notify(f"linked {n} documents", timeout=3)
            self.after_change()
        self.app.push_screen(Choice(f"Link all {len(todo)} suggestions with score ≥ {thr:.0f}?", body,
                                    [("Link all", True), ("Cancel", False)]), done)

    # export ----------------------------------------------------------------
    def export(self):
        self.busy_msg = f"Running {self.core.cfg.export_cmd}…"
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
    CSS = """
    Screen { background: $background; }
    #header { height: 1; margin: 0 0 1 0; }
    #main { height: 1fr; }
    #results { width: 1fr; height: 1fr; padding: 0 1 0 1; }
    #preview { width: 44%; border-left: solid #2e2e2e; padding: 0 1 0 2; scrollbar-size-vertical: 1; }
    #busy { height: 1; padding: 0 1; display: none; }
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


def main():
    import argparse

    ap = argparse.ArgumentParser(prog="bibrb", description="Terminal UI for a BibTeX library.")
    ap.add_argument("--config", default=configmod.CONFIG_PATH)
    ap.add_argument("--bib", help="BibTeX file (overrides config)")
    ap.add_argument("--library", help="library root (overrides config)")
    ap.add_argument("--print-config", action="store_true", help="print an example config and exit")
    a = ap.parse_args()
    if a.print_config:
        print(configmod.EXAMPLE)
        return
    cfg = configmod.load(a.config)
    if a.library:
        cfg.library = a.library
    if a.bib:
        cfg.bibfile = os.path.abspath(os.path.expanduser(a.bib))
    BibApp(Core(cfg)).run()


if __name__ == "__main__":
    main()
