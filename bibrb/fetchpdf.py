"""Download the PDF of a paper from its DOI (publisher site) or arXiv id.

Publisher access is usually by IP address, so requests go over IPv4 (like MathSciNet):
through a VPN / sshuttle they come from the institution's network.

DOI → https://doi.org/<doi> → publisher landing page → the PDF link publishers expose for
Google Scholar (``<meta name="citation_pdf_url">``), or a known URL pattern; arXiv as fallback.
"""

from __future__ import annotations

import html
import re
from urllib.parse import quote, urljoin

import requests
from requests.adapters import HTTPAdapter

UA = ("Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0")


class _IPv4(HTTPAdapter):
    def init_poolmanager(self, *a, **kw):
        kw["source_address"] = ("0.0.0.0", 0)
        super().init_poolmanager(*a, **kw)


class FetchError(Exception):
    pass


def session(ipv4: bool = True) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept": "text/html,application/pdf,*/*;q=0.8",
                      "Accept-Language": "en"})
    if ipv4:
        s.mount("https://", _IPv4())
        s.mount("http://", _IPv4())
    return s


def clean_doi(doi: str) -> str:
    d = doi.strip()
    d = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", d, flags=re.I)
    return d.replace("\\_", "_")


def _is_pdf(r: requests.Response) -> bool:
    return r.ok and r.content[:5] == b"%PDF-"


def _pdf_links(page: str, base: str) -> list[str]:
    links = []
    for m in re.finditer(r"<meta\s+[^>]*>", page, re.I):
        tag = m.group(0)
        if re.search(r'name\s*=\s*["\'](citation_pdf_url|eprints\.document_url)["\']', tag, re.I):
            c = re.search(r'content\s*=\s*["\']([^"\']+)["\']', tag, re.I)
            if c:
                links.append(urljoin(base, html.unescape(c.group(1))))
    return links


def _patterns(doi: str, landing: str) -> list[str]:
    """Known publisher PDF URLs when the landing page has no citation_pdf_url."""
    q = quote(doi, safe="/")
    out = []
    m = re.match(r"https?://(?:pubs|www)\.ams\.org/(?:journals/)?([a-z]+)/(\d{4}-[^/]+)/([^/?#]+)", landing)
    if m:                                        # AMS journals: <pii>/<pii>.pdf
        j, issue, pii = m.groups()
        out.append(f"https://www.ams.org/journals/{j}/{issue}/{pii}/{pii}.pdf")
    if doi.startswith("10.1007/") or "springer.com" in landing:
        out.append(f"https://link.springer.com/content/pdf/{q}.pdf")
    if "wiley.com" in landing or doi.startswith(("10.1002/", "10.1111/")):
        out.append(f"https://onlinelibrary.wiley.com/doi/pdfdirect/{q}")
    if "aps.org" in landing or doi.startswith("10.1103/"):
        out.append(landing.replace("/abstract/", "/pdf/"))
    if "iopscience.iop.org" in landing:
        out.append(landing.rstrip("/") + "/pdf")
    if "ems.press" in landing or "ems-ph.org" in landing:
        out.append(landing.rstrip("/") + ".pdf")
    return out


def fetch(doi: str = "", arxiv: str = "", s: requests.Session | None = None,
          timeout: float = 60) -> tuple[bytes, str]:
    """Return (pdf bytes, url it came from).  Raises FetchError explaining what was tried."""
    s = s or session()
    tried = []
    if doi:
        d = clean_doi(doi)
        doi_url = "https://doi.org/" + quote(d, safe="/")
        # doi.org's redirect already names the landing page: publishers with a known PDF URL
        # pattern (AMS) are tried without loading their (sometimes very slow) landing page
        try:
            first = s.get(doi_url, timeout=timeout, allow_redirects=False)
            loc = first.headers.get("location", "") if 300 <= first.status_code < 400 else ""
        except requests.RequestException:
            loc = ""
        quick = [u for u in _patterns(d, loc) if "ams.org" in u] if loc else []
        for url in quick:
            try:
                p = s.get(url, timeout=timeout, headers={"Referer": loc, "Accept": "application/pdf,*/*"})
                if _is_pdf(p):
                    return p.content, url
            except requests.RequestException:
                pass
        try:
            # follow the redirects, but read the (possibly huge) landing page only if needed
            r = s.get(doi_url, timeout=timeout, allow_redirects=True, stream=True)
        except requests.RequestException as ex:
            r = None
            tried.append(f"doi.org: {ex.__class__.__name__}")
        if r is not None:
            landing = r.url
            if "pdf" in r.headers.get("content-type", "") and _is_pdf(r):
                return r.content, r.url
            if r.status_code >= 400:
                tried.append(f"{_host(landing)}: HTTP {r.status_code}")

            def attempt(urls):
                for url in urls:
                    if url in done:
                        continue
                    done.add(url)
                    try:
                        p = s.get(url, timeout=timeout, headers={"Referer": landing, "Accept": "application/pdf,*/*"})
                    except requests.RequestException as ex:
                        tried.append(f"{_host(url)}: {ex.__class__.__name__}")
                        continue
                    if _is_pdf(p):
                        return p.content, url
                    tried.append(f"{_host(url)}: " + (f"HTTP {p.status_code}" if not p.ok else "not a PDF (no access?)"))
                return None
            done: set[str] = set()
            got = attempt(_patterns(d, landing))
            if got:
                return got
            if r.ok and "html" in r.headers.get("content-type", ""):
                got = attempt(_pdf_links(r.text, landing))
                if got:
                    return got
            r.close()
            if not tried:
                tried.append(f"{_host(landing)}: no PDF link found on the page")
    if arxiv:
        url = f"https://arxiv.org/pdf/{arxiv}"
        try:
            p = s.get(url, timeout=timeout)
            if _is_pdf(p):
                return p.content, url
            tried.append(f"arxiv.org: HTTP {p.status_code}")
        except requests.RequestException as ex:
            tried.append(f"arxiv.org: {ex.__class__.__name__}")
    if not doi and not arxiv:
        raise FetchError("the entry has no DOI and no arXiv id")
    raise FetchError("; ".join(tried))


def _host(url: str) -> str:
    m = re.match(r"https?://([^/]+)", url)
    return m.group(1) if m else url
