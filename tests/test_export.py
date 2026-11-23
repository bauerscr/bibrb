import os
import re
import shutil
import subprocess

import pytest

from bibrb.config import Config
from bibrb.core import Core
from bibrb.export import abbr_part, export_text

BIB = r"""@Article{MR1,
  author     = {Newman, Charles M. and Jean-Pierre Eckmann and Horv{\'a}th, {\'A}kos G.},
  title      = {A theorem},
  journal    = {Comm. Math. Phys.},
  year       = {1983},
  issn       = {0010-3616},
  file       = {:papers/x.pdf:PDF},
  groups     = {RG},
  urldate    = {2020-01-01},
  crossref   = {@article {MR2, AUTHOR = {X}}},
  url        = {https://a.org/x\_y},
}

@Misc{2609.28091,
  author        = {Doe, Jane},
  title         = {Preprint},
  eprint        = {2609.28091},
  archiveprefix = {arXiv},
}

@Book{B,
  editor    = {Smith, John},
  title     = {Book},
  publisher = {Springer, Heidelberg},
  crossref  = {MR1},
}
"""


def test_abbr_part():
    assert abbr_part("Roland") == "R."
    assert abbr_part("Jean-Pierre") == "J.-P."
    assert abbr_part("M.") == "M."
    assert abbr_part("{\\'A}kos") == "{\\'A}."
    assert abbr_part("\\'Akos") == "\\'A."


def test_export_text():
    out, r = export_text(BIB)
    assert r.entries == 3
    assert 'author = "Newman, C.M. and Eckmann, J.-P. and Horv{\\\'a}th, {\\\'A}.G."' in out
    assert 'journal = "Commun. Math. Phys."' in out
    for f in ("issn", "file", "groups", "urldate"):
        assert re.search(rf"^\s*{f} =", out, re.M | re.I) is None, f
    assert "@article {MR2" not in out                 # broken crossref dropped
    assert 'crossref = "MR1"' in out                    # valid crossref kept
    assert 'note = "Preprint, arXiv:2609.28091"' in out
    assert 'url = "https://a.org/x\\_y"' in out       # pybtex doubles the backslash in urls; one is removed
    assert 'publisher = "Springer"' in out
    assert 'editor = "Smith, John"' in out              # editors are not abbreviated
    assert not re.search(r",\n}", out)                  # no dangling commas


def test_core_export(tmp_path):
    (tmp_path / "papers.bib").write_text(BIB)
    cfg = Config(library=str(tmp_path), folders=[], export_file="out/refs.bib",
                 export_run='cp "$BIBRB_EXPORT_FILE" copy.bib && echo copied')
    (tmp_path / "out").mkdir()
    code, msg = Core(cfg).export()
    assert code == 0 and "3 entries" in msg and "copied" in msg
    a, b = (tmp_path / "out/refs.bib").read_text(), (tmp_path / "copy.bib").read_text()
    assert a == b and "Commun. Math. Phys." in a
    code, msg = Core(cfg).export()
    assert "unchanged" in msg
    cfg.export_run = "exit 3"
    code, msg = Core(cfg).export()
    assert code == 3 and "exit code 3" in msg


LIT = os.path.expanduser("~/Literature")


@pytest.mark.skipif(not os.path.exists(f"{LIT}/utils/make-all-bibtex"), reason="no original script")
def test_matches_original_script(tmp_path):
    """Run utils/make-all-bibtex on a copy; outputs agree up to the documented fixes."""
    (tmp_path / "utils").mkdir()
    shutil.copy(f"{LIT}/papers.bib", tmp_path)
    for f in ("make-all-bibtex", "format-bibtex.py"):
        shutil.copy(f"{LIT}/utils/{f}", tmp_path / "utils")
    subprocess.run(["sh", "utils/make-all-bibtex"], cwd=tmp_path, check=True, capture_output=True)
    theirs = (tmp_path / "all.bib").read_text()
    mine, _ = export_text((tmp_path / "papers.bib").read_text())
    strip = lambda t: [ln.rstrip(",") for ln in t.splitlines()]
    a, b = strip(theirs), strip(mine)
    only_theirs = [ln for ln in a if ln not in set(b)]
    only_mine = [ln for ln in b if ln not in set(a)]
    assert all("crossref" in ln for ln in only_mine if "author" not in ln), only_mine
    assert len(only_theirs) <= 5 and len(only_mine) <= 6, (only_theirs, only_mine)
