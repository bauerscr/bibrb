"""Application state and operations, independent of the UI."""

from __future__ import annotations

import os
import re
import shutil
import subprocess

import requests
from rapidfuzz import fuzz, process

from . import latex
from .bibfile import BibFile, Entry, parse_entry, set_field_raw
from .config import Config
from .pdfs import DocFile, Library
from .sources import Hit, USER_AGENT
from .sources.mathscinet import MathSciNet

CARRY_OVER = ("file", "groups", "keywords", "comment", "owner", "timestamp")


class Core:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.bib = BibFile(cfg.bibpath)
        self.lib = Library(cfg.root, cfg.folders, cfg.inbox)
        self.lib.scan()
        self.msn = MathSciNet(cfg.mathscinet_cookie)
        self.refresh()

    # ------------------------------------------------------------- state
    def refresh(self, rescan: bool = False):
        if rescan:
            self.lib.scan()
            self.bib.reload_if_changed()
        self.status: dict[str, str] = {}
        self.linked: set[str] = set()
        for e in self.bib.entries:
            if not e.files:
                self.status[e.key] = "none"
                continue
            ok = False
            for f in e.files:
                rel = self.lib.relpath(f)
                self.linked.add(rel)
                ok = ok or os.path.exists(self.lib.abspath(f))
            self.status[e.key] = "ok" if ok else "missing"
        self._titles = [latex.normalize(e.title) for e in self.bib.entries]
        self._order = {e.key: i for i, e in enumerate(self.bib.entries)}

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
    def search(self, query: str, limit: int = 400) -> tuple[list[Entry], int]:
        """Multi-term, accent-insensitive search.  Filters: +pdf  -pdf  !pdf"""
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
            hay = e.haystack
            if all(t in hay for t in terms):
                res.append(e)
        if terms:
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

    def link(self, key: str, d: DocFile) -> str:
        """Set the file field of entry `key` to document `d`. Returns the stored relative path."""
        e = self.bib.by_key[key]
        rel = d.rel
        if d.folder == "" and self.cfg.inbox_move:
            ext = os.path.splitext(d.path)[1] or ".pdf"
            dest = self.canonical_path(e, ext)
            shutil.move(d.path, dest)
            rel = os.path.relpath(dest, self.cfg.root)
            self.lib.scan()
        ftype = os.path.splitext(rel)[1].lstrip(".").upper() or "PDF"
        self.bib.set_field(key, "file", f":{rel}:{ftype}")
        self.refresh()
        return rel

    def unlink(self, key: str):
        self.bib.set_field(key, "file", None)
        self.refresh()

    def delete(self, key: str):
        self.bib.replace_entry(key, None)
        self.refresh()

    def replace_raw(self, key: str, raw: str) -> str:
        new = parse_entry(raw.strip())
        if new.key != key and new.key in self.bib.by_key:
            raise KeyError(f"key {new.key} already exists")
        self.bib.replace_entry(key, raw)
        self.refresh()
        return new.key

    # -------------------------------------------------------------- add
    def add(self, hit: Hit, download: bool = False, link_file: DocFile | None = None,
            replace_key: str | None = None) -> str:
        """Add an online hit to the bib file.  Optionally replace an existing entry
        (carrying over file / groups / keywords and arXiv info)."""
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
            key = new.key
        else:
            key = self.bib.append_entry(raw)
        self.refresh()
        if link_file is not None:
            self.link(key, link_file)
        elif download and hit.pdf_url and self.status.get(key) != "ok":
            self.download(key, hit.pdf_url)
        return key

    def download(self, key: str, url: str) -> str:
        e = self.bib.by_key[key]
        dest = self.canonical_path(e, ".pdf")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        r = requests.get(url, timeout=60, headers={"User-Agent": USER_AGENT})
        r.raise_for_status()
        if not r.content.startswith(b"%PDF"):
            raise ValueError("download is not a PDF")
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            f.write(r.content)
        os.replace(tmp, dest)
        self.lib.scan()
        rel = os.path.relpath(dest, self.cfg.root)
        self.bib.set_field(key, "file", f":{rel}:PDF")
        self.refresh()
        return rel

    # ----------------------------------------------------------- export
    def export(self) -> tuple[int, str]:
        cmd = self.cfg.export_cmd
        p = subprocess.run(cmd, shell=True, cwd=self.cfg.root, capture_output=True, text=True, timeout=300)
        return p.returncode, (p.stdout + p.stderr).strip()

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
