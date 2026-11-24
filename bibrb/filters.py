"""Library filters (author / year / journal) and sort orders.

Filter syntax (fields can repeat, values may contain spaces and run up to the
next field):

    au:Bauerschmidt au:Bodineau  y:2020-2024  j:Comm. Math. Phys.

* ``au:``  every author term must match (co-authors); a term matches the start of a last name
* ``y:``   2020   2020-2024   2020-   -1990
* ``j:``   several journals are OR-ed (useful for variants like J. Stat. Phys. / J. Statist. Phys.)
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from . import latex

FIELD_RE = re.compile(r"(?:^|(?<=\s))(au|a|author|y|year|j|journal|g|group|groups):", re.I)
CANON = {"au": "au", "a": "au", "author": "au", "y": "y", "year": "y", "j": "j", "journal": "j",
         "g": "g", "group": "g", "groups": "g"}


def groups_of(e) -> list[str]:
    """The entry's groups (JabRef: comma separated)."""
    return [g.strip() for g in re.split(r"[,;]", e.get("groups")) if g.strip()]


def split_fields(arg: str) -> list[tuple[str, str]]:
    """'au:A B y:2020 j:Comm. Math. Phys.' -> [('au','A B'), ('y','2020'), ('j','Comm. Math. Phys.')]"""
    out = []
    ms = list(FIELD_RE.finditer(arg))
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else len(arg)
        out.append((CANON[m.group(1).lower()], arg[m.end():end].strip()))
    return out


def words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", latex.normalize(s))


_SMALL = {"in", "of", "the", "and", "for", "on", "de", "et", "fur", "di"}


def journal_matches(term: str, journal: str, fjournal: str = "") -> bool:
    """Abbreviation-aware journal match.

    * word-wise prefixes, same number of (non-small) words:
      'J. Stat. Phys.' ~ 'J. Statist. Phys.',  'Comm. Math. Phys.' ~ 'Communications in Mathematical Physics'
    * a phrase contained in an unabbreviated name: 'statistical physics' ~ 'Journal of Statistical Physics'
    """
    t = [w for w in words(term) if w not in _SMALL]
    if not t:
        return True
    for name in (journal, fjournal):
        allw = words(name)
        j = [w for w in allw if w not in _SMALL]
        if not j:
            continue
        if len(t) == len(j) and all(b.startswith(a) for a, b in zip(t, j)):
            return True
        if "." not in name and (" " + " ".join(words(term)) + " ") in (" " + " ".join(allw) + " "):
            return True
    return False


def _prefix_subsequence(t: list[str], j: list[str]) -> bool:
    i = 0
    for w in j:
        if i < len(t) and w.startswith(t[i]):
            i += 1
    return i == len(t)


def year_of(e) -> int | None:
    m = re.search(r"\d{4}", e.year)
    return int(m.group(0)) if m else None


def journal_of(e) -> str:
    if "journal" not in e._cache:
        e._cache["journal"] = latex.to_text(e.get("journal"))
    return e._cache["journal"]


def _norm_names(e) -> str:
    r = e._cache.get("normnames")
    if r is None:
        r = e._cache["normnames"] = [latex.normalize(n) for n in e.last_names]
    return r


@dataclass
class Filter:
    authors: list[str] = field(default_factory=list)
    journals: list[str] = field(default_factory=list)
    groups: list[str] = field(default_factory=list)
    year_lo: int | None = None
    year_hi: int | None = None

    @classmethod
    def parse(cls, arg: str) -> "Filter":
        f = cls()
        fields = split_fields(arg)
        if arg.strip() and not fields:
            raise ValueError("use au:name  y:2020-2024  j:journal  g:group")
        for k, v in fields:
            if not v:
                continue
            if k == "au":
                f.authors += [a.strip() for a in re.split(r"[,;]| and ", v) if a.strip()]
            elif k == "j":
                f.journals.append(v)
            elif k == "g":
                f.groups.append(v)
            elif k == "y":
                m = re.fullmatch(r"(\d{4})?\s*(-|–|\.\.)?\s*(\d{4})?", v)
                if not m or not (m.group(1) or m.group(3)):
                    raise ValueError(f"bad year {v!r}: use 2020, 2020-2024, 2020- or -1990")
                lo, dash, hi = m.groups()
                f.year_lo = int(lo) if lo else None
                f.year_hi = int(hi) if hi else (None if dash else f.year_lo)
        return f

    @property
    def active(self) -> bool:
        return bool(self.authors or self.journals or self.groups or self.year_lo or self.year_hi)

    def matches(self, e) -> bool:
        if self.year_lo or self.year_hi:
            y = year_of(e)
            if y is None or (self.year_lo and y < self.year_lo) or (self.year_hi and y > self.year_hi):
                return False
        if self.authors:
            names = _norm_names(e)
            for a in self.authors:
                t = latex.normalize(a)
                if not any(n.startswith(t) or (" " + t) in (" " + n) for n in names):
                    return False
        if self.journals:
            j, fj = journal_of(e), e.get("fjournal")
            if not any(journal_matches(x, j, fj) for x in self.journals):
                return False
        if self.groups:                       # whole group names; all must match
            mine = {latex.normalize(g) for g in groups_of(e)}
            if not all(latex.normalize(g) in mine for g in self.groups):
                return False
        return True

    def describe(self) -> str:
        """Round-trips through parse()."""
        parts = [f"au:{a}" for a in self.authors]
        if self.year_lo or self.year_hi:
            if self.year_lo == self.year_hi:
                parts.append(f"y:{self.year_lo}")
            else:
                parts.append(f"y:{self.year_lo or ''}-{self.year_hi or ''}")
        parts += [f"j:{j}" for j in self.journals]
        parts += [f"g:{g}" for g in self.groups]
        return " ".join(parts)


# ------------------------------------------------------------------- sorting
SORTS = {
    "author": "first author's last name, then year",
    "author desc": "last name Z→A, then year",
    "year": "year (oldest first), then last name",
    "year desc": "year (newest first), then last name",
    "default": "relevance when searching, newest additions first otherwise",
}


def parse_sort(arg: str) -> tuple[str, bool] | None:
    """'author' | 'year desc' | 'year-' | 'default' -> (key, descending) or None for default."""
    a = arg.strip().lower()
    desc = a.endswith(("desc", "-", "↓"))
    a = re.sub(r"\s*(desc|asc|-|↓|↑)$", "", a).strip()
    for k in ("author", "year", "default"):
        if a and k.startswith(a):
            return None if k == "default" else (k, desc)
    if a in ("name", "lastname", "last", "au"):
        return ("author", desc)
    if a in ("y", "date"):
        return ("year", desc)
    raise ValueError("use /sort author | year | year desc | default")


def describe_sort(s: tuple[str, bool] | None) -> str:
    if s is None:
        return "default"
    return s[0] + (" desc" if s[1] else "")


def sort_entries(entries: list, s: tuple[str, bool]) -> list:
    key, desc = s
    BIG = 99999

    def name_key(e):
        return tuple(_norm_names(e)) or ("~",)

    def year_key(e):
        return year_of(e) or (0 if desc else BIG)  # entries without year go last

    if key == "author":
        res = sorted(entries, key=lambda e: (year_key(e), latex.normalize(e.title)))
        res.sort(key=name_key, reverse=desc)
    else:
        res = sorted(entries, key=lambda e: (name_key(e), latex.normalize(e.title)))
        res.sort(key=year_key, reverse=desc)
    return res


# --------------------------------------------------------------- completion
def journal_counts(entries) -> Counter:
    return Counter(j for j in (journal_of(e) for e in entries) if j)


def author_counts(entries) -> Counter:
    return Counter(n for e in entries for n in e.last_names if n)


def group_counts(entries) -> Counter:
    return Counter(g for e in entries for g in groups_of(e))


def complete(arg: str, journals: Counter, authors: Counter, limit: int = 60,
             groups: Counter | None = None) -> list[tuple[str, str, str]]:
    """Completions for the /filter argument.  Returns (label, new_arg, detail)."""
    ms = list(FIELD_RE.finditer(arg))
    out: list[tuple[str, str, str]] = []
    if ms:
        m = ms[-1]
        fld, partial = CANON[m.group(1).lower()], arg[m.end():]
        head = arg[:m.end()]
        p = latex.normalize(partial.strip())
        if fld == "j":
            pw = words(partial)
            cands = [(j, c) for j, c in journals.items() if _prefix_subsequence(pw, words(j))]
            cands.sort(key=lambda jc: (not (pw and words(jc[0])[0].startswith(pw[0])), -jc[1], jc[0]))
            out += [(j, head + j + " ", f"{c}") for j, c in cands[:limit]]
        elif fld == "au" and p and not partial.endswith(" "):
            cut = max(partial.rfind(","), partial.rfind(";"))
            pre = partial[: cut + 1] + " " if cut >= 0 else ""
            pl = latex.normalize(partial[cut + 1:].strip())
            cands = [(a, c) for a, c in authors.items() if latex.normalize(a).startswith(pl)]
            cands.sort(key=lambda ac: (-ac[1], ac[0]))
            out += [(a, head + pre + a + " ", f"{c}") for a, c in cands[:limit]]
        elif fld == "g":
            cands = [(g, c) for g, c in (groups or {}).items() if not p or p in latex.normalize(g)]
            cands.sort(key=lambda gc: (not latex.normalize(gc[0]).startswith(p), -gc[1], gc[0]))
            out += [(g, head + g + " ", f"{c}") for g, c in cands[:limit]]
        elif fld == "y" and not partial.strip():
            out.append(("2020  ·  2015-2020  ·  2020-  ·  -1990", "", "year or range"))
    sep = "" if not arg or arg.endswith(" ") else " "
    for f, help_ in (("au:", "author last name"), ("y:", "year or range"), ("j:", "journal (autocompletes)"),
                     ("g:", "group (autocompletes)")):
        out.append((f, arg + sep + f, help_))
    if not arg.strip():
        out.append(("clear", "", "remove all filters"))
    return out
