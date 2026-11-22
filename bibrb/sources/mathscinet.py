"""MathSciNet search.

* Full search uses the MathSciNet API.  It needs a subscription: works from a
  subscribing institution's network, or with a session cookie copied from a
  logged-in browser (see config ``mathscinet_cookie``).
* Without access we fall back to the free *MR Lookup* service (max 3 hits,
  fielded search: author / title / journal / year).
* BibTeX for known MR numbers is fetched from the export endpoint, which is
  freely accessible.
"""

from __future__ import annotations

import html
import re

import requests

from .. import latex
from ..bibfile import normalize_entry, parse_entry
from . import Hit, USER_AGENT

BASE = "https://mathscinet.ams.org"
SEARCH = BASE + "/mathscinet/api/publications/search"
FORMAT = BASE + "/mathscinet/api/publications/format"
MRLOOKUP = BASE + "/mrlookup"

MR_ID = re.compile(r"^(?:MR)?\s*(\d{5,8})$", re.I)


class MathSciNet:
    def __init__(self, cookie: str = "", timeout: float = 25):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        if cookie:
            self.s.headers["Cookie"] = cookie
        self.timeout = timeout
        self.last_mode = ""

    # ---------------------------------------------------------------- api
    def search(self, q: str, limit: int = 30) -> list[Hit]:
        q = q.strip()
        toks = q.replace(",", " ").split()
        if toks and all(MR_ID.match(t) for t in toks):
            self.last_mode = "MR number"
            return self.fetch([MR_ID.match(t).group(1) for t in toks])
        ids = self._api_search(q, limit)
        if ids is not None:
            self.last_mode = "MathSciNet"
            return self.fetch(ids)
        self.last_mode = "MR Lookup (no MathSciNet login: max 3 hits)"
        return self._mrlookup(q)

    def _api_search(self, q: str, limit: int) -> list[str] | None:
        try:
            r = self.s.get(SEARCH, params={"query": q, "currentPage": 1, "pageSize": limit},
                           timeout=self.timeout, allow_redirects=False)
        except requests.RequestException:
            return None
        if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
            return None
        try:
            data = r.json()
        except ValueError:
            return None
        ids: list[str] = []
        _collect_ids(data, ids)
        return list(dict.fromkeys(ids))[:limit]

    def fetch(self, mr_ids: list[str]) -> list[Hit]:
        if not mr_ids:
            return []
        r = self.s.get(FORMAT, params={"formats": "bib", "ids": ",".join(mr_ids)}, timeout=self.timeout)
        r.raise_for_status()
        by_id = {str(x.get("paperId")): x.get("bib", "") for x in r.json()}
        return [h for h in (hit_from_bibtex(by_id.get(str(int(i)), "")) for i in mr_ids) if h]

    # ----------------------------------------------------------- mrlookup
    def _mrlookup(self, q: str) -> list[Hit]:
        params = parse_lookup_query(q)
        hits = self._mrlookup_get(params)
        if not hits and "au" in params and params.get("_guess"):
            # guess was wrong: try everything as title words
            hits = self._mrlookup_get({"ti": q})
        return hits

    def _mrlookup_get(self, params: dict) -> list[Hit]:
        p = {k: v for k, v in params.items() if not k.startswith("_")}
        p["format"] = "bibtex"
        r = self.s.get(MRLOOKUP, params=p, timeout=self.timeout)
        r.raise_for_status()
        out = []
        for block in re.findall(r"<pre>(.*?)</pre>", r.text, re.S):
            h = hit_from_bibtex(html.unescape(block))
            if h:
                out.append(h)
        return out


def parse_lookup_query(q: str) -> dict:
    """'au:Bauerschmidt ti:kawasaki y:2025'  or  'bauerschmidt kawasaki dynamics'."""
    params: dict = {}
    bare = []
    for tok in re.findall(r'\w+:"[^"]*"|\w+:\S+|\S+', q):
        m = re.match(r"(au|a|ti|t|j|jrnl|y|year):(.*)", tok, re.I)
        if m:
            k = {"a": "au", "t": "ti", "j": "jrnl", "year": "year", "y": "year"}.get(m.group(1).lower(), m.group(1).lower())
            params[k] = (params.get(k, "") + " " + m.group(2).strip('"')).strip()
        elif re.fullmatch(r"(19|20)\d\d", tok):
            params["year"] = tok
        else:
            bare.append(tok)
    if bare:
        if "au" not in params:
            params["au"] = bare[0]
            params["_guess"] = True
            bare = bare[1:]
        if bare:
            params["ti"] = (params.get("ti", "") + " " + " ".join(bare)).strip()
    return params


def _collect_ids(obj, out: list[str]):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.lower() in ("mrnumber", "paperid") and isinstance(v, (int, str)) and str(v).isdigit():
                out.append(str(v))
            else:
                _collect_ids(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect_ids(v, out)


def hit_from_bibtex(bib: str) -> Hit | None:
    bib = bib.strip()
    if not bib.startswith("@"):
        return None
    try:
        raw = normalize_entry(bib)
        e = parse_entry(raw)
    except Exception:
        return None
    mr = e.mrnumber
    return Hit(
        source="mathscinet",
        key=e.key,
        title=e.title,
        authors=e.authors,
        year=e.year,
        venue=" ".join(x for x in [e.venue, latex.to_text(e.get("volume")),
                                    f"({e.year})" if e.year else "", latex.to_text(e.get("pages"))] if x),
        doi=e.get("doi"),
        mrnumber=mr,
        arxiv=e.arxiv_id,
        bibtex=raw,
        extra={"mrclass": e.get("mrclass"), "type": e.type},
    )
