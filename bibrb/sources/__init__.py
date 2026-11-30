from __future__ import annotations

import threading
import time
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


class RateLimit:
    """At most one call per `interval` seconds, across all threads."""

    def __init__(self, interval: float):
        self.interval, self.last, self.lock = interval, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            delay = self.last + self.interval - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.last = time.monotonic()


# one limiter per service for the whole program (background jobs and interactive searches)
ARXIV_RATE = RateLimit(3.0)        # arXiv API terms: no more than one request every 3 seconds
MATHSCINET_RATE = RateLimit(0.5)


def friendly_error(ex: BaseException, service: str = "") -> str:
    """A short, readable message for network errors (instead of urllib3 internals)."""
    import requests
    name = service or "the server"
    if isinstance(ex, requests.exceptions.Timeout):
        return f"{name} did not answer in time (slow or no connection)"
    if isinstance(ex, requests.exceptions.ConnectionError):
        return f"cannot reach {name}: no internet connection?"
    if isinstance(ex, requests.exceptions.HTTPError) and ex.response is not None:
        code = ex.response.status_code
        why = {403: "access refused", 404: "not found", 429: "too many requests, wait a minute",
               500: "server error", 502: "server error", 503: "temporarily unavailable",
               504: "server timeout"}.get(code, "error")
        return f"{name}: {why} (HTTP {code})"
    return str(ex) or ex.__class__.__name__
