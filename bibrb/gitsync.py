"""Optional Git integration for the bib file (commit / push).

Only the bib file (and export files inside the same repository) are committed:
``git commit -- <paths>`` leaves anything else that is staged untouched.
Network operations never prompt: without a usable SSH agent / credential helper,
push fails with a message instead of hanging the UI.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes", "LC_ALL": "C"}


@dataclass
class GitResult:
    ok: bool
    message: str


class GitRepo:
    def __init__(self, top: str):
        self.top = top

    @classmethod
    def for_file(cls, path: str) -> "GitRepo | None":
        d = os.path.dirname(os.path.abspath(path))
        try:
            p = subprocess.run(["git", "-C", d, "rev-parse", "--show-toplevel"],
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return cls(p.stdout.strip()) if p.returncode == 0 else None

    def git(self, *args: str, timeout: float = 60) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", self.top, *args], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True,
                              timeout=timeout, env={**os.environ, **_ENV})

    def inside(self, path: str) -> bool:
        p = os.path.realpath(path)
        return p == self.top or p.startswith(os.path.realpath(self.top) + os.sep)

    def dirty(self, paths: list[str]) -> list[str]:
        """Paths (of those given, inside the repo) with uncommitted changes or untracked."""
        paths = [p for p in paths if self.inside(p) and os.path.exists(p)]
        if not paths:
            return []
        p = self.git("status", "--porcelain", "--untracked-files=all", "--", *paths, timeout=15)
        if p.returncode != 0:
            return []
        out = []
        for line in p.stdout.splitlines():
            rel = line[3:].strip().strip('"')
            out.append(os.path.join(self.top, rel))
        return out

    def branch_info(self) -> str:
        p = self.git("status", "-sb", timeout=15)
        return p.stdout.splitlines()[0][3:] if p.returncode == 0 and p.stdout else ""

    def commit(self, paths: list[str], message: str) -> GitResult:
        paths = self.dirty(paths)
        if not paths:
            return GitResult(True, "nothing to commit")
        p = self.git("add", "--", *paths)
        if p.returncode != 0:
            return GitResult(False, (p.stderr or p.stdout).strip())
        p = self.git("commit", "-m", message, "--", *paths)
        if p.returncode != 0:
            return GitResult(False, (p.stderr or p.stdout).strip())
        first = p.stdout.strip().splitlines()[0] if p.stdout.strip() else "committed"
        return GitResult(True, first)

    def push(self) -> GitResult:
        """Push; if the remote is ahead (another machine pushed meanwhile), rebase onto it and
        push again.  On a real conflict the rebase is aborted and nothing is lost."""
        p = self.git("push", timeout=90)
        if p.returncode == 0:
            return GitResult(True, self._last_line(p, "pushed"))
        msg = (p.stderr or p.stdout).strip()
        if "no upstream" in msg:
            return GitResult(False, "no upstream branch configured (run once: git push -u origin <branch>)")
        if not any(s in msg for s in ("non-fast-forward", "fetch first", "rejected")):
            return GitResult(False, msg)
        if self.rebase_in_progress():
            return GitResult(False, f"a rebase is in progress in {self.top}: finish or abort it first, then push")
        r = self.git("pull", "--rebase", "--autostash", timeout=120)
        if r.returncode != 0:
            if self.rebase_in_progress():          # only the rebase this pull started
                self.git("rebase", "--abort")
            return GitResult(False, "remote has changes that conflict with yours; nothing was lost, "
                                    "resolve with `git pull --rebase` in " + self.top + "\n"
                                    + (r.stderr or r.stdout).strip()[-400:])
        p = self.git("push", timeout=90)
        if p.returncode != 0:
            return GitResult(False, (p.stderr or p.stdout).strip())
        return GitResult(True, "rebased onto remote changes, " + self._last_line(p, "pushed"))

    def behind(self) -> int | None:
        """Fetch, then count commits on the upstream branch that are not here (None: unknown)."""
        if self.git("fetch", "--quiet", timeout=30).returncode != 0:
            return None
        p = self.git("rev-list", "--count", "HEAD..@{u}", timeout=15)
        return int(p.stdout.strip()) if p.returncode == 0 and p.stdout.strip().isdigit() else None

    def pull(self) -> GitResult:
        if self.rebase_in_progress():
            return GitResult(False, f"a rebase is in progress in {self.top}: finish or abort it first")
        p = self.git("pull", "--rebase", "--autostash", timeout=120)
        if p.returncode != 0:
            if self.rebase_in_progress():          # only the rebase this pull started
                self.git("rebase", "--abort")
            return GitResult(False, (p.stderr or p.stdout).strip()[-400:])
        return GitResult(True, self._last_line(p, "pulled"))

    def rebase_in_progress(self) -> bool:
        for name in ("rebase-merge", "rebase-apply"):
            p = self.git("rev-parse", "--git-path", name, timeout=15)
            path = p.stdout.strip()
            if p.returncode == 0 and path:
                if not os.path.isabs(path):
                    path = os.path.join(self.top, path)
                if os.path.exists(path):
                    return True
        return False

    @staticmethod
    def _last_line(p, default: str) -> str:
        out = (p.stderr or p.stdout).strip()
        return out.splitlines()[-1] if out else default


def summarize(log: list[tuple[str, str]], bibname: str) -> str:
    """Commit message from the session log [(action, detail)]."""
    if not log:
        return f"Update {bibname}"
    groups: dict[str, list[str]] = {}
    for action, detail in log:
        groups.setdefault(action, []).append(detail)
    parts = []
    for action, items in groups.items():
        uniq = list(dict.fromkeys(items))
        if action == "uniformize":
            parts.append(f"uniformize journal names ({', '.join(uniq[:3])}{', …' if len(uniq) > 3 else ''})")
        elif len(uniq) <= 4:
            parts.append(f"{action} {', '.join(uniq)}")
        else:
            parts.append(f"{action} {len(uniq)} entries")
    subject = "bibrb: " + "; ".join(parts)
    if len(subject) > 72:
        subject = "bibrb: " + "; ".join(f"{a} {len(set(i))}" for a, i in groups.items())
    body = "\n".join(f"- {a} {d}" for a, d in log)
    return subject + "\n\n" + body
