"""Find duplicate entries in the bib file and merge them.

Two entries are duplicates when they share an arXiv id, an MR number or a DOI ("strong"),
or when their titles are (nearly) identical and they share an author ("title").  Title
matches are not made between parts of a series ("... I" / "... II"), an erratum and its
paper, or different editions of a book.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from rapidfuzz import fuzz

from . import latex
from .bibfile import Entry, parse_entry, set_field_raw

_SPECIAL = re.compile(r"\b(erratum|errata|correction|corrigendum|addendum|reply|comment|comments)\b")
_NUMERAL = re.compile(r"\b(i{1,3}|iv|vi{0,3}|ix|x|\d+)\b")
CARRY = ("file", "groups", "keywords", "doi", "url")


@dataclass
class DupGroup:
    keys: list[str]
    reasons: list[str]
    keep: str            # recommended entry to keep
    strong: bool         # found through an identifier (arXiv id / MR number / DOI)


def _doi(e: Entry) -> str:
    d = e.get("doi").strip().lower()
    return re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", d)


def _title(e: Entry) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", latex.normalize(e.title)))


def _names(e: Entry) -> set[str]:
    return {latex.normalize(n).split()[-1] for n in e.last_names if latex.normalize(n).split()}


def _year(e: Entry) -> int | None:
    m = re.search(r"\d{4}", e.year)
    return int(m.group(0)) if m else None


def same_work_by_title(a: Entry, b: Entry) -> bool:
    ta, tb = _title(a), _title(b)
    if len(ta) < 12 or len(tb) < 12 or fuzz.ratio(ta, tb) < 92:
        return False
    if not (_names(a) & _names(b)):
        return False
    if set(_NUMERAL.findall(ta)) != set(_NUMERAL.findall(tb)):
        return False                                   # "... I" vs "... II"
    if bool(_SPECIAL.search(ta)) != bool(_SPECIAL.search(tb)):
        return False                                   # erratum vs paper
    ea, eb = a.get("edition").strip(), b.get("edition").strip()
    if ea and eb and ea != eb:
        return False                                   # book editions
    if a.type.lower() == "book" and b.type.lower() == "book":
        ya, yb = _year(a), _year(b)
        if ya and yb and abs(ya - yb) > 2:
            return False
    return True


def rank(e: Entry, status: dict[str, str]) -> tuple:
    """Higher is better to keep: published (MR), has a file, has a journal, more fields."""
    return (bool(e.mrnumber), status.get(e.key) == "ok", bool(e.get("journal") or e.get("publisher")),
            len(e.fields))


def _ids(e: Entry) -> dict[str, set[str]]:
    return {t: {v} if v else set() for t, v in (("arxiv", e.arxiv_id), ("mr", e.mrnumber), ("doi", _doi(e)))}


def find_groups(entries: list[Entry], status: dict[str, str]) -> list[DupGroup]:
    parent = {e.key: e.key for e in entries}
    ids = {e.key: _ids(e) for e in entries}      # per cluster root: identifiers present
    reasons: dict[frozenset, str] = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def conflict(ra: str, rb: str) -> bool:
        """Different MR numbers / DOIs / arXiv ids: different publications (e.g. two papers
        with the same title, or a book and its reprint)."""
        return any(ids[ra][t] and ids[rb][t] and not (ids[ra][t] & ids[rb][t]) for t in ids[ra])

    def union(a: str, b: str, why: str):
        ra, rb = find(a), find(b)
        if ra == rb or (why == "same title" and conflict(ra, rb)):
            return
        reasons[frozenset((a, b))] = why
        parent[ra] = rb
        for t in ids[rb]:
            ids[rb][t] |= ids[ra][t]

    # identifiers
    for label, keyf in (("same arXiv id", lambda e: e.arxiv_id), ("same MR number", lambda e: e.mrnumber),
                        ("same DOI", _doi)):
        seen: dict[str, str] = {}
        for e in entries:
            v = keyf(e)
            if not v:
                continue
            if v in seen:
                union(seen[v], e.key, label)
            else:
                seen[v] = e.key
    # titles: compare within the same first author, plus identical titles across authors
    by_author: dict[str, list[Entry]] = defaultdict(list)
    by_title: dict[str, list[Entry]] = defaultdict(list)
    for e in entries:
        names = [latex.normalize(n).split()[-1] for n in e.last_names[:1] if latex.normalize(n).split()]
        by_author[names[0] if names else ""].append(e)
        if _title(e):
            by_title[_title(e)].append(e)
    pairs = []
    for bucket in by_author.values():
        for i, a in enumerate(bucket):
            for b in bucket[i + 1:]:
                pairs.append((a, b))
    for bucket in by_title.values():
        for i, a in enumerate(bucket):
            for b in bucket[i + 1:]:
                pairs.append((a, b))
    for a, b in pairs:
        if find(a.key) != find(b.key) and same_work_by_title(a, b):
            union(a.key, b.key, "same title")

    by_key = {e.key: e for e in entries}
    clusters: dict[str, list[str]] = defaultdict(list)
    for e in entries:
        clusters[find(e.key)].append(e.key)
    groups = []
    for keys in clusters.values():
        if len(keys) < 2:
            continue
        why = sorted({r for pair, r in reasons.items() if pair <= set(keys)})
        keep = max(keys, key=lambda k: (rank(by_key[k], status), -keys.index(k)))
        groups.append(DupGroup(keys, why, keep, any(r != "same title" for r in why)))
    groups.sort(key=lambda g: (not g.strong, by_key[g.keys[0]].start))
    return groups


def _merge_list(a: str, b: str) -> str:
    items = [x.strip() for x in re.split(r"[,;]", a) if x.strip()]
    for x in re.split(r"[,;]", b):
        if x.strip() and x.strip() not in items:
            items.append(x.strip())
    return ", ".join(items)


def merged_raw(keep: Entry, others: list[Entry], status: dict[str, str]) -> str:
    """The kept entry, completed with what only the others have (file, groups, doi, url), and with
    the arXiv id of a merged preprint as ``eprint = {<id>}`` / ``archiveprefix = {arXiv}``, wherever
    the preprint had it (eprint, key, note, url) and without version or "arXiv:" prefix."""
    raw = keep.raw
    e = keep
    if not keep.arxiv_id:
        src = next((o for o in others if o.arxiv_id), None)
        if src is not None:
            for name, val in (("eprint", src.arxiv_id), ("archiveprefix", "arXiv"),
                              ("primaryclass", src.get("primaryclass"))):
                if val and not e.get(name):
                    raw = set_field_raw(e, name, val)
                    e = parse_entry(raw)
    for o in others:
        for name in CARRY:
            val = o.get(name)
            if not val:
                continue
            cur = e.get(name)
            if name in ("groups", "keywords") and cur:
                new = _merge_list(cur, val)
                if new != cur:
                    raw = set_field_raw(e, name, new)
            elif name == "file":
                if status.get(keep.key) != "ok" and status.get(o.key) == "ok":
                    raw = set_field_raw(e, name, val)
            elif not cur:
                raw = set_field_raw(e, name, val)
            e = parse_entry(raw)
    return raw
