"""The git history of one entry: its versions in the commits of papers.bib.

All old versions of the file are read through one `git cat-file --batch` process, and only the
entry is cut out of each (no full parse), so even a few hundred commits take a moment only.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

from .bibfile import BibParseError, _match_brace, parse_entry


@dataclass
class Version:
    sha: str
    date: str
    subject: str
    raw: str | None             # the entry as of this commit (None: not in the file)
    change: str = ""            # what this commit did to it, e.g. "title, journal changed"


def find_entry(text: str, key: str) -> str | None:
    m = re.search(r"(?m)^[ \t]*@\w+\s*\{\s*" + re.escape(key) + r"\s*,", text)
    if not m:
        return None
    try:
        return text[m.start():_match_brace(text, text.index("{", m.start()))].strip()
    except (BibParseError, ValueError):
        return None


def _fields(raw: str) -> dict[str, str]:
    try:
        e = parse_entry(raw)
    except BibParseError:
        return {}
    return {k: f.value for k, f in e.fields.items()}


def describe(old: str | None, new: str | None) -> str:
    """What changed from `old` to `new` (entry texts; None = absent)."""
    if old is None and new is None:
        return ""
    if old is None:
        return "created"
    if new is None:
        return "deleted"
    a, b = _fields(old), _fields(new)
    added = [k for k in b if k not in a]
    removed = [k for k in a if k not in b]
    changed = [k for k in b if k in a and a[k] != b[k]]
    parts = ([", ".join(changed) + " changed"] if changed else []) + \
            ([", ".join(added) + " added"] if added else []) + \
            ([", ".join(removed) + " removed"] if removed else [])
    return "; ".join(parts) or "layout changed"


def versions(repo, path: str, key: str, limit: int = 500, progress=None) -> list[Version]:
    """The versions of entry `key`, newest first: one per commit that changed it (the oldest with
    the entry is "created"; a commit that removed it gives a version with raw None)."""
    rel = os.path.relpath(os.path.realpath(path), repo.top)
    log = repo.git("log", f"-n{limit}", "--format=%H%x09%ad%x09%s", "--date=short", "--", rel)
    commits = [line.split("\t", 2) for line in log.stdout.splitlines() if line.count("\t") >= 2]
    if not commits:
        return []
    p = subprocess.Popen(["git", "-C", repo.top, "cat-file", "--batch"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    states: list[tuple[list[str], str | None]] = []     # (commit, entry) newest first
    try:
        for i, c in enumerate(commits):
            p.stdin.write(f"{c[0]}:{rel}\n".encode())
            p.stdin.flush()
            header = p.stdout.readline().decode().split()
            if len(header) < 3 or header[1] != "blob":
                raw = None
            else:
                data = p.stdout.read(int(header[2]))
                p.stdout.read(1)                        # the newline after each object
                raw = find_entry(data.decode("utf-8", errors="surrogateescape"), key)
            states.append((c, raw))
            if progress and i % 20 == 19:
                progress(i + 1, len(commits))
    finally:
        p.stdin.close()
        p.wait(timeout=10)
    # runs of commits with the same text: the oldest commit of a run made that version
    out: list[Version] = []
    i = 0
    while i < len(states):
        j = i
        while j + 1 < len(states) and states[j + 1][1] == states[i][1]:
            j += 1
        (sha, date, subject), raw = states[j]
        older = states[j + 1][1] if j + 1 < len(states) else None
        if raw is not None or older is not None:
            out.append(Version(sha, date, subject, raw, describe(older, raw)))
        i = j + 1
    return out
