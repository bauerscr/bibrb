"""Index of document files on disk and fuzzy matching against bib entries."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from rapidfuzz import fuzz, process

from . import latex

DOC_EXT = (".pdf", ".djvu", ".ps", ".ps.gz", ".dvi", ".epub", ".djv")
STOP = set("a an the of and in on for to with by from at as is are its de la le der die und".split())


@dataclass
class DocFile:
    rel: str            # path relative to library root
    path: str           # absolute path
    folder: str         # 'papers', 'books', '' (inbox), ...
    norm: str           # normalised words for matching
    author_part: str    # normalised part before '--' (if the house convention is used)
    arxiv: str = ""
    normrel: str = ""   # normalised relative path, for filtering lists

    @property
    def name(self) -> str:
        return os.path.basename(self.rel)


def _norm_filename(rel: str) -> tuple[str, str]:
    base = os.path.basename(rel)
    for ext in sorted(DOC_EXT, key=len, reverse=True):
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    # in book sub-folders the folder name carries the information
    parent = os.path.basename(os.path.dirname(rel))
    if parent not in ("papers", "books", "", "RB"):
        base = parent + " " + base
    auth = base.split("--")[0] if "--" in base else ""
    s = re.sub(r"[-_.,()\[\]]+", " ", base)
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)  # CamelCase -> words
    s = re.sub(r"([A-Za-z])(\d)|(\d)([A-Za-z])", r"\1\3 \2\4", s)  # Name2026 -> Name 2026
    return latex.normalize(s), latex.normalize(re.sub(r"[-_]+", " ", auth))


def entry_match_string(e) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", latex.normalize(e.title)) if w not in STOP]
    names = " ".join(latex.normalize(n) for n in e.last_names[:4])
    return f"{names} {' '.join(words)}"


class Library:
    def __init__(self, root: str, folders: list[str], inbox: bool = True):
        self.root = os.path.expanduser(root)
        self.folders = folders
        self.inbox = inbox
        self.files: list[DocFile] = []
        self.by_rel: dict[str, DocFile] = {}

    def _walk(self):
        """(relative path, folder) of every document in the library folders (and the inbox)."""
        for folder in self.folders:
            top = os.path.join(self.root, folder)
            for dp, dn, fn in os.walk(top):
                dn[:] = [d for d in dn if not d.startswith(".")]
                for f in fn:
                    if f.lower().endswith(DOC_EXT) and not f.startswith("."):
                        yield os.path.relpath(os.path.join(dp, f), self.root), folder
        if self.inbox:
            for f in os.listdir(self.root):
                p = os.path.join(self.root, f)
                if os.path.isfile(p) and f.lower().endswith(DOC_EXT) and not f.startswith("."):
                    yield f, ""

    def scan(self):
        files = [self._make(rel, folder) for rel, folder in self._walk()]
        files.sort(key=lambda d: d.rel.lower())
        self.files = files
        self.by_rel = {d.rel: d for d in files}

    def _make(self, rel: str, folder: str) -> DocFile:
        norm, auth = _norm_filename(rel)
        m = latex.ARXIV_RE.search(os.path.basename(rel))
        return DocFile(rel, os.path.join(self.root, rel), folder, norm, auth, m.group(1) if m else "",
                       latex.normalize(rel))

    def snapshot(self) -> dict[str, int]:
        """Relative path -> size of every document now on disk (does not change the index)."""
        out = {}
        for rel, _ in self._walk():
            try:
                out[rel] = os.path.getsize(os.path.join(self.root, rel))
            except OSError:
                pass
        return out

    def update(self, *paths: str):
        """Bring single files up to date (added, moved or trashed) without rescanning everything."""
        changed = False
        for p in paths:
            rel = self.relpath(p)
            folder = self._folder_of(rel)
            name = os.path.basename(rel)
            exists = (folder is not None and os.path.isfile(self.abspath(rel))
                      and name.lower().endswith(DOC_EXT) and not name.startswith("."))
            if rel in self.by_rel and not exists:
                del self.by_rel[rel]
                changed = True
            elif exists:
                self.by_rel[rel] = self._make(rel, folder)
                changed = True
        if changed:
            self.files = sorted(self.by_rel.values(), key=lambda d: d.rel.lower())

    def _folder_of(self, rel: str) -> str | None:
        """'papers' etc. for files in a document folder, '' for loose files in the root, else None."""
        if rel.startswith(".."):
            return None
        parts = rel.split(os.sep)
        if len(parts) == 1:
            return "" if self.inbox else None
        return parts[0] if parts[0] in self.folders else None

    def relpath(self, p: str) -> str:
        p = os.path.expanduser(p)
        if os.path.isabs(p):
            try:
                return os.path.relpath(p, self.root)
            except ValueError:
                return p
        return os.path.normpath(p)

    def abspath(self, p: str) -> str:
        p = os.path.expanduser(p)
        return p if os.path.isabs(p) else os.path.join(self.root, p)

    # ------------------------------------------------------------ matching
    @staticmethod
    def score(e, d: DocFile, es: str | None = None) -> float:
        if e.arxiv_id and d.arxiv and e.arxiv_id == d.arxiv:
            return 100.0
        es = es if es is not None else entry_match_string(e)
        s = 0.6 * fuzz.token_set_ratio(es, d.norm) + 0.4 * fuzz.ratio(es, d.norm)
        if e.last_names:
            first = latex.normalize(e.last_names[0]).split()[-1:] or [""]
            if first[0] and first[0] not in d.norm.split():
                s *= 0.75
        return s

    def candidates(self, e, pool: list[DocFile] | None = None, limit: int = 12) -> list[tuple[DocFile, float]]:
        pool = self.files if pool is None else pool
        if not pool:
            return []
        es = entry_match_string(e)
        # cheap pre-filter, then the more careful score
        pre = process.extract(es, [d.norm for d in pool], scorer=fuzz.token_set_ratio,
                              limit=min(len(pool), 60))
        scored = [(pool[i], self.score(e, pool[i], es)) for _, _, i in pre]
        if e.arxiv_id:
            scored += [(d, 100.0) for d in pool if d.arxiv == e.arxiv_id]
        best: dict[str, tuple[DocFile, float]] = {}
        for d, s in scored:
            if d.rel not in best or best[d.rel][1] < s:
                best[d.rel] = (d, s)
        return sorted(best.values(), key=lambda x: -x[1])[:limit]

    def entry_candidates_for_file(self, d: DocFile, entries: list, limit: int = 12):
        if not entries:
            return []
        strings = [entry_match_string(e) for e in entries]
        pre = process.extract(d.norm, strings, scorer=fuzz.token_set_ratio, limit=min(len(entries), 60))
        scored = [(entries[i], self.score(entries[i], d, strings[i])) for _, _, i in pre]
        if d.arxiv:
            scored += [(e, 100.0) for e in entries if e.arxiv_id == d.arxiv]
        best = {}
        for e, s in scored:
            if e.key not in best or best[e.key][1] < s:
                best[e.key] = (e, s)
        return sorted(best.values(), key=lambda x: -x[1])[:limit]

    def auto_match(self, entries: list, files: list[DocFile], threshold: float = 80.0):
        """Greedy one-to-one assignment of unlinked entries to unlinked files."""
        pairs = []
        for e in entries:
            for d, s in self.candidates(e, files, limit=3):
                if s >= threshold:
                    pairs.append((s, e, d))
        pairs.sort(key=lambda x: -x[0])
        used_e, used_f, out = set(), set(), []
        for s, e, d in pairs:
            if e.key in used_e or d.rel in used_f:
                continue
            used_e.add(e.key)
            used_f.add(d.rel)
            out.append((e, d, s))
        return out
