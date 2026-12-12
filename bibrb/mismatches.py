"""Linked documents that seem to belong to a different paper.

The file name says little (many PDFs are called e.g. ``dgauss2-AOP.pdf``), so each linked PDF is
compared with the text of its first pages:

* the arXiv stamp in the margin of the PDF differs from the entry's arXiv id (strong), or
* neither the title nor most of the authors appear on the first pages (two for papers, eight for
  books, whose first pages are often the series' cover).

PDFs without usable text (scans, broken fonts, only a download watermark) cannot be checked.  For each mismatch the entry the PDF seems to be
instead is suggested when one fits clearly (same arXiv id, or almost all title words present).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from rapidfuzz import fuzz

from . import latex
# the stamp arXiv puts in the margin: "arXiv:1206.1449v3 [math.PR] 15 May 2014"
STAMP_RE = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})v\d+\s*\[[A-Za-z\-.]+\]")
# real running text has these; scans with broken fonts or a watermark only do not
COMMON = {"the", "and", "that", "this", "which", "we", "is", "are", "with", "be", "of", "in"}

TITLE_MIN = 60          # title similarity (partial ratio) below which the title counts as missing
AUTHORS_MAX = 0.5       # … and at most this fraction of the authors found
SUGGEST_MIN = 0.85      # fraction of an entry's title words on the page to suggest it
STOP = set("about after among and are as at between by for from into its of on onto the their this "
           "through to under upon via with without some new note".split())


@dataclass
class Mismatch:
    key: str
    rel: str                # the linked document (relative to the library)
    path: str
    reason: str             # "arxiv" or "content"
    detail: str             # what was found, for the list and the preview
    page: str = ""          # beginning of the PDF's text, for the preview
    suggestion: str = ""    # key of an entry the PDF seems to be instead
    status: str = "mismatch"

    @property
    def id(self) -> str:
        return f"{self.key}|{self.rel}"


def read_pages(path: str, pages: int = 2, timeout: float = 15) -> str:
    if not path.lower().endswith(".pdf"):
        return ""
    try:
        p = subprocess.run(["pdftotext", "-l", str(pages), "-q", "-enc", "UTF-8", path, "-"],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        return p.stdout[:40000]
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _base(arxiv: str) -> str:
    return re.sub(r"v\d+$", "", arxiv)


def title_words(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", latex.normalize(latex.to_text(title))) if w not in STOP}


class Checker:
    """Compares entries with the text of their PDFs; knows all entries for suggestions."""

    def __init__(self, entries):
        self.by_arxiv = {_base(e.arxiv_id): e.key for e in entries if e.arxiv_id}
        self.titles = [(e.key, w) for e in entries if len(w := title_words(e.title)) >= 4]

    @staticmethod
    def pages_for(e, rel: str) -> int:
        return 8 if e.type.lower() in ("book", "inbook", "proceedings") or rel.startswith("books/") else 2

    @staticmethod
    def readable(raw: str) -> bool:
        words = set(re.findall(r"[a-z]+", raw.lower()))
        return len(raw) >= 200 and len(COMMON & words) >= 6

    def check(self, e, rel: str, path: str, raw: str) -> Mismatch | None:
        """None if the document fits the entry (or has no usable text to compare)."""
        if not self.readable(raw):
            return None
        text = latex.normalize(raw)
        words = set(re.findall(r"[a-z0-9]+", text))
        stamp = STAMP_RE.search(raw)
        pdf_arxiv = stamp.group(1) if stamp else ""
        if pdf_arxiv and e.arxiv_id and _base(pdf_arxiv) != _base(e.arxiv_id):
            m = Mismatch(e.key, rel, path, "arxiv", f"the PDF is arXiv:{pdf_arxiv}, the entry arXiv:{e.arxiv_id}")
            m.suggestion = self.by_arxiv.get(_base(pdf_arxiv), "")
        else:
            title = latex.normalize(latex.to_text(e.title))
            ts = fuzz.partial_ratio(title[:100], text[:20000]) if len(title) >= 10 else 100.0
            names = [w for n in e.last_names[:6] if (w := re.findall(r"[a-z]+", latex.normalize(n)))]
            found = sum(1 for n in names if n[-1] in words) / len(names) if names else 0.0
            if ts >= TITLE_MIN or (names and found > AUTHORS_MAX):
                return None
            who = f"{sum(1 for n in names if n[-1] in words)} of {len(names)} authors" if names else "no authors to compare"
            m = Mismatch(e.key, rel, path, "content", f"title not found ({ts:.0f}%), {who} on the first pages")
            m.suggestion = self.suggest(words, exclude=e.key)
        m.page = "\n".join(line for line in raw.splitlines() if line.strip())[:900]
        return m

    def suggest(self, words: set[str], exclude: str) -> str:
        best, best_key, second = 0.0, "", 0.0
        for key, tw in self.titles:
            if key == exclude:
                continue
            f = len(tw & words) / len(tw)
            if f > best:
                best, best_key, second = f, key, best
            elif f > second:
                second = f
        return best_key if best >= SUGGEST_MIN and best - second >= 0.1 else ""


def check_all(entries, pairs, accepted=None, progress=None) -> tuple[list[Mismatch], int]:
    """Check (entry, document) pairs, reading the PDFs 8 at a time.  Returns (mismatches, number of
    PDFs without usable text).  progress(done, total, found) is called every 50 documents."""
    checker = Checker(entries)
    found, unreadable, n = [], 0, len(pairs)

    def read(pair):
        e, d = pair
        return read_pages(d.path, Checker.pages_for(e, d.rel))
    with ThreadPoolExecutor(8) as ex:
        for i, ((e, d), raw) in enumerate(zip(pairs, ex.map(read, pairs))):
            if not Checker.readable(raw):
                unreadable += d.path.lower().endswith(".pdf")
            else:
                m = checker.check(e, d.rel, d.path, raw)
                if m is not None and (accepted is None or m not in accepted):
                    found.append(m)
            if progress and i % 50 == 49:
                progress(i + 1, n, list(found))
    return found, unreadable


class Accepted:
    """Pairs (entry, document) marked "not a mismatch": not reported again."""

    def __init__(self, path: str):
        self.path = path
        try:
            with open(path) as f:
                self.ids = set(json.load(f))
        except (OSError, ValueError):
            self.ids = set()

    def add(self, m: Mismatch):
        self.ids.add(m.id)
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(sorted(self.ids), f, indent=0)
        os.replace(tmp, self.path)

    def __contains__(self, m: Mismatch) -> bool:
        return m.id in self.ids
