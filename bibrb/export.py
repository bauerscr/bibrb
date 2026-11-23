"""Export papers.bib to a cleaned bibliography (all.bib) for use in LaTeX documents.

A built-in version of ``utils/make-all-bibtex`` + ``utils/format-bibtex.py``:

1. parse with pybtex and abbreviate author first names to initials (``Newman, C.M.``);
2. give arXiv preprints ``note = "Preprint, arXiv:<id>"``: entries with an arXiv id (eprint, key or
   url) and no journal / booktitle / MR number; an existing note without "arXiv" is extended;
3. drop private / noisy fields (file, groups, mrnumber, ...), and ``crossref`` fields that do not
   name another entry.  As with the ``grep -v 'name ='``
   of the shell script, a field is dropped when its name *ends* with a listed name, so
   ``date`` also drops ``urldate``.  Unlike grep, whole fields go, so multi-line values and the
   comma before them are removed cleanly;
4. write with pybtex's BibTeX writer (same layout as before) and apply text replacements.
"""

from __future__ import annotations

import io
import os
import re
import tempfile
from dataclasses import dataclass

from pybtex.database.input.bibtex import Parser
from pybtex.database.output.bibtex import Writer

from .latex import ARXIV_RE

DROP_FIELDS = ["issn", "mrclass", "mrnumber", "mrreviewer", "file", "groups", "coden", "fjournal",
               "owner", "timestamp", "date", "address"]

REPLACE = [
    [r"\\textasciitilde *", "~"],
    [r"Comm\. Math\. Phys\.", "Commun. Math. Phys."],
    [r" \[Fundamental Principles of Mathematical Sciences\]", ""],
    [r", Hoboken, NJ", ""],
    [r"Springer, Heidelberg", "Springer"],
    [r"\\_", "_"],
]



@dataclass
class ExportResult:
    entries: int
    dropped: int          # number of fields removed
    notes: int            # arXiv notes added
    replaced: int         # text replacements made
    paths: list[str]


def abbr_part(n: str) -> str:
    """'Roland' -> 'R.', 'Jean-Pierre' -> 'J.-P.', 'M.' -> 'M.', '{\\'E}mile' -> '{\\'E}.'"""
    if len(n) > 1 and n[1] == ".":
        return n
    parts = []
    for m in n.split("-"):
        if not m:
            continue
        if m.startswith("{"):                      # braced initial, e.g. {\'E}mile or {Ch}ristian
            depth, i = 0, 0
            for i, c in enumerate(m):
                depth += (c == "{") - (c == "}")
                if depth == 0:
                    break
            parts.append(m[: i + 1] + ".")
        elif m.startswith("\\"):                   # \'Emile
            mm = re.match(r"\\.\s*\{?[A-Za-z]\}?|\\[A-Za-z]+\s*", m)
            parts.append((mm.group(0) if mm else m[0]) + ".")
        else:
            parts.append(m[0] + ".")
    return "-".join(parts)


def abbr_person(p):
    p.first_names = ["".join(abbr_part(n) for n in p.first_names + p.middle_names)]
    p.middle_names = []


def export_text(bib_text: str, *, drop: list[str] = DROP_FIELDS, replace: list[list[str]] = REPLACE,
                abbreviate: bool = True, arxiv_note: bool = True) -> tuple[str, ExportResult]:
    db = Parser().parse_string(bib_text)
    drop = [d.lower() for d in drop]
    n_drop = n_note = 0
    keys = {k.lower() for k in db.entries.keys()}
    for key, e in db.entries.items():
        # before fields are dropped (mrnumber is): is this an unpublished arXiv preprint?
        published = any(e.fields.get(f) for f in ("journal", "booktitle", "mrnumber"))
        aid = ""
        for src in (e.fields.get("eprint", ""), key, e.fields.get("url", "")):
            m = ARXIV_RE.search(src or "")
            if m:
                aid = m.group(1)
                break
        for name in list(e.fields.keys()):
            low = name.lower()
            # crossref must name another entry; pasted MathSciNet records etc. break BibTeX
            bad_xref = low == "crossref" and e.fields[name].strip().lower() not in keys
            if bad_xref or any(low.endswith(d) for d in drop):
                del e.fields[name]
                n_drop += 1
        if abbreviate:
            for p in e.persons.get("author", []):
                abbr_person(p)
        if arxiv_note and aid and not published:
            note_key = next((k for k in e.fields.keys() if k.lower() == "note"), None)
            if note_key is None:
                e.fields["note"] = f"Preprint, arXiv:{aid}"
                n_note += 1
            elif "arxiv" not in e.fields[note_key].lower():
                e.fields[note_key] = e.fields[note_key].rstrip(". ") + f", arXiv:{aid}"
                n_note += 1
    buf = io.StringIO()
    Writer().write_stream(db, buf)
    text = buf.getvalue()
    n_rep = 0
    for pat, rep in replace:
        text, k = re.subn(pat, rep.replace("\\", "\\\\"), text)
        n_rep += k
    return text, ExportResult(len(db.entries), n_drop, n_note, n_rep, [])


def write_atomic(path: str, text: str):
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".bibrb-export-", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def export(bib_text: str, paths: list[str], **opts) -> ExportResult:
    text, res = export_text(bib_text, **opts)
    for p in paths:
        write_atomic(p, text)
    res.paths = list(paths)
    return res
