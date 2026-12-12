"""Git (pull at start, commit + push, quit), export, MathSciNet access, new documents.

Part of the main screen (bibrb.app.Main), which inherits this class."""

from __future__ import annotations

import os
import threading

from rich.text import Text
from textual import work

from ..core import BusyError
from .dialogs import Choice
from .style import BLUE, MUTED, RED, YELLOW

POLL_SECONDS = 15                     # how often the library folders are looked at (new documents)


class SyncMixin:
    MSN_HELP = {
        "expired": ("MathSciNet does not accept the pairing any more (it expires after some months). "
                    "Searches fall back to MR Lookup (at most 3 hits). To renew it: connect to the VPN "
                    "(or sshuttle), quit bibrb and run  bibrb --mathscinet-login"),
        "none": ("No MathSciNet access from this network: searches fall back to MR Lookup (at most 3 "
                 "hits). Connect to the VPN (or sshuttle), or pair this computer once from there: "
                 "bibrb --mathscinet-login"),
    }

    def _poll_folders(self):
        self._poll_worker()

    @work(thread=True, exclusive=True, group="poll")
    def _poll_worker(self):
        snap = self.core.lib.snapshot()
        self.app.call_from_thread(self._folders_seen, snap)

    def _folders_seen(self, snap: dict[str, int]):
        """Compare with the last look: removed files leave the index at once; a new file is taken
        when its size did not change since the last look (not still being written)."""
        old = self._folder_snap
        self._folder_snap = snap
        if old is None:
            return
        known = self.core.lib.by_rel
        removed = [rel for rel in known if rel not in snap]
        new = [rel for rel, size in snap.items() if rel not in known]
        ready = [rel for rel in new if self._folder_candidates.get(rel) == snap[rel]]
        self._folder_candidates = {rel: snap[rel] for rel in new if rel not in ready}
        if not (removed or ready):
            return
        self.core.lib.update(*[self.core.lib.abspath(r) for r in removed + ready])
        try:
            self.core.refresh()
        except BusyError:
            pass
        self._file_cand_cache.clear()
        self.update_header()
        if self.mode in ("files", "library"):
            self.refresh_list(stay=True)
        if self.fulltext is not None and not self.fulltext.running:
            self._fulltext_worker()
        fresh = [r for r in ready if r not in self.core.linked]
        if fresh:
            self.new_docs = [r for r in self.new_docs if r in self.core.lib.by_rel and r not in self.core.linked]
            self.new_docs += [r for r in fresh if r not in self.new_docs]
            names = ", ".join(os.path.basename(r) for r in fresh[:3]) + (f" +{len(fresh) - 3}" if len(fresh) > 3 else "")
            self.notify(f"{names}\n^n looks {'it' if len(self.new_docs) == 1 else 'them'} up "
                        f"({len(self.new_docs)} new)", title="new document" + ("s" if len(fresh) > 1 else ""),
                        timeout=15)

    def action_new_documents(self):
        """^n: look up the new documents noticed in the library (then forget them)."""
        docs = [self.core.lib.by_rel[r] for r in self.new_docs if r in self.core.lib.by_rel]
        self.new_docs = []
        if not docs:
            self.notify("no new documents (bibrb looks at the library folders every "
                        f"{POLL_SECONDS} s)", timeout=3)
            return
        self.modes["find"].start_files(docs)

    @work(thread=True, group="msn-probe")
    def _msn_probe_worker(self):
        self.core.msn.check_access()

    def _msn_access_from_thread(self, old: str, new: str):
        if threading.current_thread() is threading.main_thread():
            self._msn_access_changed(old, new)
        else:
            self.app.call_from_thread(self._msn_access_changed, old, new)

    def _msn_access_changed(self, old: str, new: str):
        self.update_header()
        if new in self.MSN_HELP:
            self.notify(self.MSN_HELP[new], title="MathSciNet", severity="warning", timeout=20)
        elif new == "ok" and old in self.MSN_HELP:
            self.notify("MathSciNet access is back: full searches again", title="MathSciNet", timeout=5)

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
