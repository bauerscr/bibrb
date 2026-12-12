"""Full-text search in the documents of the library.

The text of every PDF (pdftotext) goes into an SQLite FTS5 index in the cache folder, one row per
page, so a search knows the pages where the words are.  Only the index is stored, not the text, so
it stays small; the passage shown for a hit is extracted again from the one PDF when needed.
Updating is incremental: only new or changed files are read.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import subprocess
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

VERSION = 3                 # 1: per document; 2: per page; 3: per page, readable by older SQLite (iPad)
PAGES = 100_000             # row id of page p of document d: d * PAGES + p
STALE_MAX = 0.2             # rebuild when this fraction of the indexed documents was replaced
# Contentless (only the index is stored). Rows of a changed or removed document cannot be deleted
# without its old text, so they stay behind, ignored (their document id is no longer in docs),
# until the next rebuild. (contentless_delete=1 would avoid that, but needs SQLite 3.43, which
# older iPadOS versions lack.)
SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (id INTEGER PRIMARY KEY AUTOINCREMENT, rel TEXT UNIQUE, mtime REAL, size INTEGER);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value INTEGER);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
    body, content='', tokenize='unicode61 remove_diacritics 2');
"""


@dataclass
class Hit:
    rel: str
    pages: list[int]            # pages with all the words (or, if none has all, with the first word)
    together: bool              # all words on one page somewhere
    score: float = 0.0          # relevance of the best page (bm25: lower is better)


def default_path(root: str) -> str:
    """One index per library folder, in the cache folder."""
    tag = hashlib.sha1(os.path.realpath(root).encode()).hexdigest()[:10]
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "bibrb",
                        f"fulltext-{tag}.sqlite")


def extract(path: str, timeout: float = 120) -> str:
    """All text of a PDF (pages separated by form feeds), '' if there is none."""
    if not path.lower().endswith(".pdf"):
        return ""
    try:
        p = subprocess.run(["pdftotext", "-q", "-enc", "UTF-8", path, "-"], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=timeout)
        return p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def match_expr(query: str) -> str | None:
    """FTS5 query: every word (or "quoted phrase") must occur; nothing else is special."""
    parts = re.findall(r'"([^"]+)"|(\S+)', query)
    terms = []
    for phrase, word in parts:
        words = re.findall(r"\w+", phrase or word)
        if words:
            terms.append('"' + " ".join(words) + '"')
    return " AND ".join(terms) or None


def _fold(s: str) -> str:
    """Lower case without accents, keeping the length (positions stay valid)."""
    out = []
    for ch in s:
        b = unicodedata.normalize("NFD", ch)[0].lower()
        out.append(b if len(b) == 1 else ch)
    return "".join(out)


@dataclass
class Passage:
    page: int
    text: str
    spans: list[tuple[int, int]] = field(default_factory=list)   # where the words are, in text


def query_words(query: str) -> list[str]:
    return [w for p in re.findall(r'"([^"]+)"|(\S+)', query) for w in re.findall(r"\w+", p[0] or p[1])]


def passages(text: str, query: str, n: int = 3, width: int = 240, pages: set[int] | None = None) -> list[Passage]:
    """Up to n places in the text with the query's words (on the given pages, if any): first where
    all of them are close together, otherwise where the first one is; one per page."""
    words = query_words(query)
    if not words or not text:
        return []
    folded = _fold(text)
    pats = [re.compile(r"\b" + re.escape(_fold(w))) for w in words]

    def window(pos):
        return max(0, pos - width // 3), min(len(text), pos + width)
    def page(pos):
        return text.count("\f", 0, pos) + 1
    hits = [m.start() for m in pats[0].finditer(folded)]
    if pages:
        hits = [h for h in hits if page(h) in pages]
    full = [h for h in hits if all(p.search(folded, *window(h)) for p in pats[1:])]
    out: list[tuple[int, int, int]] = []
    seen_pages: set[int] = set()
    for pos in full or hits:
        if page(pos) in seen_pages:
            continue
        seen_pages.add(page(pos))
        lo, hi = window(pos)
        out.append((pos, lo, hi))
        if len(out) >= n:
            break
    res = []
    for pos, lo, hi in out:
        snippet = re.sub(r"\s+", " ", text[lo:hi]).strip()
        fs = _fold(snippet)
        spans = sorted((x.start(), x.end()) for p in pats for x in p.finditer(fs))
        res.append(Passage(page(pos), snippet, spans))
    return res


class FullText:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._local = threading.local()
        self.progress = (0, 0)          # (done, total) of the running update
        self.running = False
        c = self._conn()
        if c.execute("PRAGMA user_version").fetchone()[0] != VERSION:     # older layout: start over
            self._reset(c)

    @staticmethod
    def _reset(c):
        c.executescript("DROP TABLE IF EXISTS fts; DROP TABLE IF EXISTS docs; DROP TABLE IF EXISTS meta;")
        c.execute(f"PRAGMA user_version = {VERSION}")
        c.executescript(SCHEMA)
        c.commit()

    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30)
            c.execute("PRAGMA journal_mode=WAL")
            self._local.conn = c
        return c

    def export(self, target: str) -> bool:
        """Copy the index to `target` (for the iPad app), as one self-contained file. Skipped (False)
        when the copy is already up to date."""
        try:
            newest = max(os.path.getmtime(p) for p in (self.path, self.path + "-wal") if os.path.exists(p))
            if os.path.getmtime(target) >= newest:
                return False
        except (OSError, ValueError):
            pass
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = target + ".tmp"
        if os.path.exists(tmp):
            os.unlink(tmp)
        dst = sqlite3.connect(tmp)
        try:
            self._conn().backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")      # one file, readable without -wal / -shm
            dst.commit()
        finally:
            dst.close()
        os.replace(tmp, target)
        return True

    def count(self) -> int:
        return self._conn().execute("SELECT count(*) FROM docs").fetchone()[0]

    def stale(self, files) -> tuple[list, list[str]]:
        """(documents to (re)index, indexed paths that are gone)."""
        known = {rel: (mtime, size) for rel, mtime, size in self._conn().execute("SELECT rel, mtime, size FROM docs")}
        todo, present = [], set()
        for d in files:
            if not d.path.lower().endswith(".pdf"):
                continue
            present.add(d.rel)
            try:
                st = os.stat(d.path)
            except OSError:
                continue
            if known.get(d.rel) != (st.st_mtime, st.st_size):
                todo.append((d, st.st_mtime, st.st_size))
        return todo, [rel for rel in known if rel not in present]

    def update(self, files, stop: threading.Event | None = None, workers: int = 6) -> int:
        """Index new and changed documents, forget removed ones. Returns the number indexed."""
        c = self._conn()
        stale = (c.execute("SELECT value FROM meta WHERE key = 'replaced'").fetchone() or (0,))[0]
        if stale and stale > STALE_MAX * max(1, self.count()):
            self._reset(c)                  # too many left-over rows: start over (in the background)
        todo, gone = self.stale(files)
        for rel in gone:
            self._remove(c, rel)
        c.commit()
        self.running, self.progress = True, (0, len(todo))
        done = 0
        ex = ThreadPoolExecutor(workers)
        try:
            for (d, mtime, size), text in zip(todo, ex.map(lambda t: extract(t[0].path), todo)):
                if stop is not None and stop.is_set():
                    break
                self._remove(c, d.rel)
                doc = c.execute("INSERT INTO docs (rel, mtime, size) VALUES (?, ?, ?)", (d.rel, mtime, size)).lastrowid
                pages = text.split("\f")[:PAGES - 1]
                c.executemany("INSERT INTO fts (rowid, body) VALUES (?, ?)",
                              [(doc * PAGES + i + 1, page) for i, page in enumerate(pages) if page.strip()])
                done += 1
                self.progress = (done, len(todo))
                if done % 20 == 0:
                    c.commit()
            c.commit()
        finally:
            ex.shutdown(wait=False, cancel_futures=True)     # on stop: do not wait for the queue
            self.running = False
        return done

    @staticmethod
    def _remove(c, rel: str):
        """Forget a document; its page rows stay behind, ignored (see SCHEMA)."""
        if c.execute("DELETE FROM docs WHERE rel = ?", (rel,)).rowcount:
            c.execute("INSERT INTO meta (key, value) VALUES ('replaced', 1) "
                      "ON CONFLICT(key) DO UPDATE SET value = value + 1")

    def _pages(self, expr: str, scores: dict[int, float] | None = None) -> dict[int, set[int]]:
        """doc id -> pages matching an FTS5 expression; `scores` gets each document's best page
        relevance (bm25: lower is better)."""
        out: dict[int, set[int]] = {}
        sql = ("SELECT rowid, bm25(fts) FROM fts WHERE fts MATCH ?" if scores is not None
               else "SELECT rowid, 0 FROM fts WHERE fts MATCH ?")
        for rowid, score in self._conn().execute(sql, (expr,)):
            d = rowid // PAGES
            out.setdefault(d, set()).add(rowid % PAGES)
            if scores is not None and score < scores.get(d, 0.0):
                scores[d] = score
        return out

    def search(self, query: str, limit: int = 1000) -> list[Hit]:
        """Documents containing all words (anywhere in the document), with the pages where they are:
        documents with the words together on a page first, ordered by their best page."""
        expr = match_expr(query)
        if expr is None:
            return []
        terms = expr.split(" AND ")
        try:
            score: dict[int, float] = {}
            together = self._pages(expr, score)
            per_term = [together] if len(terms) == 1 else [self._pages(t) for t in terms]
        except sqlite3.OperationalError:
            return []
        docs = set(per_term[0]).intersection(*per_term[1:])
        if not docs:
            return []
        names = {}
        ids = list(docs)
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            names.update(self._conn().execute(
                f"SELECT id, rel FROM docs WHERE id IN ({','.join('?' * len(chunk))})", chunk).fetchall())
        hits = []
        for d in docs:
            if d not in names:
                continue
            both = sorted(together.get(d, ()))
            hits.append(Hit(names[d], both or sorted(per_term[0][d]), bool(both), score.get(d, 0.0)))
        hits.sort(key=lambda h: (not h.together, h.score, h.rel))
        return hits[:limit]
