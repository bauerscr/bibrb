"""Find missing arXiv ids (eprint fields) for entries.

1. MR entries: MathSciNet knows the arXiv version of a publication (``pubMatchesArxiv``);
   it is asked in batches (``mr:(1 OR 2 OR ...)``), 100 entries per request.
2. Other entries, and MR entries MathSciNet has no match for (from 1991 on, when arXiv
   started): arXiv title/author search; a hit counts only if it is the same paper
   (title ≥ 90% similar and a common author).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass

from . import latex
from .bibfile import Entry
from .lookup import RateLimit, _sig_words, query, same_paper
from .sources import Hit, friendly_error
from .sources.mathscinet import SEARCH

ARXIV_START = 1991


@dataclass
class EprintProposal:
    key: str
    status: str = "pending"      # pending | found | none | error
    arxiv: str = ""
    source: str = ""             # MathSciNet | arXiv search
    arxiv_title: str = ""
    primaryclass: str = ""
    note: str = ""


def candidates(entries: list[Entry]) -> list[Entry]:
    return [e for e in entries if not e.arxiv_id and e.title]


def msn_matches(msn, mrnumbers: list[str], batch: int = 100) -> dict[str, str] | None:
    """{mrnumber: arxiv id} via MathSciNet search; None if MathSciNet is not accessible."""
    out: dict[str, str] = {}
    for i in range(0, len(mrnumbers), batch):
        chunk = mrnumbers[i:i + batch]
        r = msn.s.get(SEARCH, params={"query": "mr:(" + " OR ".join(chunk) + ")", "currentPage": 1,
                                      "pageSize": len(chunk)}, timeout=60, allow_redirects=False)
        if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
            return None if i == 0 else out
        for x in r.json().get("results") or []:
            m = ((x.get("details") or {}).get("pubMatchesArxiv") or [])
            a = (x.get("arxiv") or {}).get("arxivId") or (m[0] if m else "")
            if a:
                out[str(x.get("mrnumber"))] = re.sub(r"v\d+$", "", a)
    return out


def worth_arxiv_search(e: Entry) -> bool:
    m = re.search(r"\d{4}", e.year)
    return not m or int(m.group(0)) >= ARXIV_START


def arxiv_match(e: Entry, search) -> Hit | None:
    me = Hit("bib", e.key, e.title, e.authors, e.year)
    au = latex.strip_accents(e.last_names[0]).split()[-1] if e.last_names else ""
    words = _sig_words(e.title, 6)
    if not words:
        return None
    for h in search(query(au, words, "arxiv")):
        if same_paper(h, me):
            return h
    return None


class EprintCache:
    """Remembers arXiv-search results (by key and title), so a re-run is fast."""

    def __init__(self, path: str):
        self.path, self.data = path, {}
        try:
            with open(path) as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            self.data = {}

    def _k(self, e: Entry) -> str:
        return e.key + "|" + latex.normalize(e.title)[:80]

    def get(self, e: Entry) -> EprintProposal | None:
        d = self.data.get(self._k(e))
        return EprintProposal(**d) if d else None

    def put(self, e: Entry, p: EprintProposal):
        if p.status in ("found", "none"):
            self.data[self._k(e)] = asdict(p)

    def save(self):
        if not self.path:
            return
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path + ".tmp", "w") as f:
            json.dump(self.data, f)
        os.replace(self.path + ".tmp", self.path)


def search_one(e: Entry, search, rate: RateLimit) -> EprintProposal:
    rate.wait()
    try:
        h = arxiv_match(e, search)
    except Exception as ex:  # noqa: BLE001
        return EprintProposal(e.key, "error", note=friendly_error(ex, "arXiv")[:150])
    if h is None:
        return EprintProposal(e.key, "none", note="no matching arXiv paper")
    return EprintProposal(e.key, "found", h.arxiv, "arXiv search", h.title, h.extra.get("primaryclass", ""))
