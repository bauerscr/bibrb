from __future__ import annotations

from dataclasses import dataclass, field

USER_AGENT = "bibrb/0.1 (personal bibliography manager)"


@dataclass
class Hit:
    """A search result from an online source, with ready-to-insert BibTeX."""
    source: str
    key: str
    title: str
    authors: list[str]
    year: str
    venue: str = ""
    abstract: str = ""
    arxiv: str = ""
    doi: str = ""
    mrnumber: str = ""
    pdf_url: str = ""
    bibtex: str = ""
    extra: dict = field(default_factory=dict)
