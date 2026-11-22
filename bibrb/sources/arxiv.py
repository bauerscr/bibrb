"""arXiv search via the public export API (Atom feed)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import requests

from .. import latex
from ..bibfile import format_entry
from . import Hit, USER_AGENT

API = "https://export.arxiv.org/api/query"
NS = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}

_FIELD_PREFIX = re.compile(r"^(au|ti|abs|cat|all|co|jr|id):", re.I)


def build_query(q: str) -> dict:
    q = q.strip()
    ids = latex.ARXIV_RE.findall(q)
    rest = latex.ARXIV_RE.sub("", q).strip(" ,;")
    if ids and not rest:
        return {"id_list": ",".join(ids)}
    terms = []
    for tok in re.findall(r'\w+:"[^"]*"|"[^"]*"|\S+', q):
        if _FIELD_PREFIX.match(tok):
            terms.append(tok)
        else:
            terms.append("all:" + tok)
    return {"search_query": " AND ".join(terms), "sortBy": "relevance"}


def search(q: str, max_results: int = 30, timeout: float = 20) -> list[Hit]:
    params = build_query(q)
    params["max_results"] = max_results
    r = requests.get(API, params=params, timeout=timeout, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    return parse_feed(r.text)


def parse_feed(xml: str) -> list[Hit]:
    root = ET.fromstring(xml)
    hits = []
    for ent in root.findall("a:entry", NS):
        idurl = ent.findtext("a:id", "", NS)
        m = re.search(r"abs/(.+?)(v\d+)?$", idurl)
        if not m:
            continue
        aid = m.group(1)
        title = re.sub(r"\s+", " ", ent.findtext("a:title", "", NS)).strip()
        authors = [re.sub(r"\s+", " ", a.findtext("a:name", "", NS)).strip()
                   for a in ent.findall("a:author", NS)]
        published = ent.findtext("a:published", "", NS)
        prim = ent.find("arxiv:primary_category", NS)
        hit = Hit(
            source="arxiv",
            key=aid,
            title=title,
            authors=[_last_first(a) for a in authors],
            year=published[:4],
            venue=ent.findtext("arxiv:journal_ref", "", NS).strip() or "arXiv:" + aid,
            abstract=re.sub(r"\s+", " ", ent.findtext("a:summary", "", NS)).strip(),
            arxiv=aid,
            doi=ent.findtext("arxiv:doi", "", NS).strip(),
            pdf_url=f"https://arxiv.org/pdf/{aid}",
            extra={"primaryclass": prim.get("term") if prim is not None else "",
                   "version": m.group(2) or ""},
        )
        hit.bibtex = to_bibtex(hit)
        hits.append(hit)
    return hits


def _last_first(name: str) -> str:
    toks = name.split()
    if len(toks) < 2:
        return name
    # suffixes such as Jr.
    suffix = ""
    if toks[-1].rstrip(".").lower() in ("jr", "sr", "ii", "iii", "iv"):
        suffix = ", " + toks.pop()
    i = len(toks) - 1
    while i > 1 and toks[i - 1][:1].islower():
        i -= 1
    return " ".join(toks[i:]) + suffix + ", " + " ".join(toks[:i])


def to_bibtex(h: Hit) -> str:
    fields = [
        ("author", " and ".join(latex.to_latex(a) for a in h.authors)),
        ("title", latex.protect_capitals(latex.to_latex(h.title))),
        ("year", h.year),
        ("eprint", h.arxiv),
        ("archiveprefix", "arXiv"),
        ("primaryclass", h.extra.get("primaryclass", "")),
        ("note", f"Preprint, arXiv:{h.arxiv}"),
    ]
    if h.doi:
        fields.append(("doi", h.doi))
    return format_entry("Misc", h.arxiv, fields)
