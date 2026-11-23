"""Find BibTeX entries online for documents that have none.

Per document:

* arXiv id (in the file name or the arXiv stamp on the first page): take the arXiv entry,
  but prefer the **published** version from MathSciNet when MathSciNet knows one
  (its arXiv match, or the same title);
* otherwise search MathSciNet (published papers and books) with author / title words from the
  file name, or from the first page of the PDF when the name says little; if that gives
  nothing convincing, search arXiv.

Candidates are scored against the file name *and* the first-page text (title, authors),
so cryptic names like ``0036613.pdf`` work too.  Results are cached on disk.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field

from rapidfuzz import fuzz

from . import latex
from .pdfs import DocFile
from .sources import Hit

CACHE_VERSION = 1
GOOD = 75          # minimum score for a proposal
STOP = set("a an the of and in on for to with by from at as is are its de la le der die und".split())


@dataclass
class Proposal:
    file: DocFile
    status: str = "pending"     # pending | add | existing | none | error
    hit: Hit | None = None
    score: float = 0.0
    note: str = ""
    entry_key: str = ""         # status 'existing': entry the file belongs to


# ------------------------------------------------------------------ pdf text
def first_page(path: str, timeout: float = 15) -> str:
    if not path.lower().endswith(".pdf"):
        return ""
    try:
        p = subprocess.run(["pdftotext", "-l", "1", "-q", "-enc", "UTF-8", path, "-"],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        return p.stdout[:6000]
    except (OSError, subprocess.TimeoutExpired):
        return ""


def arxiv_in_text(text: str) -> str:
    m = re.search(r"arXiv:\s*(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})", text[:3000])
    return m.group(1) if m else ""


def guess_title(text: str) -> str:
    """First one or two 'texty' lines of the first page (skipping stamps, headers, junk)."""
    lines = []
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln or "arxiv" in ln.lower() or re.search(r"@|https?://|journal|vol\.|volume|doi", ln, re.I):
            if lines:
                break
            continue
        words = re.findall(r"[A-Za-z]{2,}", ln)
        if len(words) < 2 or sum(map(len, words)) < 0.5 * len(ln):
            if lines:
                break
            continue
        lines.append(ln.rstrip("*†‡ "))
        if len(lines) == 2 or len(" ".join(lines).split()) > 12:
            break
    return " ".join(lines)


# ------------------------------------------------------------------- queries
def _sig_words(s: str, n: int) -> list[str]:
    ws = [w for w in re.findall(r"[A-Za-z]{3,}", latex.strip_accents(s)) if w.lower() not in STOP]
    return ws[:n]


def file_hints(d: DocFile, text: str) -> tuple[str, list[str]]:
    """(first author last name or '', title words) from the file name, else from the PDF text."""
    base = os.path.splitext(d.name)[0]
    au, title = "", ""
    if "--" in base:
        auth, title = base.split("--", 1)
        au = auth.split("-")[0]
    else:
        m = re.match(r"([A-Za-z]+)\d{4}\s*-\s*(.*)", base)       # Zotero style 'Name2026 - Title'
        if m:
            au, title = m.group(1), m.group(2)
        else:
            title = base
    words = _sig_words(title.replace("-", " ").replace("_", " "), 6)
    if len(words) < 2 and text:
        words = _sig_words(guess_title(text), 6)
    return latex.strip_accents(au), words


def query(au: str, words: list[str], source: str) -> str:
    n = 4 if source == "mr" else 5
    parts = ([f"au:{au}"] if au else []) + [f"ti:{w}" for w in words[:n]]
    return " ".join(parts)


# ------------------------------------------------------------------- scoring
def score(h: Hit, d: DocFile, text: str) -> float:
    if h.arxiv and d.arxiv and h.arxiv == d.arxiv:
        return 100.0
    names = [latex.normalize(latex.last_name(a)) for a in h.authors[:4]]
    title = latex.normalize(h.title)
    hs = " ".join(names) + " " + title
    s_file = 0.6 * fuzz.token_set_ratio(hs, d.norm) + 0.4 * fuzz.ratio(hs, d.norm)
    if names and names[0].split()[-1:] and names[0].split()[-1] not in d.norm.split():
        s_file *= 0.75
    s_text = 0.0
    if text and len(title) > 12:
        t = latex.normalize(text[:2500])
        s_text = fuzz.partial_ratio(title, t)
        if names and not any(n.split()[-1] in t for n in names if n.split()):
            s_text *= 0.8
    return max(s_file, s_text)


def same_paper(a: Hit, b: Hit) -> bool:
    if a.arxiv and b.arxiv and a.arxiv == b.arxiv:
        return True
    ta, tb = latex.normalize(a.title), latex.normalize(b.title)
    la = {latex.normalize(latex.last_name(x)) for x in a.authors}
    lb = {latex.normalize(latex.last_name(x)) for x in b.authors}
    return fuzz.ratio(ta, tb) >= 90 and bool(la & lb)


# --------------------------------------------------------------------- finder
class RateLimit:
    def __init__(self, interval: float):
        self.interval, self.last, self.lock = interval, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            delay = self.last + self.interval - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.last = time.monotonic()


@dataclass
class Finder:
    search_arxiv: object                 # q -> list[Hit]
    search_mr: object                    # q -> list[Hit]
    cache_path: str = ""
    arxiv_rate: RateLimit = field(default_factory=lambda: RateLimit(3.0))
    mr_rate: RateLimit = field(default_factory=lambda: RateLimit(1.0))
    read_text: object = first_page

    def __post_init__(self):
        self.cache = {}
        if self.cache_path and os.path.exists(self.cache_path):
            try:
                with open(self.cache_path) as f:
                    data = json.load(f)
                if data.get("version") == CACHE_VERSION:
                    self.cache = data.get("files", {})
            except (OSError, ValueError):
                self.cache = {}

    # -------------------------------------------------------------- cache
    def _cache_key(self, d: DocFile) -> str:
        try:
            st = os.stat(d.path)
            return f"{st.st_size}:{int(st.st_mtime)}"
        except OSError:
            return ""

    def cached(self, d: DocFile) -> Proposal | None:
        c = self.cache.get(d.rel)
        if not c or c.get("stamp") != self._cache_key(d):
            return None
        hit = Hit(**c["hit"]) if c.get("hit") else None
        return Proposal(d, c["status"], hit, c.get("score", 0.0), c.get("note", ""))

    def _store(self, p: Proposal):
        self.cache[p.file.rel] = {"stamp": self._cache_key(p.file), "status": p.status,
                                  "hit": asdict(p.hit) if p.hit else None,
                                  "score": p.score, "note": p.note}

    def save(self):
        if not self.cache_path:
            return
        os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
        tmp = self.cache_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"version": CACHE_VERSION, "files": self.cache}, f)
        os.replace(tmp, self.cache_path)

    # -------------------------------------------------------------- search
    def _ax(self, q: str) -> list[Hit]:
        self.arxiv_rate.wait()
        return list(self.search_arxiv(q))

    def _mr(self, q: str) -> list[Hit]:
        self.mr_rate.wait()
        return list(self.search_mr(q))

    def lookup(self, d: DocFile, refresh: bool = False) -> Proposal:
        if not refresh:
            c = self.cached(d)
            if c is not None:
                return c
        try:
            p = self._lookup(d)
        except Exception as ex:  # noqa: BLE001  (network errors are reported, not cached)
            return Proposal(d, "error", note=str(ex)[:200])
        self._store(p)
        return p

    def _lookup(self, d: DocFile) -> Proposal:
        text = self.read_text(d.path)
        aid = d.arxiv or arxiv_in_text(text)
        if aid:
            ax = [h for h in self._ax(aid) if h.arxiv == aid]
            if ax:
                a = ax[0]
                q = query(latex.strip_accents(latex.last_name(a.authors[0])) if a.authors else "",
                          _sig_words(a.title, 6), "mr")
                for h in self._mr(q):
                    if h.arxiv == aid or same_paper(h, a):
                        return Proposal(d, "add", h, 100.0, f"published version of arXiv:{aid}")
                return Proposal(d, "add", a, 100.0, f"arXiv:{aid} (no published version on MathSciNet)")
        au, words = file_hints(d, text)
        if not words:
            return Proposal(d, "none", note="no title words in the file name or first page")
        best: tuple[float, Hit | None] = (0.0, None)
        for h in self._mr(query(au, words, "mr")):
            s = score(h, d, text)
            if s > best[0]:
                best = (s, h)
        if best[0] >= GOOD:
            return Proposal(d, "add", best[1], best[0], "MathSciNet")
        for h in self._ax(query(au, words, "arxiv")):
            s = score(h, d, text)
            if s > best[0]:
                best = (s, h)
        if best[1] is not None and best[0] >= GOOD:
            return Proposal(d, "add", best[1], best[0], "arXiv" if best[1].source == "arxiv" else "MathSciNet")
        if best[1] is not None:
            return Proposal(d, "none", best[1], best[0], "best guess below threshold")
        return Proposal(d, "none", note="nothing found")
