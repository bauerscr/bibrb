"""Library index for companion apps (the iPad reader): ``<library>/.bibrb/index.json``.

Written by /export.  It lives in the synced library folder, so it travels with the PDFs
(Syncthing / Möbius Sync); paths are relative to the library root, as in the bib file.
Search text is pre-normalised here (accents and LaTeX removed, lowercase), so the apps only
need plain substring matching.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone

from . import latex
from .filters import journal_counts, journal_of

VERSION = 1
URL_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://")


def _words(s: str) -> str:
    """' word word …' (leading space) for word-start matching, like the TUI's ranking."""
    return " " + " ".join(re.findall(r"[a-z0-9]+", latex.normalize(s)))


def build(core) -> dict:
    entries = []
    for e in core.bib.entries:
        # JabRef's file field can also hold web links: those are not documents on disk
        links = [f for f in e.files if URL_RE.match(f)]
        files = [core.lib.relpath(f) for f in e.files if not URL_RE.match(f)]
        entries.append({
            "key": e.key,
            "type": e.type,
            "authors": e.authors,
            "editors": latex.split_authors(e.get("editor")) if e.get("author") else [],
            "title": e.title,
            "year": e.year,
            "journal": journal_of(e),
            "booktitle": latex.to_text(e.get("booktitle")),
            "publisher": latex.to_text(e.get("publisher")),
            "volume": latex.to_text(e.get("volume")),
            "number": latex.to_text(e.get("number")),
            "pages": latex.to_text(e.get("pages")),
            "doi": core.entry_doi(e),
            "arxiv": e.arxiv_id,
            "mr": e.mrnumber,
            "url": e.get("url") or (links[0] if links else ""),
            "groups": [g.strip() for g in re.split(r"[,;]", e.get("groups")) if g.strip()],
            "files": files,
            "status": core.status.get(e.key, "none"),
            "search": e.haystack,
            "names": _words(" ".join(e.last_names)),
            "titlewords": _words(e.title),
            "bibtex": e.raw,
        })
    return {
        "version": VERSION,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "bibfile": os.path.basename(core.bib.path),
        "count": len(entries),
        "journals": dict(journal_counts(core.bib.entries).most_common()),
        "entries": entries,
    }


def write(core, path: str) -> int:
    """Write the index atomically; returns the number of entries."""
    data = build(core)
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".index-", suffix=".json", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return data["count"]
