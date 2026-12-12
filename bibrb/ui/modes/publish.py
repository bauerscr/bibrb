"""The /check published list (^p) (see base.py for the interface)."""

from __future__ import annotations

from rich.console import Group
from rich.text import Text

from ... import publish as pub
from ...core import Core
from ...lookup import RateLimit
from ..dialogs import Choice
from ..style import BLUE, CORAL, GREEN, MUTED, RED, YELLOW, _ellip
from .base import ReviewMode, background


class PublishMode(ReviewMode):
    """/check published (^p): published versions (MathSciNet) of arXiv preprints."""
    name = "publish"
    label = "published"
    placeholder = "Filter entries"
    hints = "⏎ replace by published version · ^s skip · ^o MathSciNet page · /all replace all ✓ · esc stop/back"
    item_types = (pub.PublishProposal,)
    attr = "publish_props"
    order = {"found": 0, "exists": 1, "pending": 2, "error": 3, "none": 4}

    def sort_key(self, p):
        return (self.order[p.status], not p.certain)

    def render(self, x, width):
        t = Text(no_wrap=True, overflow="ellipsis")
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
        return t

    def preview(self, x):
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
            return Group(t, self.main.preview_hit(x.hit))
        t = Text({"pending": "looking…", "none": x.note, "error": "lookup failed: " + x.note}[x.status]
                 + "\n\n", style=MUTED)
        return Group(t, self.main.preview_entry(e)) if e else t

    def primary(self, x):
        if x.hit:
            self.confirm_publish(x)

    def open(self, x):
        if not x.hit:
            return False
        self.main.open_external(self.core.cfg.viewer,
                                f"https://mathscinet.ams.org/mathscinet/article?mr={x.hit.mrnumber}")
        return True

    def accept_all(self, arg):
        todo = [p for p in self.publish_props if p.hit and p.certain]
        if not todo:
            self.main.notify("no certain matches (✓ arXiv id) to replace; review ≈ title matches one by one",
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
        self.main.app.push_screen(Choice(f"Replace {len(todo)} preprints by their published versions?", body,
                                         [("Replace all", True), ("Cancel", False)], default=1),
                                  lambda ok: ok and self._apply_publish(todo))

    def __init__(self, main):
        super().__init__(main)
        self.publish_props: list = []

    def start_publish(self, arg: str = ""):
        pool = self.core.search(arg, limit=1_000_000)[0] if arg.strip() else self.core.entries
        entries = pub.candidates(pool)
        if not entries:
            self.main.notify("no arXiv preprints (entries with an arXiv id and no MR number)", timeout=3)
            return
        self.publish_props = [pub.PublishProposal(e.key) for e in entries]
        self.main._cancel["publish"].clear()
        self.main.set_mode("publish", "")
        self.main.busy_msg = f"Asking MathSciNet about {len(entries)} preprints…"
        self._publish_worker([e.key for e in entries])

    @background(exclusive=True, group="publish")
    def _publish_worker(self, keys: list[str]):
        rate = RateLimit(0)                 # MathSciNet's limit is enforced in MathSciNet.search
        by = self.core.bib.by_key
        for i, k in enumerate(keys):
            if self.main._cancel["publish"].is_set():
                break
            e = by.get(k)
            if e is None:
                continue
            rate.wait()
            p = pub.lookup(e, Core.query_for_entry(e, "mr"), self.core.msn.search, by)
            self.main.app.call_from_thread(self._published_found, p, f"Asking MathSciNet {i + 1}/{len(keys)}…")
        self.main.app.call_from_thread(self._publish_done)

    def _published_found(self, p, msg):
        idx = {q.key: i for i, q in enumerate(self.publish_props)}
        if p.key in idx:
            self.publish_props[idx[p.key]] = p
        if self.main.busy_msg:
            self.main.busy_msg = msg
        if self.main.mode == "publish" and not self.main.input.value.startswith("/"):
            self.main.refresh_list(stay=True)

    def _publish_done(self):
        self.main.busy_msg = ""
        found = [p for p in self.publish_props if p.hit]
        certain = sum(p.certain for p in found)
        note = self.core.msn.last_mode
        self.main.notify(f"{len(found)} published versions found ({certain} certain)"
                    + (f" · {note}" if note and note not in ("MathSciNet", "MR number") and "showing" not in note
                       else ""), title="published", timeout=8)

    @background(exclusive=True, group="publish")
    def _publish_one_worker(self, key: str):
        e = self.core.bib.by_key.get(key)
        p = pub.lookup(e, Core.query_for_entry(e, "mr"), self.core.msn.search, self.core.bib.by_key)
        self.main.app.call_from_thread(self._publish_one_done, p)

    def _publish_one_done(self, p):
        self.main.busy_msg = ""
        if p.hit:
            self.confirm_publish(p)
        else:
            note = self.core.msn.last_mode
            self.main.notify(p.note + (f"\n{note}" if note and note not in ("MathSciNet", "MR number") else ""),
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
        self.main.app.push_screen(Choice("Published version found", Group(head, self.main._bib_syntax(p.hit.bibtex)),
                                    [(what, True), ("Cancel", False)]),
                             lambda ok: ok and self._apply_publish([p]))

    def _apply_publish(self, props):
        self.main._bulk("Replacing preprints", props, lambda p: self.core.publish(p.key, p.hit),
                   self._published_applied)

    def _published_applied(self, results, errs):
        props = [p for p, _ in results] + [p for p, _ in errs]
        done = [(p.key, new) for p, new in results]
        errors = [f"{p.key}: {msg}" for p, msg in errs]
        keys = {p.key for p in props}
        self.publish_props = [p for p in self.publish_props if p.key not in keys]
        self.main._dup_cache.clear()
        self.main._cand_cache.clear()
        self.main.update_header()
        if done and self.main.mode == "library":
            self.main.refresh_list(keep=done[0][1])
        else:
            self.main.refresh_list(stay=True)
        msg = (f"{done[0][0]} → {done[0][1]}" if len(done) == 1 else f"replaced {len(done)} preprints")
        self.main.notify(msg + (f" · {len(errors)} failed: {errors[0]}" if errors else ""), title="papers.bib",
                    severity="warning" if errors else "information", timeout=6)
