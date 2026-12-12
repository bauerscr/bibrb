"""Downloading PDFs: publisher (DOI), arXiv, or the browser (picked up from Downloads).

Part of the main screen (bibrb.app.Main), which inherits this class."""

from __future__ import annotations

import os
import time

from rich.text import Text
from textual import work

from .. import latex
from ..bibfile import Entry
from ..sources import arxiv, friendly_error
from .dialogs import Choice
from .style import _ellip, CORAL, GREEN, MUTED, YELLOW


class DownloadsMixin:
    def action_download(self):
        """^d: download the PDF of the selected entry (same as /download), or of all marked ones."""
        if self._use_marks():
            self.download_marked()
            return
        if self.effective_mode == "library" and isinstance(self.selected(), Entry):
            self.download_entry()

    def download_entry(self, e: Entry | None = None):
        """Publisher via DOI first; if that fails (or there is no DOI), offer the arXiv version or
        the browser (then the PDF is picked up from the downloads folder)."""
        e = e or self._sel_entry()
        if e is None:
            return
        if self.core.status.get(e.key) == "ok" and e.key not in self._replacing:
            cur = os.path.relpath(self.core.entry_path(e), self.core.cfg.root)

            def again(ok):
                if ok:
                    self._replacing.add(e.key)
                    self.download_entry(e)
            self.app.push_screen(Choice(f"{e.key} already has a PDF", Text(cur, style=MUTED),
                                        [("Download again (the current PDF goes to the trash once the new one "
                                          "is there)", True), ("Cancel", False)]), again)
            return
        if self.core.entry_doi(e):
            self._run_download(e.key, "doi")
        else:
            self._download_options(e.key, "the entry has no DOI")

    def _run_download(self, key: str, source: str):
        self.busy_msg = (f"Downloading the PDF of {key} via its DOI…" if source == "doi"
                         else f"Downloading the arXiv version of {key}…")
        self._download_worker(key, source)

    @staticmethod
    def _find_arxiv(e: Entry) -> str:
        """The arXiv id of an entry without one, by searching arXiv for the same paper."""
        from ..lookup import same_paper, _sig_words, query
        from ..sources import Hit as _Hit
        me = _Hit("bib", e.key, e.title, e.authors, e.year)
        au = latex.strip_accents(e.last_names[0]).split()[-1] if e.last_names else ""
        for h in arxiv.search(query(au, _sig_words(e.title, 6), "arxiv"))[0]:
            if same_paper(h, me):
                return h.arxiv
        return ""

    @work(thread=True, exclusive=True, group="download")
    def _download_worker(self, key: str, source: str):
        try:
            rel, url = self.core.download_pdf(key, source, self._find_arxiv, replace=key in self._replacing)
            err = None
        except Exception as ex:  # noqa: BLE001
            rel, url, err = "", "", friendly_error(ex)
        self.app.call_from_thread(self._download_done, key, rel, url, err, source)

    def _download_done(self, key: str, rel: str, url: str, err: str | None, source: str = "doi"):
        self.busy_msg = ""
        if not err:
            self._replacing.discard(key)
            how = "arXiv version" if "arxiv.org" in url else "publisher"
            self.notify(f"{key} → {rel}\n({how}: {url[:80]})", title="downloaded", timeout=6)
            self.after_change(keep=key)
            return
        self._download_options(key, err, arxiv_tried=(source == "arxiv"))

    def _browser_url(self, e: Entry) -> tuple[str, str]:
        doi = self.core.entry_doi(e)
        if doi:
            return f"https://doi.org/{doi}", "the article page"
        if e.get("url"):
            return e.get("url"), "the entry's URL"
        from urllib.parse import quote_plus
        return "https://scholar.google.com/scholar?q=" + quote_plus(f"{e.title} {' '.join(e.last_names[:2])}"), \
            "a Google Scholar search"

    def _download_options(self, key: str, err: str, arxiv_tried: bool = False):
        e = self.core.bib.by_key.get(key)
        if e is None:
            return
        url, what = self._browser_url(e)
        body = Text()
        body.append("Tried: " + err.replace("; ", "\n       ") + "\n\n", style=MUTED)
        body.append("Publishers that need JavaScript or a login (Springer, Elsevier, Wiley, …) block automatic\n"
                    "downloads. In the browser you can download it yourself; bibrb then picks the PDF up from\n"
                    f"{self.core.cfg.downloads_dir} and moves it into the library.", style=MUTED)
        choices = []
        if not arxiv_tried:
            choices.append((f"Download the arXiv version (arXiv:{e.arxiv_id})" if e.arxiv_id
                            else "Look for an arXiv version and download it", "arxiv"))
        choices.append((f"Open {what} in the browser and pick up the downloaded PDF", "browser"))
        choices.append(("Cancel", None))

        def done(c):
            if c == "arxiv":
                self._run_download(key, "arxiv")
            elif c == "browser":
                self.start_download_watch(key, url)
            else:
                self._replacing.discard(key)              # cancelled: the old PDF stays
        self.app.push_screen(Choice(f"Could not download {key}", body, choices,
                                    default=0 if not arxiv_tried else len(choices) - 1), done)

    def start_download_watch(self, key: str, url: str):
        self.stop_download_watch()
        now = time.time()
        self._watch = {"key": key, "since": now - 2, "started": now, "ignore": set(), "sizes": {}}
        self.open_external(self.core.cfg.viewer, url)
        self.busy_msg = (f"Waiting for the PDF of {key} in {self.core.cfg.downloads_dir}: "
                         "download it in the browser")
        self._watch_timer = self.set_interval(1.0, self._poll_downloads)

    def stop_download_watch(self):
        t = getattr(self, "_watch_timer", None)
        if t is not None:
            t.stop()
        self._watch_timer = None
        if getattr(self, "_watch", None) is not None:
            self._replacing.discard(self._watch["key"])      # nothing picked up: the old PDF stays
            self._watch = None
            if self.busy_msg.startswith("Waiting for the PDF"):
                self.busy_msg = ""

    def _poll_downloads(self):
        w = getattr(self, "_watch", None)
        if not w:
            return
        if time.time() - w["started"] > self.WATCH_LIMIT:
            self.stop_download_watch()
            self.notify("stopped waiting for a download (15 min)", timeout=5)
            return
        ready = []
        for path, mtime, size in self.core.recent_downloads(w["since"]):
            if path in w["ignore"]:
                continue
            if w["sizes"].get(path) == size:          # unchanged since the last look: download finished
                ready.append((path, mtime, size))
            w["sizes"][path] = size
        if not ready:
            return
        t = self._watch_timer
        if t is not None:
            t.pause()
        self._title_check_worker(w["key"], ready)

    @work(thread=True, group="first-page")
    def _title_check_worker(self, key: str, ready):
        score = self.core.title_on_first_page(key, ready[0][0])
        self.app.call_from_thread(self._suggest_download, key, ready, score)

    def _suggest_download(self, key: str, ready, score: int | None = None):
        e = self.core.bib.by_key.get(key)
        if e is None:
            self.stop_download_watch()
            return
        dest = os.path.relpath(self.core.canonical_path(e, ".pdf"), self.core.cfg.root)
        path, mtime, size = ready[0]
        body = Text()
        body.append(os.path.basename(path), style="bold")
        body.append(f"\n{size / 1e6:.1f} MB · {time.strftime('%H:%M:%S', time.localtime(mtime))}\n", style=MUTED)
        if score is None:
            body.append("could not read the first page to compare the title\n", style=YELLOW)
        elif score >= 85:
            body.append(f"✓ the first page contains the title of {key}\n", style=GREEN)
        else:
            body.append(f"? the first page does not seem to contain the title of {key} ({score}%)\n", style=YELLOW)
        body.append(f"\n→ {dest}", style=CORAL)
        choices = [(f"Move {_ellip(os.path.basename(path), 50)} into the library and link it", ("take", path))]
        for p, _, _ in ready[1:4]:
            choices.append((f"Use {_ellip(os.path.basename(p), 50)} instead", ("take", p)))
        choices += [("Not this file: keep waiting", ("ignore", path)), ("Stop waiting", None)]

        def done(c):
            w = getattr(self, "_watch", None)
            if c is None:
                self.stop_download_watch()
                return
            what, p = c
            if what == "ignore":
                if w is not None:
                    w["ignore"].add(p)
                    if self._watch_timer is not None:
                        self._watch_timer.resume()
                return
            replace = key in self._replacing
            self.stop_download_watch()
            try:
                rel = self.core.take_download(key, p, replace=replace)
            except Exception as ex:  # noqa: BLE001
                self.notify(str(ex), title="could not use the file", severity="error", timeout=8)
                return
            self._replacing.discard(key)
            self.notify(f"{key} → {rel}", title="downloaded via the browser", timeout=6)
            self.after_change(keep=key)
        self.app.push_screen(Choice(f"New PDF in {self.core.cfg.downloads_dir}", body, choices), done)
