"""Find the published version (MathSciNet) of arXiv preprints in the library.

A MathSciNet hit counts as the published version of a preprint if
* MathSciNet's own arXiv match is the preprint's arXiv id ("arXiv id", certain), or
* the title is ≥ 90 % similar with a common author ("title", probable),
and never if MathSciNet links the hit to a *different* arXiv id.
"""

from __future__ import annotations

from dataclasses import dataclass

from .bibfile import Entry
from .lookup import same_paper
from .sources import Hit, friendly_error


@dataclass
class PublishProposal:
    key: str
    status: str = "pending"      # pending | found | exists | none | error
    hit: Hit | None = None
    how: str = ""                # "arXiv id" | "title"
    note: str = ""

    @property
    def certain(self) -> bool:
        return self.how == "arXiv id"


def candidates(entries: list[Entry]) -> list[Entry]:
    """arXiv preprints: entries with an arXiv id and no MR number."""
    return [e for e in entries if e.arxiv_id and not e.mrnumber]


def as_hit(e: Entry) -> Hit:
    return Hit("bib", e.key, e.title, e.authors, e.year, arxiv=e.arxiv_id)


def find_published(e: Entry, query: str, msn_search) -> tuple[Hit | None, str]:
    hits = list(msn_search(query))
    for h in hits:
        if h.arxiv and h.arxiv == e.arxiv_id:
            return h, "arXiv id"
    me = as_hit(e)
    for h in hits:
        if h.arxiv and h.arxiv != e.arxiv_id:
            continue                         # MathSciNet says: a different preprint
        if same_paper(h, me):
            return h, "title"
    return None, ""


def lookup(e: Entry, query: str, msn_search, by_key: dict) -> PublishProposal:
    try:
        h, how = find_published(e, query, msn_search)
    except Exception as ex:  # noqa: BLE001
        return PublishProposal(e.key, "error", note=friendly_error(ex, "MathSciNet")[:150])
    if h is None:
        return PublishProposal(e.key, "none", note="no published version on MathSciNet (yet)")
    status = "exists" if h.key in by_key else "found"
    return PublishProposal(e.key, status, h, how)
