import asyncio
import subprocess

import pytest

from bibrb.app import BibApp
from bibrb.config import Config
from bibrb.core import Core
from bibrb.gitsync import summarize

BIB = "@Article{A,\n  title = {T},\n  journal = {Comm. Math. Phys.},\n}\n"


def git(*a, cwd):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def setup(tmp_path):
    lib, repo, remote = tmp_path / "Literature", tmp_path / "bib", tmp_path / "remote.git"
    lib.mkdir(); repo.mkdir()
    git("init", "-q", "--bare", str(remote), cwd=tmp_path)
    git("init", "-q", "-b", "main", cwd=repo)
    git("config", "user.email", "t@example.org", cwd=repo)
    git("config", "user.name", "T", cwd=repo)
    (repo / "papers.bib").write_text(BIB)
    (repo / "notes.txt").write_text("x")
    git("add", "papers.bib", "notes.txt", cwd=repo)
    git("commit", "-qm", "init", cwd=repo)
    git("remote", "add", "origin", str(remote), cwd=repo)
    git("push", "-q", "-u", "origin", "main", cwd=repo)
    cfg = Config(library=str(lib), bibfile=str(repo / "papers.bib"), folders=[],
                 export_file=str(repo / "all.bib"))
    return cfg, repo, remote


def test_bib_outside_library_and_commit_push(setup):
    cfg, repo, remote = setup
    core = Core(cfg)
    assert core.repo and core.git_dirty() == []
    assert core.git_paths() == [str(repo / "papers.bib"), str(repo / "all.bib")]
    (repo / "notes.txt").write_text("changed, must not be committed")
    groups = core.journal_groups()
    core.uniformize([(groups[0], groups[0].target)])
    core.export()
    assert set(core.git_dirty()) == {str(repo / "papers.bib"), str(repo / "all.bib")}
    msg = core.commit_message()
    assert msg.startswith("bibrb: uniformize journal names (Commun. Math. Phys.)")
    ok, out = core.commit(push=True)
    assert ok, out
    assert core.git_dirty() == [] and core.log == []
    assert "notes.txt" in git("status", "--porcelain", cwd=repo)               # untouched
    assert git("log", "-1", "--format=%s", "origin/main", cwd=repo).startswith("bibrb: uniformize")
    assert "all.bib" in git("show", "--stat", "--format=", "HEAD", cwd=repo)


def test_push_failure_is_reported(setup):
    cfg, repo, remote = setup
    git("remote", "set-url", "origin", "/nonexistent/repo.git", cwd=repo)
    core = Core(cfg)
    core.delete("A")
    ok, out = core.commit(push=True)
    assert not ok and "push failed" in out
    assert core.git_dirty() == []          # commit itself went through


def test_quit_offers_commit(setup):
    cfg, repo, remote = setup
    core = Core(cfg)

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            await pilot.pause(0.1)
            core.unlink("A") if core.bib.by_key["A"].files else core.delete("A")
            await pilot.press(*"/quit", "enter")
            await pilot.pause(0.2)
            assert [c[1] for c in app.screen.choices] == ["push", "commit", "quit", None]
            await pilot.press("1")
            for _ in range(50):
                await pilot.pause(0.1)
                if app._exit:
                    break
            assert app._exit
    asyncio.run(main())
    assert git("log", "-1", "--format=%s", "origin/main", cwd=repo) == "bibrb: delete A\n"


def test_summarize():
    assert summarize([], "papers.bib") == "Update papers.bib"
    s = summarize([("add", "2609.28091"), ("link", "MR1"), ("link", "MR2")], "papers.bib")
    assert s.splitlines()[0] == "bibrb: add 2609.28091; link MR1, MR2"


def _machine_b(cfg, remote, tmp_path):
    b_dir = tmp_path / "machineB"
    git("clone", "-q", str(remote), str(b_dir), cwd=tmp_path)
    git("config", "user.email", "b@example.org", cwd=b_dir)
    git("config", "user.name", "B", cwd=b_dir)
    return b_dir, Config(library=str(tmp_path / "Literature"), bibfile=str(b_dir / "papers.bib"),
                         folders=[], export_file=str(b_dir / "all.bib"))


MIDDLE = "".join(f"\n@Article{{M{i},\n  title = {{M{i}}},\n}}\n" for i in range(5))


def test_two_machines(setup, tmp_path):
    """Machine B pulls what A pushed; concurrent edits to different entries rebase cleanly."""
    cfg, repo, remote = setup
    (repo / "papers.bib").write_text(BIB + MIDDLE + "\n@Article{Z,\n  title = {Z},\n}\n")
    git("commit", "-qam", "base", cwd=repo)
    git("push", "-q", cwd=repo)
    b_dir, cfg_b = _machine_b(cfg, remote, tmp_path)
    a, b = Core(cfg), Core(cfg_b)
    (repo / "papers.bib").write_text((repo / "papers.bib").read_text() + "\n@Article{N,\n  title = {N},\n}\n")
    git("commit", "-qam", "new entry on A", cwd=repo)
    git("push", "-q", cwd=repo)
    assert b.git_behind() == 1
    ok, out = b.pull()
    assert ok, out
    assert "N" in b.bib.by_key and b.git_behind() == 0
    # concurrent edits of different entries: A deletes A, B deletes Z, both push
    a.reload_if_changed()
    a.delete("A")
    assert a.commit(push=True)[0]
    b.delete("Z")
    ok, out = b.commit(push=True)
    assert ok and "rebased" in out, out
    keys = set(Core(cfg_b).bib.by_key)
    assert "A" not in keys and "Z" not in keys and {"M0", "N"} <= keys


def test_conflict_loses_nothing(setup, tmp_path):
    cfg, repo, remote = setup
    b_dir, cfg_b = _machine_b(cfg, remote, tmp_path)
    a, b = Core(cfg), Core(cfg_b)
    a.replace_raw("A", "@Article{A,\n  title = {Edited on A},\n}")
    assert a.commit(push=True)[0]
    b.replace_raw("A", "@Article{A,\n  title = {Edited on B},\n}")
    ok, out = b.commit(push=True)
    assert not ok and "conflict" in out
    assert not (b_dir / ".git" / "rebase-merge").exists()           # rebase aborted
    assert Core(cfg_b).bib.by_key["A"].title == "Edited on B"       # local work intact
    assert "<<<<" not in (b_dir / "papers.bib").read_text()


def test_pull_refused_with_local_changes(setup):
    cfg, repo, remote = setup
    a = Core(cfg)
    a.delete("A")
    assert a.pull() == (False, "papers.bib has uncommitted changes: /commit first, then /pull")


def test_pull_on_start(setup, tmp_path):
    cfg, repo, remote = setup
    b_dir, cfg_b = _machine_b(cfg, remote, tmp_path)
    (b_dir / "papers.bib").write_text(BIB + "\n@Article{NEW,\n  title = {From machine B},\n}\n")
    git("commit", "-qam", "new entry on B", cwd=b_dir)
    git("push", "-q", cwd=b_dir)
    core = Core(cfg)
    assert "NEW" not in core.bib.by_key

    async def main():
        app = BibApp(core)
        async with app.run_test(size=(140, 36)) as pilot:
            for _ in range(50):
                await pilot.pause(0.1)
                if "NEW" in core.bib.by_key:
                    break
            assert type(app.screen).__name__ == "Main"          # no question asked
            assert "NEW" in [e.key for e in app.screen.items]
    asyncio.run(main())
    assert core.git_behind() == 0


def test_users_rebase_in_progress_is_left_alone(setup, tmp_path):
    cfg, repo, remote = setup
    core = Core(cfg)
    # simulate an interactive rebase the user has paused
    rm = repo / ".git" / "rebase-merge"
    rm.mkdir()
    (rm / "marker").write_text("user's rebase")
    ok, out = core.pull()
    assert not ok and "rebase is in progress" in out
    assert rm.exists() and (rm / "marker").read_text() == "user's rebase"
