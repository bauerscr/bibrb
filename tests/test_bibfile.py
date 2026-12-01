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


def test_broken_replacements_are_refused(bib):
    from bibrb.bibfile import BibParseError
    before = bib.text
    for bad in ["@Article{MR1,\n  title = {A {broken title},\n}",            # unbalanced brace
                "@Article{MR1,\n  title = {T},\n}\n@Article{X,\n  title = {U},\n}",   # two entries
                "@Article{MR1,\n  title = {T},\n} trailing garbage",
                "title = {no entry}"]:
        with pytest.raises(BibParseError):
            bib.replace_entry("MR1", bad)
        assert bib.text == before and len(bib.entries) == 3
    with pytest.raises(BibParseError, match="duplicate"):
        bib.replace_entry("MR1", "@Article{AKM,\n  title = {T},\n}")        # key of another entry
    with pytest.raises(BibParseError):
        bib.append_entry("@Misc{N,\n  title = {T\n}")
    assert bib.text == before


def test_remove_field_sharing_a_line(tmp_path):
    p = tmp_path / "t.bib"
    p.write_text("@Article{k, title = {T},\n  author = {A. Author}, file = {:papers/x.pdf:PDF},\n  year = {2020},\n}\n")
    b = BibFile(str(p))
    b.set_field("k", "file", None)
    e = b.by_key["k"]
    assert e.get("author") == "A. Author" and e.get("year") == "2020" and "file" not in e.fields
    b.set_field("k", "title", None)                       # shares the "@Article{k," line
    e = b.by_key["k"]
    assert e.raw.startswith("@Article{k,") and "title" not in e.fields and e.get("author") == "A. Author"


def test_symlinked_bib_file_stays_a_link(tmp_path):
    real = tmp_path / "real.bib"
    real.write_text(SAMPLE)
    link = tmp_path / "papers.bib"
    link.symlink_to(real)
    b = BibFile(str(link))
    b.set_field("MR1", "year", "1984")
    assert link.is_symlink() and "1984" in real.read_text()


@pytest.mark.skipif(not os.path.exists(REAL), reason="no real bib")
def test_incremental_index_equals_full_reparse(tmp_path):
    """Random edits, deletions, additions and multi-entry changes on a copy of the real file:
    after every write the incremental index must equal a full re-parse (and the file on disk)."""
    import random
    p = tmp_path / "papers.bib"
    shutil.copy(REAL, p)
    b = BibFile(str(p))
    rnd = random.Random(1)
    for step in range(60):
        keys = [e.key for e in b.entries]
        k = rnd.choice(keys)
        op = step % 4
        if op == 0:
            b.set_field(k, "groups", f"G{step}")
        elif op == 1:
            b.set_field(k, "note", None) if "note" in b.by_key[k].fields else b.set_field(k, "zz", "x")
        elif op == 2:
            b.append_entry(f"@Misc{{new{step},\n  title = {{New {step}}},\n}}")
        else:
            a, c = rnd.sample(keys, 2)
            b.replace_many({a: None, c: b.by_key[c].raw.replace("}", "} ", 0) + ""})
        assert b.check_index(), f"index drift after step {step} (op {op})"
        assert p.read_text() == b.text
    e = b.entries[5]
    _ = e.haystack                                  # cache filled …
    b.set_field(b.entries[-1].key, "groups", "late")
    assert b.by_key[e.key] is e and "hay" in e._cache    # … and kept for untouched entries
