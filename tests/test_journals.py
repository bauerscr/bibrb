import os
import shutil

import pytest

from bibrb import journals as J
from bibrb.bibfile import BibFile, parse_entry
from bibrb.config import Config
from bibrb.core import Core


def test_iso4():
    assert J.iso4("Comm. Math. Phys.") == "Commun. Math. Phys."
    assert J.iso4("J. Statist. Phys.") == "J. Stat. Phys."
    assert J.iso4("Ann. of Math. (2)") == "Ann. Math."
    assert J.iso4("Bull. Amer. Math. Soc. (N.S.)") == "Bull. Am. Math. Soc."
    assert J.iso4("Ann. Inst. H. Poincaré Probab. Statist.") == "Ann. Inst. Henri Poincaré Probab. Stat."
    assert J.iso4("Comm. Partial Differential Equations") == "Commun. Partial Differ. Equ."
    assert J.iso4("Adv. in Appl. Math.") == "Adv. Appl. Math."
    assert J.iso4("J. Phys. A") == "J. Phys. A"
    assert J.iso4("Communications in Mathematical Physics") == "Communications in Mathematical Physics"


def test_same_journal():
    assert J.same_journal("J. Stat. Phys.", "J. Statist. Phys.")
    assert J.same_journal("Journal of Statistical Physics", "J. Stat. Phys.")
    assert J.same_journal("Nuclear Physics B", "Nuclear Phys. B")
    assert not J.same_journal("Ann. Physics", "Ann. Physik (8)")
    assert not J.same_journal("J. Phys. A", "J. Phys. B")
    assert not J.same_journal("Phys. Rev. Lett.", "Phys. Rev.")
    assert not J.same_journal("Comm. Math. Phys.", "Comm. Pure Appl. Math.")


def E(k, j, fj=""):
    f = f", fjournal = {{{fj}}}" if fj else ""
    return parse_entry(f"@Article{{{k}, title = {{T}}, journal = {{{j}}}{f}}}")


def test_groups_and_recommendation():
    es = [E("a", "Comm. Math. Phys."), E("b", "Comm. Math. Phys."), E("c", "Commun. Math. Phys."),
          E("d", "Communications in Mathematical Physics"),
          E("e", "Ann. Physics", "Annals of Physics"), E("f", "Ann. Phys."),
          E("g", "Ann. Physik (8)", "Annalen der Physik (8)"),
          E("h", "Invent. Math.")]
    gs = {g.target: g for g in J.find_groups(es)}
    cmp = gs["Commun. Math. Phys."]
    assert set(cmp.variants) == {"Comm. Math. Phys.", "Commun. Math. Phys.", "Communications in Mathematical Physics"}
    assert cmp.n_change == 3
    # Annals of Physics and Annalen der Physik must not be merged
    assert not any({"Ann. Physics", "Ann. Physik (8)"} <= set(g.variants) for g in gs.values())
    assert "Invent. Math." not in gs                       # already uniform: no group
    # user preference wins over ISO 4
    gs = {g.target: g for g in J.find_groups(es, ["Comm. Math. Phys."])}
    assert "Comm. Math. Phys." in gs


BIB = r"""@Article{a,
  title   = {A},
  journal = {Comm. Math. Phys.},
}

@Article{b,
  title   = {B},
  journal = {Communications in Mathematical Physics},
}

@Article{c,
  title   = {C},
  journal = {Ann. Henri Poincar{\'e}},
}

@Article{d,
  title   = {D},
  journal = {Annales Henri Poincaré},
}
"""


def test_core_uniformize(tmp_path):
    (tmp_path / "papers.bib").write_text(BIB)
    core = Core(Config(library=str(tmp_path), folders=[]))
    gs = core.journal_groups()
    assert {g.target for g in gs} == {"Commun. Math. Phys.", "Ann. Henri Poincaré"}
    n = core.uniformize([(g, g.target) for g in gs])
    assert n == 3
    by = core.bib.by_key
    assert by["a"].get("journal") == "Commun. Math. Phys."
    assert by["b"].get("journal") == "Commun. Math. Phys."
    assert by["b"].get("fjournal") == "Communications in Mathematical Physics"   # full name kept
    assert by["d"].get("journal") == r"Ann. Henri Poincar{\'e}"                  # existing spelling reused
    assert "fjournal" not in by["a"].fields
    assert core.journal_groups() == []


REAL = os.path.expanduser("~/Literature/papers.bib")


@pytest.mark.skipif(not os.path.exists(REAL), reason="no real bib")
def test_real_uniformize_all(tmp_path):
    shutil.copy(REAL, tmp_path / "papers.bib")
    core = Core(Config(library=str(tmp_path), folders=[]))
    before = {e.key: e.raw for e in core.bib.entries}
    gs = core.journal_groups()
    n = core.uniformize([(g, g.target) for g in gs])
    assert n == sum(g.n_change for g in gs)
    assert core.journal_groups() == []
    b = BibFile(str(tmp_path / "papers.bib"))
    assert not b.errors and len(b.entries) == len(before)
    changed = [k for k, raw in before.items() if b.by_key[k].raw != raw]
    assert len(changed) == n
    # only journal / fjournal lines differ
    for k in changed:
        keep = lambda raw: [ln.rstrip().rstrip(",") for ln in raw.splitlines()
                            if not ln.lstrip().lower().startswith(("journal", "fjournal"))]
        old, new = keep(before[k]), keep(b.by_key[k].raw)
        assert old == new, k


def test_abbreviated_and_subtitles():
    assert J.is_abbreviated("Probab. Theory Related Fields")
    assert not J.is_abbreviated("Physics Letters. A")   # spelled out (subtitle A)
    assert J.same_journal("Physics Letters. A", "Phys. Lett. A")
    assert not J.is_abbreviated("Annales Henri Poincaré. A Journal of Theoretical and Mathematical Physics")
    assert J.same_journal("Annales Henri Poincaré. A Journal of Theoretical and Mathematical Physics", "Ann. Henri Poincaré")
    assert J.same_journal("International Mathematics Research Notices. IMRN", "Int. Math. Res. Not.")
    assert not J.is_abbreviated("American Mathematical Society. Bulletin. New Series")
    assert J.is_abbreviated("J. Statist. Phys.") and J.is_abbreviated("J. Theoret. Probab.")
