import os

import pytest

from bibrb import filters as F
from bibrb.bibfile import BibFile, parse_entry


def E(raw):
    return parse_entry(raw)


A = E(r"@Article{a, author = {M{\"u}ller, Stefan and Bauerschmidt, Roland}, title = {T1}, journal = {Comm. Math. Phys.}, year = {2020}}")
B = E(r"@Article{b, author = {Bauerschmidt, Roland}, title = {T2}, journal = {J. Statist. Phys.}, year = {1980/81}}")
C = E(r"@Article{c, author = {Adams, S.}, title = {T3}, journal = {J. Stat. Phys.}, fjournal = {Journal of Statistical Physics}, year = {2015}}")
D = E(r"@Misc{d, author = {Zeitouni, Ofer}, title = {T4}}")


def test_split_fields():
    assert F.split_fields("au:A B y:2020 j:Comm. Math. Phys.") == [("au", "A B"), ("y", "2020"), ("j", "Comm. Math. Phys.")]
    assert F.split_fields("author:X journal:Y") == [("au", "X"), ("j", "Y")]


def test_parse_and_describe_roundtrip():
    for s in ["au:Muller au:Bauerschmidt", "y:2020", "y:2015-2020", "y:2020-", "y:-1990",
              "au:Adams y:2010-2020 j:J. Stat. Phys. j:J. Statist. Phys."]:
        f = F.Filter.parse(s)
        assert F.Filter.parse(f.describe()) == f
    assert F.Filter.parse("au:Müller, Bauerschmidt").authors == ["Müller", "Bauerschmidt"]
    with pytest.raises(ValueError):
        F.Filter.parse("y:20x0")
    with pytest.raises(ValueError):
        F.Filter.parse("bauerschmidt")   # no field
    assert not F.Filter.parse("").active


def test_matches():
    m = lambda s, *es: [e.key for e in es if F.Filter.parse(s).matches(e)]
    assert m("au:muller", A, B, C) == ["a"]                   # accent-insensitive
    assert m("au:Bauer", A, B, C) == ["a", "b"]               # prefix of last name
    assert m("au:Bauerschmidt au:Muller", A, B) == ["a"]      # all authors must match
    assert m("y:1980", A, B, C, D) == ["b"]                   # 1980/81 -> 1980
    assert m("y:2015-", A, B, C, D) == ["a", "c"]
    assert m("y:-2015", A, B, C, D) == ["b", "c"]             # no-year entries excluded
    assert m("j:J. Stat. Phys.", A, B, C) == ["b", "c"]               # variants merge
    assert m("j:statistical physics", A, B, C) == ["c"]       # fjournal also searched


def test_sort():
    es = [D, C, B, A]
    assert [e.key for e in F.sort_entries(es, ("author", False))] == ["c", "b", "a", "d"]
    assert [e.key for e in F.sort_entries(es, ("year", False))] == ["b", "c", "a", "d"]   # no year last
    assert [e.key for e in F.sort_entries(es, ("year", True))] == ["a", "c", "b", "d"]
    assert F.parse_sort("y") == ("year", False)
    assert F.parse_sort("year desc") == ("year", True)
    assert F.parse_sort("auth") == ("author", False)
    assert F.parse_sort("default") is None
    with pytest.raises(ValueError):
        F.parse_sort("title")


def test_sort_same_author_by_year():
    x = E("@Misc{x, author = {Bauerschmidt, R.}, title = {Z}, year = {2021}}")
    y = E("@Misc{y, author = {Bauerschmidt, R.}, title = {A}, year = {2019}}")
    assert [e.key for e in F.sort_entries([x, y], ("author", False))] == ["y", "x"]


def test_complete():
    j = F.journal_counts([A, B, C])
    a = F.author_counts([A, B, C])
    labels = lambda arg: [c[0] for c in F.complete(arg, j, a)]
    assert labels("j:stat")[:2] == ["J. Statist. Phys.", "J. Stat. Phys."] or \
        labels("j:stat")[:2] == ["J. Stat. Phys.", "J. Statist. Phys."]
    assert labels("j:comm")[0] == "Comm. Math. Phys."
    assert dict((c[0], c[1]) for c in F.complete("au:X j:comm", j, a))["Comm. Math. Phys."] == "au:X j:Comm. Math. Phys. "
    assert labels("au:bau")[0] == "Bauerschmidt"
    assert dict((c[0], c[1]) for c in F.complete("au:Adams, bau", j, a))["Bauerschmidt"] == "au:Adams, Bauerschmidt "
    assert labels("")[:3] == ["au:", "y:", "j:"]


REAL = os.path.expanduser("~/Literature/papers.bib")


@pytest.mark.skipif(not os.path.exists(REAL), reason="no real bib")
def test_real_journal_completion():
    b = BibFile(REAL)
    j = F.journal_counts(b.entries)
    top = [c[0] for c in F.complete("j:comm math", j, F.author_counts(b.entries))]
    assert top[0] in ("Comm. Math. Phys.", "Commun. Math. Phys.")   # whichever spelling the file uses


def test_journal_variants():
    assert F.journal_matches("J. Stat. Phys.", "J. Statist. Phys.")
    assert F.journal_matches("Comm. Math. Phys.", "Commun. Math. Phys.")
    assert not F.journal_matches("Math. Phys.", "Comm. Math. Phys.")
    assert not F.journal_matches("J. Math.", "J. Math. Phys.")
    assert F.journal_matches("statistical physics", "J. Stat. Phys.", "Journal of Statistical Physics")


def test_journal_full_names():
    assert F.journal_matches("Comm. Math. Phys.", "Communications in Mathematical Physics")
    assert not F.journal_matches("Comm. Math. Phys.", "Comm. Pure Appl. Math.")
