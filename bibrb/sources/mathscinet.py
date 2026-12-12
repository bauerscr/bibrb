"""MathSciNet search.

* Full search uses the MathSciNet API.  Access is by IP address: it works from a
  subscribing institution's network, including via VPN / sshuttle.  Requests go over
  IPv4 by default, since such tunnels (sshuttle) usually carry only IPv4 and an IPv6
  connection would bypass them.  A logged-in browser session cookie can be given in
  config ``mathscinet_cookie``.
* Without access we fall back to the free *MR Lookup* service (max 3 hits,
  fielded search: author / title / journal / year).
* BibTeX for known MR numbers is fetched from the export endpoint, which is
  freely accessible.
"""

from __future__ import annotations

import html
import re

import requests
from requests.adapters import HTTPAdapter

from .. import latex
from ..bibfile import normalize_entry, parse_entry
from . import MATHSCINET_RATE, Hit, USER_AGENT

BASE = "https://mathscinet.ams.org"
SEARCH = BASE + "/mathscinet/api/publications/search"
FORMAT = BASE + "/mathscinet/api/publications/format"
MRLOOKUP = BASE + "/mrlookup"

MR_ID = re.compile(r"^(?:MR)?\s*(\d{5,8})$", re.I)


class _IPv4Adapter(HTTPAdapter):
    """Bind to an IPv4 source address, so connections use IPv4 (IPv6 addresses fail and are skipped)."""

    def init_poolmanager(self, *args, **kwargs):
        kwargs["source_address"] = ("0.0.0.0", 0)
        super().init_poolmanager(*args, **kwargs)


class MathSciNet:
    def __init__(self, cookie: str = "", timeout: float = 25, ipv4: bool = True):
        self.s = requests.Session()
        if ipv4:
            self.s.mount(BASE, _IPv4Adapter())
        self.s.headers["User-Agent"] = USER_AGENT
        if cookie:
            self.s.headers["Cookie"] = cookie
        self.timeout = timeout
        self.last_mode = ""
        self.last_total = 0
        # "" (not known yet), "ok" (full search), "expired" (the pairing cookie is refused),
        # "none" (no access from this network, no pairing), "offline" (no connection)
        self.access = ""
        self.on_access_change = None        # callback(old, new), called from the searching thread

    def _set_access(self, a: str):
        if a != self.access:
            old, self.access = self.access, a
            if self.on_access_change:
                self.on_access_change(old, a)

    def _no_access(self) -> str:
        return "expired" if "Cookie" in self.s.headers else "none"

    def check_access(self) -> str:
        """Find out whether the full search works (one small request). Returns the new state."""
        MATHSCINET_RATE.wait()
        try:
            ok = self._api_search("ti:Brownian", 1) is not None
        except (requests.ConnectionError, requests.Timeout):
            self._set_access("offline")
            return self.access
        self._set_access("ok" if ok else self._no_access())
        return self.access

    # ---------------------------------------------------------------- api
    def search(self, q: str, limit: int = 100) -> list[Hit]:
        MATHSCINET_RATE.wait()
        q = q.strip()
        toks = q.replace(",", " ").split()
        if toks and all(MR_ID.match(t) for t in toks):
            self.last_mode = "MR number"
            return self.fetch([MR_ID.match(t).group(1) for t in toks])
        try:
            results = self._api_search(q, limit)
        except (requests.ConnectionError, requests.Timeout):
            self._set_access("offline")
            raise
        self._set_access("ok" if results is not None else self._no_access())
        if results is not None:
            self.last_mode = "MathSciNet"
            if self.last_total > len(results):
                self.last_mode = f"showing {len(results)} of {self.last_total}: add words to narrow"
            hits = self.fetch([str(r["mrnumber"]) for r in results])
            arxiv = {str(r["mrnumber"]): r.get("arxiv") for r in results}
            for h in hits:                      # MathSciNet's arXiv match helps finding duplicates
                h.arxiv = h.arxiv or arxiv.get(h.mrnumber) or ""
            return hits
        if "Cookie" in self.s.headers:
            self.last_mode = ("MathSciNet pairing not accepted (expired? run bibrb --mathscinet-login "
                              "on the VPN): MR Lookup, max 3 hits")
        else:
            self.last_mode = "no MathSciNet access from this network (VPN / sshuttle?): MR Lookup, max 3 hits"
        return self._mrlookup(q)

    def probe(self, q: str = "au:Bauerschmidt", limit: int = 1):
        """(HTTP status, content type, JSON or None) of a raw API search, for diagnostics."""
        r = self.s.get(SEARCH, params={"query": q, "currentPage": 1, "pageSize": limit},
                       timeout=self.timeout, allow_redirects=False)
        data = None
        if "json" in r.headers.get("content-type", ""):
            try:
                data = r.json()
            except ValueError:
                pass
        return r.status_code, r.headers.get("content-type", ""), data

    def _api_search(self, q: str, limit: int) -> list[str] | None:
        try:
            r = self.s.get(SEARCH, params={"query": q, "currentPage": 1, "pageSize": limit},
                           timeout=self.timeout, allow_redirects=False)
        except (requests.ConnectionError, requests.Timeout):
            raise                                    # offline: say so, don't pretend "no access"
        except requests.RequestException:
            return None
        if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
            return None
        try:
            data = r.json()
        except ValueError:
            return None
        self.last_total = int((data or {}).get("total") or 0)
        return parse_results(data)[:limit]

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


def parse_results(data) -> list[dict]:
    """[{mrnumber, arxiv}] from an API search response ({"results": [...], "total": n})."""
    out, seen = [], set()
    for r in (data or {}).get("results") or []:
        mr = r.get("mrnumber")
        if mr is None or mr in seen:
            continue
        seen.add(mr)
        matches = ((r.get("details") or {}).get("pubMatchesArxiv") or [])
        arxiv = (r.get("arxiv") or {}).get("arxivId") or (matches[0] if matches else "")
        out.append({"mrnumber": mr, "arxiv": arxiv or ""})
    if not out and not (data or {}).get("results"):     # unknown shape: fall back to scanning
        ids: list[str] = []
        _collect_ids(data, ids)
        out = [{"mrnumber": i, "arxiv": ""} for i in dict.fromkeys(ids)]
    return out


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
