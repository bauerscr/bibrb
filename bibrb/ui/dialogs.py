"""Modal dialogs: numbered choices, a filterable picker, and the help screen."""

from __future__ import annotations

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from ..widgets import VList
from .commands import CHECK_MODE, CHECKS, COMMANDS, GROUPS
from .style import CORAL, MUTED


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

    def __init__(self, title: str, subtitle, initial, filter_fn, render_fn, open_fn=None, start_fn=None,
                 hint: str = "⏎ choose · ^o open · esc cancel"):
        super().__init__()
        self.title_, self.subtitle = title, subtitle
        self.initial, self.filter_fn, self.render_fn, self.open_fn = initial, filter_fn, render_fn, open_fn
        self.start_fn = start_fn            # items -> index of the row the cursor starts on
        self.hint = hint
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
            yield Static(Text(self.hint, style=MUTED), id="dlg-hint")

    def on_mount(self):
        self.show(self.initial)
        self.query_one(Input).focus()

    def show(self, items):
        self.items = list(items)
        self.query_one(VList).set_items(self.items, self.start_fn(self.items) if self.start_fn else 0)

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
                     ("↑ ↓ PgUp PgDn", "move the selection"),
                     ("⏎", "act on the selected row: library: open the PDF (or link one); arXiv / MathSciNet: "
                           "search, then add; in the other lists see the line under the prompt"),
                     ("^o", "open the document (online hits and some lists: the arXiv / MathSciNet page)"),
                     ("^l", "link a document to the selected entry"),
                     ("^e", "edit the entry in $EDITOR"),
                     ("^y", "copy the citation key (with entries marked: all their keys)"),
                     ("^g", "groups of the selected entry (or of all marked)"),
                     ("^d", "download the PDF of the selected entry (or of all marked; DOI, else arXiv)"),
                     ("^p", "arXiv preprint: look for the published version (MathSciNet)"),
                     ("^t  shift+↑↓", "mark entries to act on them together; esc unmarks"),
                     ("del", "delete what the selected row stands for (asks): the entry (its PDF can go to the "
                             "trash), all marked entries, or an unlinked document"),
                     ("^n", "look up the new documents bibrb noticed in the library folders"),
                     ("^s", "review lists: skip the selected row"),
                     ("^z", "undo the last change to papers.bib (asks)"),
                     ("^r", "reload papers.bib and rescan the folders"),
                     ("tab", "complete a /command and its arguments"),
                     ("esc", "clear the prompt · back to the list you came from · back to the library · unmark"),
                     ("^c", "clear the prompt · twice: quit"),
                     ("?", "this help")]:
            t.append(f"  {k:<15}", style="bold")
            t.append(d + "\n")
        t.append("\nFilters\n", style=f"bold {CORAL}")
        t.append("  +pdf  has a file    -pdf  no file    !pdf  file missing on disk\n")
        t.append("  /filter au:Bauerschmidt au:Bodineau y:2020-2024 j:Comm. Math. Phys. g:RG\n")
        t.append("      authors must all match · y:2020, 2020-, -1990 · several j: are OR-ed · tab completes\n",
                 style=MUTED)
        t.append("  /sort author | author desc | year | year desc | default\n")
        shown = [c for c in COMMANDS if not c.modes]
        nw = max(len(c.name) for c in shown + CHECKS) + 2
        aw = max(len(c.args) for c in shown + CHECKS) + 2
        for g in GROUPS:
            t.append(f"\nCommands: {g}\n", style=f"bold {CORAL}")
            for c in shown:
                if c.group == g:
                    t.append(f"  /{c.name:<{nw + 6}}", style="bold")
                    t.append(f"{c.args:<{aw}}", style=MUTED)
                    t.append(f"{c.key:<4}", style=f"bold {CORAL}")
                    t.append(c.help + "\n")
        t.append("\nChecks", style=f"bold {CORAL}")
        t.append("   /check alone: overview with counts; the names also work alone (/unlinked)\n", style=MUTED)
        for c in CHECKS:
            t.append(f"  /check {c.name:<{nw}}", style="bold")
            t.append(f"{c.args:<{aw}}", style=MUTED)
            t.append("    " + c.help + "\n")
            for sub in COMMANDS:
                if CHECK_MODE.get(c.name) in sub.modes:
                    t.append(f"        in this list: /{sub.name} {sub.args}  {sub.help}\n", style=MUTED)
        with Vertical(id="dialog", classes="wide"):
            with VerticalScroll(id="dlg-body"):
                yield Static(t)
            yield Static(Text("esc close", style=MUTED), id="dlg-hint")
