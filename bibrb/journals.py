"""Find variant spellings of the same journal and recommend one name per journal.

Recommendation style is ISO 4 (as used by e.g. Springer / zbMATH): MathSciNet
abbreviations are rewritten word by word (Comm. -> Commun., Statist. -> Stat.,
Amer. -> Am., ...), series markers such as "(2)" are dropped.  Users can pin
preferred names with ``journal_names`` in the config.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import latex
from .filters import journal_of, words

_SMALL = {"in", "of", "the", "and", "for", "on", "de", "et", "fur", "di", "und", "der", "des", "du", "la", "le"}

# MathSciNet / spelled-out word  ->  ISO 4 abbreviation (applied to abbreviated names only)
ISO4_WORDS = {
    "Comm.": "Commun.", "Communications": "Commun.",
    "Statist.": "Stat.", "Statistics": "Stat.", "Statistical": "Stat.",
    "Amer.": "Am.", "American": "Am.",
    "Nuclear": "Nucl.", "Theoret.": "Theor.", "Theoretical": "Theor.",
    "Related": "Relat.", "Differential": "Differ.", "Equations": "Equ.",
    "Physics": "Phys.", "Physical": "Phys.", "Mathematical": "Math.", "Mathematics": "Math.",
    "Probability": "Probab.", "Analysis": "Anal.", "Applied": "Appl.", "Advances": "Adv.",
    "Annals": "Ann.", "Journal": "J.", "Review": "Rev.", "Reviews": "Rev.", "Letters": "Lett.",
    "Stochastic": "Stoch.", "Structures": "Struct.", "Combin.": "Comb.", "Ergodic": "Ergod.",
    "Dynam.": "Dyn.", "Systems": "Syst.", "Rational": "Ration.", "Cambridge": "Camb.",
    "Israel": "Isr.", "Canad.": "Can.", "Modern": "Mod.", "Progr.": "Prog.", "London": "Lond.",
    "Mountain": "Mt.", "Roy.": "R.", "Proceedings": "Proc.", "Transactions": "Trans.",
    "Society": "Soc.", "Institute": "Inst.", "Functional": "Funct.", "Geometry": "Geom.",
}
_PHRASES = [
    (re.compile(r"\bH\. Poincaré"), "Henri Poincaré"),
    (re.compile(r"\s*\([^)]*\)\s*$"), ""),          # series markers: (2), (N.S.), (JEMS), (Grenoble)
]


def is_abbreviated(name: str) -> bool:
    """'Probab. Theory Related Fields' yes; 'Annales Henri Poincaré. A Journal of ...' no."""
    toks = [t for t in re.sub(r"\([^)]*\)", "", name).split() if t.lower() not in _SMALL]
    abbr = sum(t.endswith(".") and len(t) <= 7 for t in toks)   # 'Probab.' yes, 'Society.' no
    return bool(toks) and abbr >= max(1, len(toks) / 4)


def iso4(name: str) -> str:
    """Best-effort ISO 4 form of an abbreviated journal name.  Full names are returned unchanged."""
    if not is_abbreviated(name):
        return name
    s = name
    for rx, rep in _PHRASES:
        s = rx.sub(rep, s)
    toks = [ISO4_WORDS.get(t, t) for t in s.split()]
    toks = [t for t in toks if t.lower() not in _SMALL or t == toks[0]]
    return " ".join(toks)


def _key(name: str) -> list[str]:
    return [w for w in words(iso4(name)) if w not in _SMALL]


def _toks(name: str) -> list[str]:
    """Significant words of the name as written; abbreviations keep their trailing dot."""
    name = _PHRASES[1][0].sub("", name)
    toks = re.findall(r"[^\W_]+\.?", latex.strip_accents(name).lower())
    return [t for t in toks if t not in _SMALL]


def _compat(x: str, y: str) -> bool:
    if x.rstrip(".") == y.rstrip("."):
        return True
    # only an abbreviation may stand for a longer word: 'stat.' ~ 'statist.', 'phys.' ~ 'physics'
    return (x.endswith(".") and y.startswith(x[:-1])) or (y.endswith(".") and x.startswith(y[:-1]))


def same_journal(a: str, b: str) -> bool:
    """'J. Stat. Phys.' ~ 'J. Statist. Phys.' ~ 'Journal of Statistical Physics', but
    'Ann. Physics' !~ 'Ann. Physik' (two full words that differ).  For spelled-out names a
    subtitle is ignored: 'Annales Henri Poincaré. A Journal of ...' ~ 'Ann. Henri Poincaré'."""
    return any(_same(x, y) for x in _forms(a) for y in _forms(b))


def _forms(name: str) -> list[str]:
    if not is_abbreviated(name) and ". " in name:
        return [name, name.split(". ")[0]]
    return [name]


def _same(a: str, b: str) -> bool:
    ka, kb = _key(a), _key(b)
    if ka and ka == kb:
        return True
    ta, tb = _toks(a), _toks(b)
    return bool(ta) and len(ta) == len(tb) and all(_compat(x, y) for x, y in zip(ta, tb))


def _full_compat(x: str, y: str) -> bool:
    """Full names (already word-normalised) of the same journal, e.g. 'physics letters b' and
    'physics letters b particle physics nuclear physics and cosmology'."""
    return x.startswith(y) or y.startswith(x)


@dataclass
class Group:
    variants: Counter                      # display name -> number of entries
    target: str                            # recommended name
    keys: dict[str, list[str]] = field(default_factory=dict)  # display name -> entry keys
    raw: dict[str, str] = field(default_factory=dict)          # display name -> raw BibTeX value

    @property
    def n_change(self) -> int:
        return sum(c for v, c in self.variants.items() if v != self.target)

    @property
    def label(self) -> str:
        return self.target


def find_groups(entries, preferred: list[str] | None = None) -> list[Group]:
    """Groups of journal names that need uniformizing (several variants, or one non-ISO name)."""
    preferred = preferred or {}
    counts: Counter = Counter()
    keys: dict[str, list[str]] = defaultdict(list)
    raw: dict[str, str] = {}
    fj: dict[str, set[str]] = defaultdict(set)
    for e in entries:
        j = journal_of(e)
        if not j:
            continue
        counts[j] += 1
        keys[j].append(e.key)
        raw.setdefault(j, e.get("journal"))
        if e.get("fjournal"):
            fj[" ".join(words(e.get("fjournal")))].add(j)

    names = list(counts)
    parent = {n: n for n in names}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    full: dict[str, set[str]] = {n: set() for n in names}   # root -> known full names
    for f, js in fj.items():
        for j in js:
            full[j].add(f)

    def union(a, b, check=True):
        ra, rb = find(a), find(b)
        if ra == rb:
            return
        if check and full[ra] and full[rb] and not any(_full_compat(x, y) for x in full[ra] for y in full[rb]):
            return            # known to be different journals (e.g. Annals of Physics / Annalen der Physik)
        parent[ra] = rb
        full[rb] |= full[ra]

    for same in fj.values():                       # same full name (MathSciNet fjournal)
        same = list(same)
        for o in same[1:]:
            union(same[0], o, check=False)
    for i, a in enumerate(names):                   # abbreviation-compatible names
        for b in names[i + 1:]:
            if same_journal(a, b):
                union(a, b)

    clusters: dict[str, list[str]] = defaultdict(list)
    for n in names:
        clusters[find(n)].append(n)

    by_target: dict[str, list[str]] = defaultdict(list)   # clusters with the same recommendation merge
    for members in clusters.values():
        by_target[_recommend(members, counts, preferred)] += members

    groups = []
    for target, members in by_target.items():
        variants = Counter({m: counts[m] for m in members})
        if len(members) == 1 and members[0] == target:
            continue
        groups.append(Group(variants, target, {m: keys[m] for m in members}, {m: raw[m] for m in members}))
    groups.sort(key=lambda g: -sum(g.variants.values()))
    return groups


def _recommend(members: list[str], counts: Counter, preferred: list[str]) -> str:
    for p in preferred:
        if p in members or any(same_journal(p, m) for m in members):
            return p
    abbrev = [m for m in members if is_abbreviated(m)] or members
    best = max(abbrev, key=lambda m: (counts[m], -len(m)))
    target = iso4(best)
    # prefer the spelling of an existing variant that is already in that form
    for m in members:
        if words(m) == words(target):
            return m
    return target


def plan(group: Group, target: str) -> dict[str, str]:
    """old display name -> new raw BibTeX value."""
    new_raw = group.raw.get(target) or latex.to_latex(target)
    return {v: new_raw for v in group.variants if v != target}
