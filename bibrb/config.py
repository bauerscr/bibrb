"""Configuration: ~/.config/bibrb/config.toml (all keys optional)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field

from .export import DROP_FIELDS, REPLACE

CONFIG_PATH = os.path.expanduser("~/.config/bibrb/config.toml")

EXAMPLE = r"""# bibrb configuration
library     = "~/Literature"           # root; file paths in papers.bib are relative to this
bibfile     = "papers.bib"             # relative to library, or absolute, e.g. "~/src/bibliography/papers.bib"
                                       # (keep it in a git repo: bibrb then offers commit + push on quit)
folders     = ["papers", "books", "RB"]  # where documents live (searched recursively)
inbox       = true                     # also offer loose files in the library root
inbox_move  = true                     # when linking a loose file, move it to papers/ with a canonical name
papers_dir  = "papers"                 # where downloaded arXiv PDFs go
# /export: cleaned copy of the bib file for LaTeX (built-in version of utils/make-all-bibtex)
export_file   = "all.bib"              # relative to library (or absolute)
index_file    = ".bibrb/index.json"    # search index for the iPad app, written by /export ("" = off)
export_on_quit = true                  # when quitting after changes: /export, then offer commit + push
fulltext      = true                   # index the text of all PDFs (in ~/.cache/bibrb) for /text
watch_folders = true                   # notice new documents in the library (^n looks them up)
git_pull_on_start = true               # on start, pull new commits of the bib file's repo in the background
# shell command run after the export (in the library root; $BIBRB_EXPORT_FILE is the exported file)
# export_run = "cp all.bib papers-f.bib"
export_abbreviate_names = true         # Newman, Charles M. -> Newman, C.M.
export_arxiv_note = true               # arXiv preprints get note "Preprint, arXiv:<id>" (in the export only)
# fields to drop (a field is dropped if its name ends with one of these, like grep -v 'name =')
export_drop_fields = ["issn", "mrclass", "mrnumber", "mrreviewer", "file", "groups", "coden",
                      "fjournal", "owner", "timestamp", "date", "address"]
# regex replacements on the output, applied in order
export_replace = [
  ['\\textasciitilde *', '~'],
  ['Comm\. Math\. Phys\.', 'Commun. Math. Phys.'],
  [' \[Fundamental Principles of Mathematical Sciences\]', ''],
  [', Hoboken, NJ', ''],
  ['Springer, Heidelberg', 'Springer'],
  ['\\_', '_'],
]
viewer      = "xdg-open"
page_viewer = ""                         # open a PDF at a page (/text), e.g. "evince --page-index={page} {file}";
                                         # "" = evince if installed, else the viewer without a page
downloads_dir = "~/Downloads"          # where the browser saves; /download picks PDFs up from here
# editor    = "nvim"                   # default: $VISUAL / $EDITOR / vi
# MathSciNet full search needs a subscription; access is by IP address, so it works on a
# subscribing network, including through a VPN or sshuttle. Without access, bibrb falls back
# to the free MR Lookup (max 3 hits).
mathscinet_ipv4 = true     # talk to MathSciNet over IPv4 (sshuttle tunnels only IPv4)
mathscinet_cookie = ""     # set by `bibrb --mathscinet-login` (AMS remote-access pairing)
# /check journals recommends ISO 4 journal abbreviations; list spellings you prefer instead:
# journal_names = ["Comm. Math. Phys.", "J. Phys. A"]
"""


@dataclass
class Config:
    library: str = "~/Literature"
    bibfile: str = "papers.bib"
    folders: list[str] = field(default_factory=lambda: ["papers", "books", "RB"])
    inbox: bool = True
    inbox_move: bool = True
    papers_dir: str = "papers"
    export_file: str = "all.bib"
    export_run: str = ""                   # shell command run after the export
    index_file: str = ".bibrb/index.json"  # index for companion apps, written by /export ("" = off)
    fulltext: bool = True                  # full-text index of the PDFs (cache folder) for /text
    watch_folders: bool = True             # notice new documents in the library folders
    export_on_quit: bool = True
    git_pull_on_start: bool = True
    export_abbreviate_names: bool = True
    export_arxiv_note: bool = True
    export_drop_fields: list[str] = field(default_factory=lambda: list(DROP_FIELDS))
    export_replace: list[list[str]] = field(default_factory=lambda: [list(r) for r in REPLACE])
    viewer: str = "xdg-open"
    page_viewer: str = ""                  # command with {page} and {file}; "" = evince if installed
    downloads_dir: str = "~/Downloads"
    editor: str = ""
    mathscinet_cookie: str = ""
    mathscinet_ipv4: bool = True
    journal_names: list[str] = field(default_factory=list)

    @property
    def root(self) -> str:
        return os.path.expanduser(self.library)

    @property
    def bibpath(self) -> str:
        return os.path.join(self.root, os.path.expanduser(self.bibfile))

    def lib_path(self, p: str) -> str:
        p = os.path.expanduser(p)
        return p if os.path.isabs(p) else os.path.join(self.root, p)

    @property
    def export_path(self) -> str:
        return self.lib_path(self.export_file)

    @property
    def index_path(self) -> str:
        return self.lib_path(self.index_file) if self.index_file else ""

    @property
    def editor_cmd(self) -> str:
        return self.editor or os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"


class ConfigError(Exception):
    pass


def _check(key: str, value, default) -> str:
    """A message if `value` does not have the type of the setting (judged by its default)."""
    def kind(v):
        return {bool: "true or false", str: 'a string ("...")', list: "a list [...]"}.get(type(v), type(v).__name__)
    if isinstance(default, bool):
        ok = isinstance(value, bool)
    elif isinstance(default, str):
        ok = isinstance(value, str)
    elif key == "export_replace":
        ok = isinstance(value, list) and all(isinstance(r, list) and len(r) == 2 and all(isinstance(x, str) for x in r)
                                             for r in value)
        if ok:
            import re
            for pat, _ in value:
                try:
                    re.compile(pat)
                except re.error as ex:
                    return f"export_replace: invalid regular expression {pat!r}: {ex}"
        else:
            return "export_replace must be a list of [pattern, replacement] pairs of strings"
    elif isinstance(default, list):
        ok = isinstance(value, list) and all(isinstance(x, str) for x in value)
        if not ok:
            return f"{key} must be a list of strings, e.g. [\"papers\", \"books\"] (got {value!r})"
    else:
        ok = True
    return "" if ok else f"{key} must be {kind(default)} (got {value!r})"


def load(path: str = CONFIG_PATH) -> Config:
    cfg = Config()
    if os.path.exists(path):
        real = os.path.realpath(path)
        where = path + (f" (→ {real})" if real != os.path.abspath(path) else "")
        try:
            with open(path, "rb") as f:
                data = tomllib.load(f)
        except tomllib.TOMLDecodeError as ex:
            hint = ("  (a setting appears twice in the file)" if "overwrite" in str(ex) else "")
            raise ConfigError(f"error in {where}: {ex}{hint}") from None
        except OSError as ex:
            raise ConfigError(f"cannot read {where}: {ex}") from None
        unknown = [k for k in data if not hasattr(cfg, k)]
        if unknown:
            import sys
            print(f"bibrb: ignoring unknown settings in {where}: {', '.join(unknown)}", file=sys.stderr)
        problems = [msg for k, v in data.items() if hasattr(cfg, k) for msg in [_check(k, v, getattr(cfg, k))] if msg]
        if problems:
            raise ConfigError(f"error in {where}:\n  " + "\n  ".join(problems))
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, v)
    cfg.mathscinet_cookie = os.environ.get("BIBRB_MATHSCINET_COOKIE", cfg.mathscinet_cookie)
    return cfg
