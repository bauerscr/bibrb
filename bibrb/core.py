"""Application state and operations, independent of the UI."""

from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass

import requests
from rapidfuzz import fuzz, process

from . import latex
from .bibfile import BibFile, Entry, parse_entry, set_field_raw, validate_entry
from . import cites, duplicates, export, fetchpdf, fulltext, gitsync, index, journals, versions
from .config import Config
from .filters import Filter, author_counts, group_counts, groups_of, journal_counts, sort_entries
from .pdfs import DocFile, Library
from .sources import Hit, USER_AGENT
from .sources.mathscinet import MathSciNet

CARRY_OVER = ("file", "groups", "keywords", "comment", "owner", "timestamp")


class BusyError(RuntimeError):
    """Another change (e.g. a git pull or a download) is being written right now."""


class ConflictError(RuntimeError):
    """The entry changed on disk while it was being edited."""


def _writer(fn):
    """Serialise all changes to the library: one writer at a time.  Background threads wait for
    their turn; the UI thread waits at most half a second and then gets BusyError instead of
    freezing (e.g. during a long git pull)."""
    @functools.wraps(fn)
    def wrap(self, *args, **kwargs):
        ui = threading.current_thread() is threading.main_thread()
        if not self.lock.acquire(timeout=0.5 if ui else -1):
            raise BusyError("papers.bib is being updated in the background (git pull, download, …): "
                            "try again in a moment")
        try:
            outer = self._depth == 0
            if outer:                       # one undo step per action, however many writes it makes
                self.bib.write_log, n_log = [], len(self.log)
            self._depth += 1
            try:
                return fn(self, *args, **kwargs)
            finally:
                self._depth -= 1
                if outer:
                    written, self.bib.write_log = self.bib.write_log, None
                    if written and fn.__name__ != "undo":
                        what = [f"{a} {b}" for a, b in self.log[n_log:]] or [fn.__name__.strip("_").replace("_", " ")]
                        label = what[0] + (f" (+{len(what) - 1} more)" if len(what) > 1 else "")
                        self.undo_stack.append(UndoStep(label, written[0], self.bib.stamp))
                        del self.undo_stack[:-UNDO_STEPS]
        finally:
            self.lock.release()
    return wrap


UNDO_STEPS = 20


@dataclass
class UndoStep:
    label: str              # e.g. "merge 2202.02295 → MR4720217"
    before: str             # papers.bib before the change
    stamp: tuple            # papers.bib right after it (undo only if nothing changed it since)


class Core:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.lock = threading.RLock()
        self._depth = 0                     # nesting of @_writer calls (under the lock)
        self.undo_stack: list[UndoStep] = []
        self.last_kept: list[str] = []      # files not trashed because another entry links them
        self.bib = BibFile(cfg.bibpath)
        self.lib = Library(cfg.root, cfg.folders, cfg.inbox)
        self.lib.scan()
        self.msn = MathSciNet(cfg.mathscinet_cookie, ipv4=cfg.mathscinet_ipv4)
        self.log: list[tuple[str, str]] = []          # this session's changes (for commit messages)
        self.repo = gitsync.GitRepo.for_file(self.bib.path)
        self.refresh()

    # ------------------------------------------------------------- state
    @_writer
    def refresh(self, rescan: bool = False):
        if rescan:
            self.lib.scan()
            self.bib.reload_if_changed()
        entries = self.bib.entries
        status: dict[str, str] = {}
        linked: set[str] = set()
        for e in entries:
            if not e.files:
                status[e.key] = "none"
                continue
            ok = False
            for f in e.files:
                rel = self.lib.relpath(f)
                linked.add(rel)
                ok = ok or os.path.exists(self.lib.abspath(f))
            status[e.key] = "ok" if ok else "missing"
        # built completely first, then swapped in: readers never see half-filled tables
        self.status, self.linked = status, linked
        self._titles = [latex.normalize(e.title) for e in entries]
        self.journals = journal_counts(entries)
        self.authors = author_counts(entries)
        self.groups = group_counts(entries)
        self._order = {e.key: i for i, e in enumerate(entries)}

    def warm(self):
        """Fill the per-entry search caches (run in the background at start, so the first search is
        as fast as the next ones)."""
        for e in list(self.bib.entries):
            e.haystack
            self._rank_strings(e)

    @_writer
    def reload_if_changed(self) -> bool:
        if self.bib.reload_if_changed():
            self.refresh()
            return True
        return False

    @property
    def entries(self) -> list[Entry]:
        return self.bib.entries

    def stats(self) -> dict:
        c = {"ok": 0, "missing": 0, "none": 0}
        for s in self.status.values():
            c[s] += 1
        c["entries"] = len(self.bib.entries)
        c["unlinked_files"] = len(self.unlinked_files())
        return c

    def unlinked_files(self) -> list[DocFile]:
        return [d for d in self.lib.files if d.rel not in self.linked]

    def entry_path(self, e: Entry) -> str | None:
        for f in e.files:
            p = self.lib.abspath(f)
            if os.path.exists(p):
                return p
        return None

    # ------------------------------------------------------------ search
    def search(self, query: str, limit: int = 400, flt: Filter | None = None,
               sort: tuple[str, bool] | None = None) -> tuple[list[Entry], int]:
        """Multi-term, accent-insensitive search.  Filters: +pdf  -pdf  !pdf.
        `flt` restricts by author / year / journal; `sort` overrides the default order."""
        want = None
        terms = []
        for t in query.split():
            if t in ("+pdf", "-pdf", "!pdf"):
                want = {"+pdf": "ok", "-pdf": "none", "!pdf": "missing"}[t]
            else:
                terms.append(latex.normalize(t))
        res = []
        for e in self.bib.entries:
            if want and self.status[e.key] != want:
                continue
            if flt is not None and not flt.matches(e):
                continue
            hay = e.haystack
            if all(t in hay for t in terms):
                res.append(e)
        if sort is not None:
            res = sort_entries(res, sort)
        elif terms:
            pre = [" " + t for t in terms]

            def rank(e: Entry):
                names, title = self._rank_strings(e)
                s = 0
                for t, pt in zip(terms, pre):
                    if t == e.key.lower():
                        s += 5
                    elif pt in names:
                        s += 3
                    elif pt in title:
                        s += 2
                return (-s, -self._order[e.key])
            res.sort(key=rank)
        else:
            res.reverse()  # newest (end of file) first
        return res[:limit], len(res)

    @staticmethod
    def _rank_strings(e: Entry) -> tuple[str, str]:
        r = e._cache.get("rank")
        if r is None:
            sep = lambda x: " " + re.sub(r"[^a-z0-9]+", " ", x)
            r = e._cache["rank"] = (sep(latex.normalize(" ".join(e.last_names))), sep(latex.normalize(e.title)))
        return r

    # -------------------------------------------------------- duplicates
    def find_duplicates(self, hit: Hit) -> list[tuple[Entry, str]]:
        out: dict[str, tuple[Entry, str]] = {}
        if hit.key in self.bib.by_key:
            out[hit.key] = (self.bib.by_key[hit.key], "same key")
        for e in self.bib.entries:
            if hit.arxiv and e.arxiv_id == hit.arxiv:
                out.setdefault(e.key, (e, "same arXiv id"))
            elif hit.mrnumber and e.mrnumber == hit.mrnumber:
                out.setdefault(e.key, (e, "same MR number"))
            elif hit.doi and e.get("doi").lower() == hit.doi.lower():
                out.setdefault(e.key, (e, "same DOI"))
        t = latex.normalize(hit.title)
        if t:
            for _, score, i in process.extract(t, self._titles, scorer=fuzz.ratio, limit=3):
                if score >= 90:
                    e = self.bib.entries[i]
                    out.setdefault(e.key, (e, f"similar title ({score:.0f}%)"))
        return list(out.values())

    # ------------------------------------------------------------ files
    def _unique(self, path: str) -> str:
        base, ext = os.path.splitext(path)
        if base.endswith(".ps"):
            base, ext = base[:-3], ".ps" + ext
        i, p = 2, path
        while os.path.exists(p):
            p = f"{base}-{i}{ext}"
            i += 1
        return p

    def canonical_path(self, e: Entry, ext: str = ".pdf") -> str:
        name = latex.pdf_basename(e.last_names, e.title) or e.key
        return self._unique(os.path.join(self.cfg.root, self.cfg.papers_dir, name + ext))

    @_writer
    def link(self, key: str, d: DocFile) -> str:
        """Set the file field of entry `key` to document `d`. Returns the stored relative path.
        A loose file (library root) is moved to papers/ first, and moved back if the bib update fails."""
        self.reload_if_changed()
        e = self.bib.by_key[key]
        rel, moved = d.rel, None
        if d.folder == "" and self.cfg.inbox_move:
            ext = os.path.splitext(d.path)[1] or ".pdf"
            dest = self.canonical_path(e, ext)
            shutil.move(d.path, dest)
            moved = (dest, d.path)
            rel = os.path.relpath(dest, self.cfg.root)
        ftype = os.path.splitext(rel)[1].lstrip(".").upper() or "PDF"
        try:
            self.bib.set_field(key, "file", f":{rel}:{ftype}")
        except BaseException:
            if moved:
                shutil.move(*moved)                 # put the file back where it was
            raise
        if moved:
            self.lib.update(*moved)
        self.refresh()
        self.log.append(("link", key))
        return rel

    @_writer
    def unlink(self, key: str):
        self.bib.set_field(key, "file", None)
        self.refresh()
        self.log.append(("unlink", key))

    @_writer
    def delete(self, key: str, trash_files: bool = False) -> list[str]:
        """Delete an entry; optionally move its document(s) to the trash -- after the entry is
        gone, and never a file another entry still links to (see last_kept). Returns trashed paths."""
        self.reload_if_changed()
        files = list(self.bib.by_key[key].files)
        self.bib.replace_entry(key, None)
        trashed: list[str] = []
        self.last_kept = []
        if trash_files:
            trashed, self.last_kept = self._trash_files(files, key)
        if trashed:
            self.lib.update(*trashed)
        self.refresh()
        self.log.append(("delete", key))
        return trashed

    @_writer
    def add_eprints(self, found: dict[str, tuple[str, str]]) -> int:
        """Set eprint / archiveprefix (/ primaryclass) for {key: (arxiv id, primary class)}; one write."""
        self.reload_if_changed()
        new_raws = {}
        for key, (aid, pclass) in found.items():
            e = self.bib.by_key.get(key)
            if e is None or e.arxiv_id:
                continue
            raw = e.raw
            for name, val in (("eprint", aid), ("archiveprefix", "arXiv"), ("primaryclass", pclass)):
                if val and not e.get(name):
                    raw = set_field_raw(e, name, val)
                    e = parse_entry(raw)
            new_raws[key] = raw
        if new_raws:
            self.bib.replace_many(new_raws)
            self.refresh()
            self.log += [("add arXiv id to", k) for k in new_raws]
        return len(new_raws)

    def linked_documents(self) -> list[tuple[Entry, DocFile]]:
        """(entry, document) for every linked file that exists in the library (not web links)."""
        out = []
        for e in self.bib.entries:
            for f in e.files:
                if "://" in f:
                    continue
                d = self.lib.by_rel.get(self.lib.relpath(f))
                if d is not None:
                    out.append((e, d))
        return out

    def arxiv_pdfs(self) -> list[tuple[Entry, str]]:
        """Entries with an arXiv id and an existing linked file: (entry, absolute path)."""
        out = []
        for e in self.bib.entries:
            if e.arxiv_id:
                p = self.entry_path(e)
                if p and p.lower().endswith(".pdf"):
                    out.append((e, p))
        return out

    def update_arxiv_pdf(self, key: str, aid: str, version: int, path: str) -> str:
        """Replace the linked arXiv PDF by `version` (old file to the trash). Returns the path."""
        data = versions.download_version(aid, version)          # network: outside the lock
        with self._locked():
            versions.replace_file(path, data)
            self.log.append(("update PDF of", f"{key} (arXiv v{version})"))
        return path

    def _locked(self):
        core = self

        class _L:
            def __enter__(self):
                ui = threading.current_thread() is threading.main_thread()
                if not core.lock.acquire(timeout=0.5 if ui else -1):
                    raise BusyError("papers.bib is being updated in the background: try again in a moment")

            def __exit__(self, *exc):
                core.lock.release()
        return _L()

    @_writer
    def publish(self, key: str, hit: Hit) -> str:
        """Replace the arXiv preprint `key` by its published version `hit` (MR key).  File, groups,
        keywords, DOI/URL carry over and the arXiv id is kept as eprint.  If the published entry
        is already in the library, the preprint is merged into it.  Returns the new key."""
        self.reload_if_changed()
        old = self.bib.by_key[key]
        if hit.key in self.bib.by_key and hit.key != key:
            self.merge(hit.key, [key])
            return hit.key
        new = duplicates.merged_raw(parse_entry(hit.bibtex), [old], self.status)
        self.bib.replace_entry(key, new)
        self.refresh()
        self.log.append(("publish", f"{key} → {hit.key}"))
        return parse_entry(new).key

    @_writer
    def trash_file(self, d: DocFile):
        """Move a document to the trash (gio) and rescan."""
        _gio_trash(d.path)
        self.lib.update(d.path)
        self.refresh()

    @_writer
    def set_groups(self, key: str, groups: list[str], expected: list[str] | None = None):
        """Set the entry's groups (JabRef style "A, B"); an empty list removes the field.
        `expected`: the groups the caller saw; if they changed on disk meanwhile -> ConflictError."""
        self.reload_if_changed()
        e = self.bib.by_key[key]
        if expected is not None and groups_of(e) != expected:
            raise ConflictError(f"the groups of {key} changed meanwhile (now: {', '.join(groups_of(e)) or 'none'})")
        clean = list(dict.fromkeys(g.strip() for g in groups if g.strip()))
        if clean == groups_of(e):
            return
        self.bib.set_field(key, "groups", ", ".join(clean) if clean else None)
        self.refresh()
        self.log.append(("group", key))

    def duplicate_groups(self):
        return duplicates.find_groups(self.bib.entries, self.status)

    @_writer
    def merge(self, keep: str, others: list[str]) -> str:
        """Keep one entry (completed with file / groups / arXiv info of the others), delete the others."""
        self.reload_if_changed()
        k = self.bib.by_key[keep]
        os_ = [self.bib.by_key[o] for o in others]
        changes: dict[str, str | None] = {o: None for o in others}
        new = duplicates.merged_raw(k, os_, self.status)
        if new != k.raw:
            changes[keep] = new
        self.bib.replace_many(changes)
        self.refresh()
        self.log.append(("merge", f"{', '.join(others)} → {keep}"))
        return keep

    @_writer
    def replace_raw(self, key: str, raw: str, original: str | None = None) -> str:
        """Replace an entry by edited text.  `original`: the text the edit started from; if the
        entry changed on disk meanwhile (JabRef, git pull) -> ConflictError instead of overwriting."""
        self.reload_if_changed()
        cur = self.bib.by_key.get(key)
        if cur is None:
            raise ConflictError(f"{key} was deleted or renamed meanwhile")
        if original is not None and cur.raw.strip() != original.strip():
            raise ConflictError(f"{key} was changed on disk while you were editing it")
        new = validate_entry(raw)
        if new.key != key and new.key in self.bib.by_key:
            raise KeyError(f"key {new.key} already exists")
        self.bib.replace_entry(key, raw)
        self.refresh()
        self.log.append(("edit", new.key))
        return new.key

    # -------------------------------------------------------------- add
    def add(self, hit: Hit, download: bool = False, link_file: DocFile | None = None,
            replace_key: str | None = None) -> str:
        """Add an online hit to the bib file.  Optionally replace an existing entry
        (carrying over file / groups / keywords and arXiv info).  Downloads run outside the lock."""
        key = self._add_entry(hit, replace_key)
        if link_file is not None:
            self.link(key, link_file)
        elif download and hit.pdf_url and self.status.get(key) != "ok":
            self.download(key, hit.pdf_url)
        return key

    @_writer
    def _add_entry(self, hit: Hit, replace_key: str | None) -> str:
        self.reload_if_changed()
        raw = hit.bibtex
        if replace_key:
            old = self.bib.by_key[replace_key]
            new = parse_entry(raw)
            carry = [n for n in CARRY_OVER if n in old.fields and n not in new.fields]
            if old.arxiv_id and not new.arxiv_id:
                carry += ["eprint", "archiveprefix", "primaryclass"]
            for n in carry:
                if n in old.fields:
                    raw = set_field_raw(new, n, old.fields[n].value)
                    new = parse_entry(raw)
            if new.key != replace_key and new.key in self.bib.by_key:
                raise KeyError(f"key {new.key} already exists")
            self.bib.replace_entry(replace_key, raw)
            self.log.append(("update", f"{replace_key} → {new.key}" if replace_key != new.key else new.key))
            key = new.key
        else:
            key = self.bib.append_entry(raw)
            self.log.append(("add", key))
        self.refresh()
        return key

    def entry_doi(self, e: Entry) -> str:
        d = e.get("doi")
        if not d:
            m = re.search(r"doi\.org/(10\.\S+)", e.get("url"))
            d = m.group(1) if m else ""
        return fetchpdf.clean_doi(d) if d else ""

    def _linked_elsewhere(self, rel: str, owner: str) -> list[str]:
        """Keys of other entries that link the document `rel`."""
        return [e.key for e in self.bib.entries if e.key != owner
                and any(self.lib.relpath(f) == rel for f in e.files)]

    def _trash_files(self, files: list[str], owner: str) -> tuple[list[str], list[str]]:
        """Trash the given documents of entry `owner`, except those another entry still links.
        Returns (trashed, kept)."""
        trashed, kept = [], []
        for f in files:
            p = self.lib.abspath(f)
            if not os.path.exists(p):
                continue
            others = self._linked_elsewhere(self.lib.relpath(f), owner)
            if others:
                kept.append(f"{f} (also linked by {', '.join(others)})")
                continue
            _gio_trash(p)
            trashed.append(f)
        return trashed, kept

    @_writer
    def _store_pdf(self, key: str, data: bytes | None = None, src: str | None = None,
                   replace: bool = False) -> str:
        """Save PDF bytes (or move the file `src`) to papers/<canonical name> and link it.
        The new file is stored first; only then (with `replace`) does the entry's current document
        go to the trash, so the new file can take the canonical name.  Shared files are kept."""
        self.reload_if_changed()
        e = self.bib.by_key[key]
        folder = os.path.join(self.cfg.root, self.cfg.papers_dir)
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".bibrb-", suffix=".part", dir=folder)
        os.close(fd)
        if src is not None:
            shutil.move(src, tmp)
        else:
            with open(tmp, "wb") as f:
                f.write(data)
        try:
            self.last_kept, trashed = [], []
            if replace:
                trashed, self.last_kept = self._trash_files(list(e.files), key)
            dest = self.canonical_path(e, ".pdf")
            os.replace(tmp, dest)
        except BaseException:
            if src is not None and os.path.exists(tmp):
                shutil.move(tmp, src)              # give the browser download back
            elif os.path.exists(tmp):
                os.unlink(tmp)
            raise
        self.lib.update(dest, *trashed)
        rel = os.path.relpath(dest, self.cfg.root)
        self.bib.set_field(key, "file", f":{rel}:PDF")
        self.refresh()
        self.log.append(("link", key))
        return rel

    def download_pdf(self, key: str, source: str, find_arxiv=None, replace: bool = False) -> tuple[str, str]:
        """source 'doi': the publisher via the entry's DOI; 'arxiv': the entry's arXiv id, or one
        found with `find_arxiv(entry) -> id`. Returns (relative path, url); raises FetchError."""
        e = self.bib.by_key[key]
        s = fetchpdf.session(self.cfg.mathscinet_ipv4)
        if source == "doi":
            doi = self.entry_doi(e)
            if not doi:
                raise fetchpdf.FetchError("the entry has no DOI")
            data, url = fetchpdf.fetch(doi, "", s)
        else:
            aid = e.arxiv_id or (find_arxiv(e) if find_arxiv else "")
            if not aid:
                raise fetchpdf.FetchError("no arXiv version found")
            data, url = fetchpdf.fetch("", aid, s)
        return self._store_pdf(key, data, replace=replace), url

    def download_for_entry(self, key: str, find_arxiv=None) -> tuple[str, str]:
        """Publisher via DOI, else the arXiv version."""
        try:
            return self.download_pdf(key, "doi")
        except fetchpdf.FetchError as ex:
            try:
                return self.download_pdf(key, "arxiv", find_arxiv)
            except fetchpdf.FetchError as ex2:
                raise fetchpdf.FetchError(f"{ex}; {ex2}") from None

    # ------------------------------------------- pick up a browser download
    @property
    def downloads_dir(self) -> str:
        return os.path.expanduser(self.cfg.downloads_dir)

    def recent_downloads(self, since: float) -> list[tuple[str, float, int]]:
        """Finished PDFs in the downloads folder modified after `since`: (path, mtime, size), newest first."""
        out = []
        try:
            names = os.listdir(self.downloads_dir)
        except OSError:
            return out
        for n in names:
            if not n.lower().endswith(".pdf") or n.startswith("."):
                continue
            p = os.path.join(self.downloads_dir, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if st.st_mtime >= since and st.st_size > 0:
                out.append((p, st.st_mtime, st.st_size))
        return sorted(out, key=lambda x: -x[1])

    def title_on_first_page(self, key: str, path: str) -> int | None:
        """How well the entry's title occurs on the PDF's first page (0–100), None if unreadable."""
        from rapidfuzz import fuzz as _fuzz
        from .lookup import first_page
        e = self.bib.by_key.get(key)
        text = first_page(path)
        if not e or not text.strip() or len(e.title) < 8:
            return None
        return int(_fuzz.partial_ratio(latex.normalize(e.title), latex.normalize(text[:3000])))

    def take_download(self, key: str, path: str, replace: bool = False) -> str:
        """Move a downloaded PDF into the library under the canonical name and link it."""
        with open(path, "rb") as f:
            if f.read(5) != b"%PDF-":
                raise ValueError(f"{os.path.basename(path)} is not a PDF")
        return self._store_pdf(key, src=path, replace=replace)

    def download(self, key: str, url: str) -> str:
        r = requests.get(url, timeout=60, headers={"User-Agent": USER_AGENT})   # outside the lock
        r.raise_for_status()
        if not r.content.startswith(b"%PDF"):
            raise ValueError("download is not a PDF")
        return self._store_pdf(key, r.content)

    # --------------------------------------------------------- journals
    def journal_groups(self):
        return journals.find_groups(self.bib.entries, self.cfg.journal_names)

    @_writer
    def uniformize(self, choices: list[tuple["journals.Group", str]]) -> int:
        """Rename journal variants: [(group, target name)].  One atomic write.  Returns #entries changed.
        A spelled-out journal name being replaced is kept in `fjournal` if the entry has none."""
        self.reload_if_changed()
        new_raws: dict[str, str] = {}
        for g, target in choices:
            for old, new_val in journals.plan(g, target).items():
                for k in g.keys[old]:
                    e = self.bib.by_key.get(k)
                    if e is None or journals.journal_of(e) != old:
                        continue
                    raw = set_field_raw(e, "journal", new_val)
                    if not journals.is_abbreviated(old) and not e.get("fjournal"):
                        raw = set_field_raw(parse_entry(raw), "fjournal", e.get("journal"))
                    new_raws[k] = raw
        if new_raws:
            self.bib.replace_many(new_raws)
            self.refresh()
            self.log += [("uniformize", t) for _, t in choices]
        return len(new_raws)

    # -------------------------------------------------------------- git
    def git_paths(self) -> list[str]:
        """Files bibrb manages that live in the bib file's repository."""
        if not self.repo:
            return []
        return [p for p in [self.bib.path, self.cfg.export_path] if self.repo.inside(p)]

    def git_dirty(self) -> list[str]:
        return self.repo.dirty(self.git_paths()) if self.repo else []

    def commit_message(self) -> str:
        return gitsync.summarize(self.log, os.path.basename(self.bib.path))

    def git_behind(self) -> int | None:
        return self.repo.behind() if self.repo else None

    @_writer
    def pull(self) -> tuple[bool, str]:
        """Pull remote changes (only when bibrb's files have no uncommitted changes), then reload."""
        if not self.repo:
            return False, "not in a git repository"
        if self.git_dirty():
            return False, f"{os.path.basename(self.bib.path)} has uncommitted changes: /commit first, then /pull"
        r = self.repo.pull()
        if not r.ok:
            return False, f"pull failed (nothing changed): {r.message}"
        self.refresh(rescan=True)
        return True, r.message

    @_writer
    def commit(self, message: str | None = None, push: bool = False) -> tuple[bool, str]:
        if not self.repo:
            return False, f"{self.bib.path} is not in a git repository"
        r = self.repo.commit(self.git_paths(), message or self.commit_message())
        if not r.ok:
            return False, f"commit failed: {r.message}"
        msgs = [r.message]
        if r.message != "nothing to commit":
            self.log.clear()
        if push:
            p = self.repo.push()
            if not p.ok:
                return False, "\n".join(msgs + [f"push failed: {p.message}"])
            msgs.append(p.message)
        return True, "\n".join(msgs)

    # ----------------------------------------------------------- export
    def needs_export(self) -> bool:
        """True if the bib file is newer than the export file or the index."""
        def mtime(p):
            try:
                return os.stat(p).st_mtime
            except OSError:
                return 0.0
        bib = mtime(self.bib.path)
        outs = [self.cfg.export_path] + ([self.cfg.index_path] if self.cfg.index_path else [])
        return any(mtime(p) < bib for p in outs)

    def export(self) -> tuple[int, str]:
        """Write the cleaned bibliography (config export_*), then run `export_run` if set.
        Returns (exit code, message)."""
        msg = self._export_files()
        return self._export_run(msg)

    @_writer
    def _export_files(self) -> str:
        """all.bib and the index, from one consistent state of papers.bib."""
        self.reload_if_changed()
        c = self.cfg
        path = c.export_path
        try:
            with open(path, encoding="utf-8") as f:
                before = f.read()
        except OSError:
            before = None
        res = export.export(self.bib.text, [path], drop=c.export_drop_fields, replace=c.export_replace,
                            abbreviate=c.export_abbreviate_names, arxiv_note=c.export_arxiv_note)
        with open(path, encoding="utf-8") as f:
            after = f.read()
        if before == after:
            change = "unchanged"
        else:
            old, new = set((before or "").splitlines()), set(after.splitlines())
            change = f"{len(new - old)} lines new, {len(old - new)} removed"
        msg = (f"{os.path.relpath(path, c.root)}: {res.entries} entries · {change}\n"
               f"{res.dropped} fields dropped · {res.notes} arXiv notes · {res.replaced} replacements")
        if c.index_path:
            n = index.write(self, c.index_path)
            msg += f"\n{os.path.relpath(c.index_path, c.root)}: {n} entries (for the iPad app)"
            msg += self._export_fulltext()
        return msg

    @_writer
    def set_groups_many(self, changes: dict[str, list[str]]) -> int:
        """Set the groups of several entries: one action (one undo step)."""
        for key, groups in changes.items():
            self.set_groups(key, groups)
        return len(changes)

    @_writer
    def delete_many(self, keys: list[str], trash_files: bool = False) -> list[str]:
        """Delete several entries: one action (one undo step). Returns the trashed files."""
        trashed, kept = [], []
        for k in keys:
            if k in self.bib.by_key:
                trashed += self.delete(k, trash_files=trash_files)
                kept += self.last_kept
        self.last_kept = kept
        return trashed

    @_writer
    def restore_entry(self, raw: str) -> str:
        """Add back an entry that is no longer in papers.bib (from its git history)."""
        self.reload_if_changed()
        e = validate_entry(raw)
        if e.key in self.bib.by_key:
            raise ValueError(f"{e.key} is already in papers.bib")
        self.bib.append_entry(raw)
        self.refresh()
        self.log.append(("restore", e.key))
        return e.key

    @_writer
    def undo(self) -> str:
        """Put papers.bib back as it was before the last change made in this session.
        Only papers.bib: files that were moved, downloaded or trashed stay where they are."""
        if not self.undo_stack:
            raise ValueError("nothing to undo")
        step = self.undo_stack[-1]
        if self.bib.changed_on_disk() or self.bib.stamp != step.stamp:
            self.undo_stack.clear()
            raise ConflictError("papers.bib was changed since (by git pull, JabRef, an editor, …): "
                                "undo is no longer possible")
        self.bib._write_text(step.before)
        self.bib.load()
        self.undo_stack.pop()
        if self.undo_stack:                 # papers.bib is now as right after the previous step
            self.undo_stack[-1].stamp = self.bib.stamp
        self.refresh()
        self.log.append(("undo", step.label))
        return step.label

    def write_cites(self, proj: "cites.Project") -> int:
        """Write the entries a LaTeX project cites (cleaned like the export) to its .bib file.
        Returns the number of entries written."""
        self.reload_if_changed()
        out = os.path.realpath(proj.out)
        if out in (os.path.realpath(self.bib.path), os.path.realpath(self.cfg.export_path)):
            raise ValueError(f"{proj.out} is papers.bib or the export file: not overwritten")
        by = self.bib.by_key
        keys = ([e.key for e in self.bib.entries] if proj.everything
                else [c.key for c in proj.cited if c.key in by])
        entries = [by[k] for k in keys]
        have = set(keys)
        for e in list(entries):                       # crossref targets are needed too
            x = e.get("crossref").strip()
            if x in by and x not in have:
                entries.append(by[x])
                have.add(x)
        text, res = export.export_text("\n\n".join(e.raw for e in entries) + "\n",
                                       drop=self.cfg.export_drop_fields, replace=self.cfg.export_replace,
                                       abbreviate=self.cfg.export_abbreviate_names,
                                       arxiv_note=self.cfg.export_arxiv_note)
        header = cites.HEADER.format(bib=os.path.basename(self.bib.path), tex=os.path.basename(proj.tex))
        export.write_atomic(proj.out, header + text)
        return res.entries

    def _export_fulltext(self) -> str:
        """The full-text index (if bibrb keeps one) next to the iPad index, for the iPad app."""
        src = fulltext.default_path(self.cfg.root)
        if not (self.cfg.fulltext and os.path.exists(src)):
            return ""
        target = os.path.join(os.path.dirname(self.cfg.index_path), "fulltext.sqlite")
        try:
            copied = fulltext.FullText(src).export(target)
        except Exception as ex:  # noqa: BLE001
            return f"\nfull-text index for the iPad: {ex}"
        rel = os.path.relpath(target, self.cfg.root)
        return f"\n{rel}: " + ("updated" if copied else "unchanged") + " (full-text search on the iPad)"

    def _export_run(self, msg: str) -> tuple[int, str]:
        c = self.cfg
        path = c.export_path
        if not c.export_run:
            return 0, msg
        env = {**os.environ, "BIBRB_EXPORT_FILE": path, "BIBRB_BIB_FILE": self.bib.path}
        try:
            p = subprocess.run(c.export_run, shell=True, cwd=c.root, stdin=subprocess.DEVNULL,
                               capture_output=True, text=True,
                               timeout=300, env=env)
        except subprocess.TimeoutExpired:
            return 1, msg + f"\n{c.export_run}: timed out"
        out = (p.stdout + p.stderr).strip()
        status = "ok" if p.returncode == 0 else f"exit code {p.returncode}"
        return p.returncode, msg + f"\n$ {c.export_run}: {status}" + (f"\n{out[-600:]}" if out else "")

    # ---------------------------------------------------- query helpers
    @staticmethod
    def query_for_entry(e: Entry, source: str) -> str:
        words = [w for w in re.findall(r"[A-Za-z]{3,}", latex.strip_accents(e.title))][:6]
        au = latex.strip_accents(e.last_names[0]).split()[-1] if e.last_names else ""
        if source == "arxiv":
            if e.arxiv_id:
                return e.arxiv_id
            return " ".join(([f"au:{au}"] if au else []) + [f"ti:{w}" for w in words])
        if e.mrnumber:
            return f"MR{e.mrnumber}"
        return " ".join(([f"au:{au}"] if au else []) + [f"ti:{w}" for w in words[:4]])

    @staticmethod
    def query_for_file(d: DocFile, source: str) -> str:
        if d.arxiv:
            return d.arxiv
        base = os.path.splitext(d.name)[0]
        if "--" in base:
            auth, title = base.split("--", 1)
            au = latex.strip_accents(auth.split("-")[0])
            words = re.findall(r"[A-Za-z]{3,}", title)[:5]
            if source == "arxiv":
                return " ".join([f"au:{au}"] + [f"ti:{w}" for w in words])
            return " ".join([f"au:{au}"] + [f"ti:{w}" for w in words[:4]])
        # e.g. "Abdelghani2026 - Mass Gap for the Hierarchical Sinh Gordon Model"
        m = re.match(r"([A-Za-z]+)\d{4}\s*-\s*(.*)", base)
        if m:
            words = re.findall(r"[A-Za-z]{3,}", m.group(2))[:5]
            return " ".join([f"au:{m.group(1)}"] + [f"ti:{w}" for w in words])
        return " ".join(re.findall(r"[A-Za-z]{3,}", base)[:6])


def _gio_trash(path: str):
    """Move a file to the desktop trash (recoverable); raises OSError if that fails."""
    r = subprocess.run(["gio", "trash", path], stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if r.returncode != 0:
        raise OSError(f"could not move {os.path.basename(path)} to the trash: "
                      f"{r.stderr.strip() or 'gio trash failed'}")
