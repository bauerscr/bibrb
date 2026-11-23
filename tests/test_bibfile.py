import os
import shutil

import pytest

from bibrb.bibfile import BibFile, normalize_entry

SAMPLE = r"""% header

@Article{MR1,
  author     = {Newman, Charles M.},
  title      = {A general {FKG} theorem},
  year       = {1983},
  file       = {:papers/Newman.pdf:PDF},
}

@Unpublished{AKM,
Title                    = {{Strict convexity}},
Author                   = {{Adams}, S. and {Koteck{\'y}}, R.},
Note                     = {Preprint}
}

@book {MR5088010,
    AUTHOR = {Berestycki, Nathana\"el and Powell, Ellen},
     TITLE = {Gaussian free field and {L}iouville quantum
              gravity},
      YEAR = {2026},
      ISBN = {},
}

@Comment{jabref-meta: databaseType:bibtex;}
"""


@pytest.fixture
def bib(tmp_path):
    p = tmp_path / "t.bib"
    p.write_text(SAMPLE)
    return BibFile(str(p))


def test_parse(bib):
    assert [e.key for e in bib.entries] == ["MR1", "AKM", "MR5088010"]
    e = bib.by_key["MR1"]
    assert e.files == ["papers/Newman.pdf"]
    assert e.title == "A general FKG theorem"
    assert bib.by_key["AKM"].last_names == ["Adams", "Kotecký"]
    assert bib.by_key["MR5088010"].authors[0] == "Berestycki, Nathanaël"


def test_set_field_add_and_replace(bib):
    bib.set_field("AKM", "file", ":papers/x.pdf:PDF")
    raw = bib.by_key["AKM"].raw
    assert "Note                     = {Preprint},\nFile                     = {:papers/x.pdf:PDF}" in raw
    bib.set_field("MR1", "file", ":papers/y.pdf:PDF")
    assert bib.by_key["MR1"].files == ["papers/y.pdf"]
    bib.set_field("MR1", "file", None)
    assert "file" not in bib.by_key["MR1"].fields
    # everything outside the touched entries is unchanged
    assert bib.text.startswith("% header\n\n@Article{MR1,")
    assert bib.text.endswith("@Comment{jabref-meta: databaseType:bibtex;}\n")


def test_append(bib):
    bib.append_entry("@Misc{2609.1,\n  title = {X},\n}")
    assert bib.text.endswith("@Misc{2609.1,\n  title = {X},\n}\n\n@Comment{jabref-meta: databaseType:bibtex;}\n")
    assert os.path.exists(bib.path + ".bak")
    with pytest.raises(KeyError):
        bib.append_entry("@Misc{2609.1,\n  title = {X},\n}")


def test_delete(bib):
    bib.replace_entry("AKM", None)
    assert "AKM" not in bib.by_key and len(bib.entries) == 2


def test_normalize():
    raw = normalize_entry(r"""@book {MR5088010,
    AUTHOR = {Berestycki, Nathana\"el},
     TITLE = {Gaussian free field and {L}iouville quantum
              gravity},
      YEAR = {2026},
      ISBN = {},
}""")
    assert raw == "@Book{MR5088010,\n  author = {Berestycki, Nathana\\\"el},\n  title  = {Gaussian free field and {L}iouville quantum gravity},\n  year   = {2026},\n}"


REAL = os.path.expanduser("~/Literature/papers.bib")


@pytest.mark.skipif(not os.path.exists(REAL), reason="no real bib")
def test_real_file_roundtrip(tmp_path):
    p = tmp_path / "papers.bib"
    shutil.copy(REAL, p)
    orig = p.read_bytes()
    b = BibFile(str(p))
    assert not b.errors, b.errors[:5]
    assert len(b.entries) >= 1000
    # set + remove a field on every 50th entry; file must come back identical
    for e in list(b.entries)[::50]:
        k = e.key
        b.set_field(k, "zzztest", "1")
        assert b.by_key[k].get("zzztest") == "1"
        b.set_field(k, "zzztest", None)
    assert p.read_bytes() == orig
