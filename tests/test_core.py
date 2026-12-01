import os

import pytest

from bibrb.config import Config
from bibrb.core import Core
from bibrb.sources import Hit
from bibrb.sources.mathscinet import hit_from_bibtex

BIB = r"""@Misc{2301.00001,
  author        = {Bauerschmidt, Roland and Bodineau, Thierry and Dagallier, Benoit},
  title         = {Kawasaki dynamics beyond the uniqueness threshold},
  year          = {2023},
  eprint        = {2301.00001},
  archiveprefix = {arXiv},
  groups        = {Glauber},
  file          = {:papers/BBD--Kawasaki.pdf:PDF},
}

@Article{MR1,
  author = {Abdelghani, Omar and Bauerschmidt, Roland},
  title  = {Mass gap for the hierarchical sinh-{G}ordon model},
  year   = {2026},
}

@Comment{jabref-meta: databaseType:bibtex;}
"""

MSN = r"""@article {MR4914062,
    AUTHOR = {Bauerschmidt, Roland and Bodineau, Thierry and Dagallier,
              Benoit},
     TITLE = {Kawasaki dynamics beyond the uniqueness threshold},
   JOURNAL = {Probab. Theory Related Fields},
    VOLUME = {192},
      YEAR = {2025},
  MRNUMBER = {4914062},
}"""


@pytest.fixture
def core(tmp_path):
    (tmp_path / "papers").mkdir()
    (tmp_path / "books").mkdir()
    (tmp_path / "papers" / "BBD--Kawasaki.pdf").write_bytes(b"%PDF-1.4 x")
    (tmp_path / "papers" / "Smith--Unrelated.pdf").write_bytes(b"%PDF-1.4 x")
    (tmp_path / "Abdelghani2026 - Mass Gap for the Hierarchical Sinh Gordon Model.pdf").write_bytes(b"%PDF-1.4 x")
    (tmp_path / "papers.bib").write_text(BIB)
    (tmp_path / "export.sh").write_text("#!/bin/sh\necho exported\n")
    os.chmod(tmp_path / "export.sh", 0o755)
    cfg = Config(library=str(tmp_path), folders=["papers", "books"], export_run="./export.sh")
    return Core(cfg)


def test_status_and_search(core):
    assert core.status == {"2301.00001": "ok", "MR1": "none"}
    assert [e.key for e in core.search("sinh")[0]] == ["MR1"]
    assert [e.key for e in core.search("-pdf")[0]] == ["MR1"]
    assert [e.key for e in core.search("+pdf kawasaki")[0]] == ["2301.00001"]
    assert {d.name for d in core.unlinked_files()} == {
        "Smith--Unrelated.pdf", "Abdelghani2026 - Mass Gap for the Hierarchical Sinh Gordon Model.pdf"}


def test_candidates_and_inbox_link(core):
    e = core.bib.by_key["MR1"]
    best, score = core.lib.candidates(e, core.unlinked_files())[0]
    assert best.folder == "" and score >= 80
    rel = core.link("MR1", best)
    assert rel == "papers/Abdelghani-Bauerschmidt--Mass-gap-for-the-hierarchical-sinh-Gordon-model.pdf"
    assert os.path.exists(os.path.join(core.cfg.root, rel))
    assert core.status["MR1"] == "ok"
    assert core.bib.by_key["MR1"].get("file") == f":{rel}:PDF"


def test_add_and_duplicates(core):
    h = Hit("arxiv", "2609.99999", "Some new paper", ["Doe, Jane"], "2026", arxiv="2609.99999",
            bibtex="@Misc{2609.99999,\n  author = {Doe, Jane},\n  title  = {Some new paper},\n}")
    assert core.find_duplicates(h) == []
    key = core.add(h)
    assert key == "2609.99999" and core.bib.by_key[key].title == "Some new paper"
    assert [e.key for e, _ in core.find_duplicates(h)] == ["2609.99999"]
    # appended before the jabref comment
    assert core.bib.text.rstrip().endswith("@Comment{jabref-meta: databaseType:bibtex;}")


def test_replace_preprint_with_published(core):
    h = hit_from_bibtex(MSN)
    assert h.key == "MR4914062"
    dups = core.find_duplicates(h)
    assert [(e.key, why.split(" (")[0]) for e, why in dups] == [("2301.00001", "similar title")]
    key = core.add(h, replace_key="2301.00001")
    assert key == "MR4914062" and "2301.00001" not in core.bib.by_key
    e = core.bib.by_key[key]
    assert e.files == ["papers/BBD--Kawasaki.pdf"]  # file carried over
    assert e.get("groups") == "Glauber"
    assert e.get("eprint") == "2301.00001"          # arXiv info kept
    assert core.status[key] == "ok"


def test_delete_edit_export(core):
    raw = core.bib.by_key["MR1"].raw.replace("2026", "2027")
    assert core.replace_raw("MR1", raw) == "MR1"
    assert core.bib.by_key["MR1"].year == "2027"
    with pytest.raises(KeyError):
        core.replace_raw("MR1", raw.replace("{MR1,", "{2301.00001,"))
    core.delete("MR1")
    assert "MR1" not in core.bib.by_key
    code, msg = core.export()
    assert code == 0 and msg.endswith("ok\nexported") and os.path.exists(os.path.join(core.cfg.root, "all.bib"))


def test_queries(core):
    e = core.bib.by_key["MR1"]
    assert core.query_for_entry(e, "arxiv") == "au:Abdelghani ti:Mass ti:gap ti:for ti:the ti:hierarchical ti:sinh"
    assert core.query_for_entry(e, "mr") == "MR1"
    d = core.unlinked_files()[0]
    assert core.query_for_file(d, "arxiv").startswith("au:Abdelghani ti:Mass")


def test_library_update_matches_rescan(core):
    from bibrb.pdfs import Library
    loose = [d for d in core.unlinked_files() if d.folder == ""][0]
    core.link("MR1", loose)                                   # moves the loose file into papers/
    fresh = Library(core.cfg.root, core.cfg.folders, core.cfg.inbox)
    fresh.scan()
    assert [d.rel for d in core.lib.files] == [d.rel for d in fresh.files]
    assert core.lib.by_rel.keys() == fresh.by_rel.keys()
    assert all(d.normrel for d in core.lib.files)
