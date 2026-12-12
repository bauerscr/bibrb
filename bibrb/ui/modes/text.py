"""The /text list (see base.py for the interface): full-text search in all PDFs of the library.

Typing in the prompt searches again (every word must occur; "a phrase" in quotes).  Rows are the
documents, shown as their entry when one links them, with the pages where the words are; the
preview shows the passages, extracted from that one PDF in the background.  ⏎ opens the PDF at the
page (asking which one when there are several)."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field

from rich.console import Group
from rich.text import Text

from ... import latex
from ...fulltext import extract, passages
from ..dialogs import Choice
from ..style import BLUE, CORAL, MUTED, YELLOW, _ellip
from .base import Mode, background


@dataclass
class TextHit:
    rel: str
    path: str
    keys: list[str] = field(default_factory=list)     # entries linking the document
    pages: list[int] = field(default_factory=list)    # where the words are
    together: bool = True                             # all words on one of these pages


def pages_text(pages: list[int], n: int = 6) -> str:
    s = ", ".join(str(p) for p in pages[:n])
    return ("p. " if len(pages) == 1 else "pp. ") + s + (f" +{len(pages) - n}" if len(pages) > n else "")


class TextMode(Mode):
    name = "text"
    label = "full text"
    placeholder = 'Search the text of all PDFs — every word must occur, "a phrase" in quotes'
    hints = "⏎ open the PDF at the page · ^o open it · ^l link an unlinked one · ^e ^g ^y as in the library · esc back"
    item_types = (TextHit,)
    remember_input = True

    def __init__(self, main):
        super().__init__(main)
        self._texts: OrderedDict[str, str] = OrderedDict()   # rel -> text (the last few PDFs)
        self._passages: dict[tuple[str, str], list] = {}

    @property
    def index(self):
        return self.main.fulltext

    def items(self, q):
        if self.index is None or not q.strip():
            return [], 0
        linked: dict[str, list[str]] = {}
        for e, d in self.core.linked_documents():
            linked.setdefault(d.rel, []).append(e.key)
        rows = []
        for h in self.index.search(q):
            d = self.core.lib.by_rel.get(h.rel)
            if d is not None:
                rows.append(TextHit(h.rel, d.path, linked.get(h.rel, []), h.pages, h.together))
        return rows, len(rows)

    def empty_text(self):
        if self.index is None:
            return "full-text search is switched off (fulltext = false in the config)"
        busy = ""
        if self.index.running:
            done, total = self.index.progress
            busy = f"  (indexing the PDFs: {done}/{total}; only those are searched yet)"
        if not self.main.input.value.strip():
            return "type words to search the text of all PDFs" + busy
        return "no document contains all the words" + busy

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
        e = self.core.bib.by_key.get(x.keys[0]) if x.keys else None
        t.append(f"{_ellip(pages_text(x.pages, 3), 16):<16} ", style=CORAL if x.together else MUTED)
        if e is None:
            t.append("⇣ ", style=YELLOW)
            t.append(x.rel, style=MUTED)
            t.append("   (no entry)", style=MUTED)
            return t
        t.append(f"{_ellip(latex.short_authors(e.last_names), 24):<24} ", style=BLUE)
        t.append(f"{e.year or '':>4}  ", style=MUTED)
        t.append(latex.to_text(e.title))
        return t

    def preview(self, x):
        q = self.main.input.value.strip()
        head = Text()
        head.append(pages_text(x.pages, 40) + "\n", style=f"bold {CORAL}")
        if not x.together:
            head.append("(the words are in this document, but on no single page together: "
                        "the pages with the first word)\n", style=MUTED)
        head.append("\n")
        found = self._passages.get((x.rel, q))
        if found is None:
            head.append("finding the passages…\n", style=MUTED)
            self._find(x.rel, x.path, q, tuple(x.pages))
        elif not found:
            head.append("(the words are on these pages, but not close together)\n\n", style=MUTED)
        for p in found or []:
            head.append(f"p. {p.page}  ", style=f"bold {CORAL}")
            line = Text("…" + p.text + "…\n\n")
            for a, b in p.spans:
                line.stylize(f"bold {CORAL}", a + 1, b + 1)
            head.append_text(line)
        head.append(x.rel + "\n\n", style=YELLOW)
        e = self.core.bib.by_key.get(x.keys[0]) if x.keys else None
        if e is not None:
            return Group(head, self.main.preview_entry(e))
        head.append("No entry links this document: ^l links it to one.", style=MUTED)
        return head

    def primary(self, x):
        """Open at the page; with several pages, choose (with the passages when known)."""
        if len(x.pages) <= 1:
            self.main.open_at_page(x.path, x.pages[0] if x.pages else 1)
            return
        q = self.main.input.value.strip()
        by_page = {p.page: p.text for p in self._passages.get((x.rel, q)) or []}
        choices = [(f"p. {p:<5} " + (_ellip(by_page[p], 90) if p in by_page else ""), p) for p in x.pages[:20]]
        choices.append(("Cancel", None))
        self.main.app.push_screen(Choice("Open at which page?", Text(x.rel, style=YELLOW), choices),
                                  lambda p: p and self.main.open_at_page(x.path, p))

    def open(self, x):
        self.main.open_external(self.core.cfg.viewer, x.path)
        return True

    @background(exclusive=True, group="passage")
    def _find(self, rel: str, path: str, q: str, pages: tuple[int, ...] = ()):
        text = self._texts.get(rel)
        if text is None:
            text = extract(path)
            self._texts[rel] = text
            while len(self._texts) > 8:
                self._texts.popitem(last=False)
        ps = passages(text, q, pages=set(pages[:20]) or None, n=6)
        self.main.app.call_from_thread(self._found, rel, q, ps)

    def _found(self, rel, q, ps):
        self._passages[(rel, q)] = ps
        x = self.main.selected()
        if self.main.mode == self.name and isinstance(x, TextHit) and x.rel == rel \
                and self.main.input.value.strip() == q:
            self.main.update_preview()
