"""Minimal, text-preserving BibTeX reader/writer.

Every entry remembers the exact span of text it came from.  Modifications
splice only the affected span, so the rest of the file stays byte-identical
(important for a large hand-maintained / JabRef-maintained file).
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from collections import Counter
from dataclasses import dataclass, field

from . import latex

NON_ENTRY_TYPES = {"comment", "string", "preamble"}

_ENTRY_START = re.compile(r"@[ \t]*([A-Za-z]+)[ \t]*([{(])")


class BibParseError(Exception):
    pass


@dataclass
class Field:
    name: str          # as written in the file
    value: str         # raw value without outer delimiters
    vstart: int        # span of the full value (incl. delimiters) relative to entry start
    vend: int
    nstart: int = -1   # start of the field name, relative to entry start


@dataclass
class Entry:
    type: str
    key: str
    raw: str
    start: int = 0
    end: int = 0
    fields: dict[str, Field] = field(default_factory=dict)  # lowercase name -> Field
    _cache: dict = field(default_factory=dict, repr=False)

    def get(self, name: str, default: str = "") -> str:
        f = self.fields.get(name.lower())
        return f.value if f else default

    # ---- derived, cached display/search helpers -------------------------
    @property
    def title(self) -> str:
        if "title" not in self._cache:
            self._cache["title"] = latex.to_text(self.get("title"))
        return self._cache["title"]

    @property
    def authors(self) -> list[str]:
        """List of authors (or editors) as plain text 'Last, First'."""
        if "authors" not in self._cache:
            a = self.get("author") or self.get("editor")
            self._cache["authors"] = latex.split_authors(a)
        return self._cache["authors"]

    @property
    def last_names(self) -> list[str]:
        if "last" not in self._cache:
            self._cache["last"] = [latex.last_name(a) for a in self.authors]
        return self._cache["last"]

    @property
    def year(self) -> str:
        y = self.get("year") or self.get("date")[:4]
        return re.sub(r"[{}\"]", "", y).strip()

    @property
    def venue(self) -> str:
        if "venue" not in self._cache:
            v = (self.get("journal") or self.get("booktitle") or self.get("publisher")
                 or self.get("note") or self.get("howpublished"))
            self._cache["venue"] = latex.to_text(v)
        return self._cache["venue"]

    @property
    def files(self) -> list[str]:
        """Paths from a JabRef style ``file`` field (relative or absolute)."""
        if "files" not in self._cache:
            self._cache["files"] = parse_file_field(self.get("file"))
        return self._cache["files"]

    @property
    def arxiv_id(self) -> str:
        if "arxiv" not in self._cache:
            s = " ".join([self.get("eprint"), self.get("note"), self.get("comment"),
                          self.get("url"), self.get("doi"), self.key])
            m = latex.ARXIV_RE.search(s)
            self._cache["arxiv"] = m.group(1) if m else ""
        return self._cache["arxiv"]

    @property
    def mrnumber(self) -> str:
        m = re.match(r"\s*(\d+)", self.get("mrnumber"))
        if m:
            return m.group(1)
        m = re.fullmatch(r"MR(\d+)", self.key)
        return m.group(1) if m else ""

    @property
    def haystack(self) -> str:
        """Normalised text used for searching."""
        if "hay" not in self._cache:
            parts = [self.key, " ".join(self.authors), self.title, self.year,
                     self.venue, self.get("groups"), self.get("keywords"),
                     self.get("eprint"), self.get("doi"), " ".join(self.files)]
            self._cache["hay"] = latex.normalize(" ".join(parts))
        return self._cache["hay"]


def parse_file_field(value: str) -> list[str]:
    out = []
    if not value:
        return out
    for part in re.split(r"(?<!\\);", value):
        part = part.strip()
        if not part:
            continue
        # JabRef: description:path:type   (description and type may be empty)
        bits = re.split(r"(?<!\\):", part)
        if len(bits) >= 3:
            path = ":".join(bits[1:-1])
        elif len(bits) == 2:
            path = bits[0] if "/" in bits[0] or "." in bits[0] else bits[1]
        else:
            path = bits[0]
        path = path.replace("\\:", ":").replace("\\;", ";").replace("\\\\", "\\")
        if path:
            out.append(path)
    return out


def _skip_ws(s: str, i: int) -> int:
    n = len(s)
    while i < n and s[i] in " \t\r\n":
        i += 1
    return i


def _match_brace(s: str, i: int) -> int:
    """s[i] == '{' ; return index just after the matching '}'."""
    depth = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise BibParseError("unbalanced braces")


def _parse_value(s: str, i: int) -> tuple[str, int]:
    """Parse a (possibly #-concatenated) value starting at s[i]. Returns (value, end)."""
    pieces = []
    n = len(s)
    while True:
        i = _skip_ws(s, i)
        if i >= n:
            raise BibParseError("unexpected end in value")
        c = s[i]
        if c == "{":
            j = _match_brace(s, i)
            pieces.append(s[i + 1:j - 1])
        elif c == '"':
            j = i + 1
            depth = 0
            while j < n:
                if s[j] == "{":
                    depth += 1
                elif s[j] == "}":
                    depth -= 1
                elif s[j] == '"' and depth == 0:
                    break
                j += 1
            pieces.append(s[i + 1:j])
            j += 1
        else:
            m = re.compile(r"[^\s,#}]+").match(s, i)
            if not m:
                raise BibParseError(f"bad value near {s[i:i+20]!r}")
            pieces.append(m.group(0))
            j = m.end()
        k = _skip_ws(s, j)
        if k < n and s[k] == "#":
            i = k + 1
            continue
        return "".join(pieces), j


def parse_entry(raw: str, offset: int = 0) -> Entry:
    """Parse a single entry from its raw text (which must start with '@')."""
    m = _ENTRY_START.match(raw)
    if not m:
        raise BibParseError("entry must start with @type{")
    etype = m.group(1)
    i = m.end()
    km = re.compile(r"\s*([^,\s}]+)\s*,?").match(raw, i)
    if not km:
        raise BibParseError("missing key")
    key = km.group(1)
    i = km.end()
    fields: dict[str, Field] = {}
    n = len(raw)
    while True:
        i = _skip_ws(raw, i)
        if i >= n or raw[i] in "})":
            break
        if raw[i] == ",":
            i += 1
            continue
        fm = re.compile(r"([A-Za-z0-9_\-:.+/]+)\s*=").match(raw, i)
        if not fm:
            raise BibParseError(f"{key}: cannot parse field near {raw[i:i+30]!r}")
        name = fm.group(1)
        vstart = _skip_ws(raw, fm.end())
        value, vend = _parse_value(raw, vstart)
        fields[name.lower()] = Field(name, value, vstart, vend, fm.start())
        i = vend
    return Entry(type=etype, key=key, raw=raw, start=offset, end=offset + len(raw), fields=fields)


def validate_entry(raw: str) -> Entry:
    """Parse `raw`, which must be exactly one complete @type{…} block (balanced braces, nothing
    else around it).  Raises BibParseError with a readable message otherwise."""
    text = raw.strip()
    if not text.startswith("@"):
        raise BibParseError("the entry must start with @type{key, …")
    try:
        blocks = list(_scan(text))
    except (BibParseError, ValueError):
        raise BibParseError("the entry is not complete: unbalanced { } braces") from None
    if not blocks:
        raise BibParseError("no @type{key, …} entry found")
    if len(blocks) > 1:
        raise BibParseError("this is more than one entry; edit or add entries one at a time")
    _, start, end = blocks[0]
    if start != 0 or text[end:].strip():
        raise BibParseError(f"unexpected text after the entry: {text[end:].strip()[:40]!r}")
    if blocks[0][0].lower() in NON_ENTRY_TYPES:
        raise BibParseError(f"@{blocks[0][0]} is not a bibliography entry")
    return parse_entry(text)


def parse_text(text: str) -> tuple[list[Entry], list[str]]:
    """All entries of a bib file text, and the problems found."""
    entries, errors = [], []
    last = 0
    try:
        for etype, start, end in _scan(text):
            if start < last:
                continue
            last = end
            if etype.lower() in NON_ENTRY_TYPES:
                continue
            try:
                entries.append(parse_entry(text[start:end], start))
            except BibParseError as e:
                errors.append(str(e))
    except (BibParseError, ValueError) as e:
        errors.append(f"scan stopped: {e}")
    return entries, errors


def _scan(text: str):
    """Yield (type, start, end) for every @-block in text."""
    for m in _ENTRY_START.finditer(text):
        start = m.start()
        # only consider '@' at the beginning of a line (after optional whitespace)
        ls = text.rfind("\n", 0, start) + 1
        if text[ls:start].strip():
            continue
        if m.group(2) == "{":
            end = _match_brace(text, m.end() - 1)
        else:
            end = text.index(")", m.end()) + 1
        yield m.group(1), start, end


class BibFile:
    def __init__(self, path: str):
        # through a symlink to the real file: replacing the link would leave the target stale
        self.path = os.path.realpath(os.path.expanduser(path))
        self.entries: list[Entry] = []
        self.by_key: dict[str, Entry] = {}
        self.errors: list[str] = []
        self.text = ""
        self.stamp: tuple = ()
        self._backed_up = False
        self.write_log: list[str] | None = None    # texts before each write (for undo), when recording
        self.load()

    # ------------------------------------------------------------------ io
    def load(self):
        with open(self.path, encoding="utf-8", errors="surrogateescape", newline="") as f:
            self.text = f.read()
        self.stamp = self._stamp()
        self._set(*parse_text(self.text))

    def _set(self, entries: list[Entry], errors: list[str]):
        self.entries = entries
        self.by_key = {e.key: e for e in entries}
        self.errors = errors

    def _stamp(self) -> tuple:
        st = os.stat(self.path)
        return (st.st_mtime_ns, st.st_size, st.st_ino)

    def changed_on_disk(self) -> bool:
        try:
            return self._stamp() != self.stamp
        except FileNotFoundError:
            return True

    def reload_if_changed(self) -> bool:
        if self.changed_on_disk():
            self.load()
            return True
        return False

    def _write_text(self, text: str):
        """Write `text` atomically (temp file in the same folder, fsync, rename); .bak once per session."""
        if self.write_log is not None:
            self.write_log.append(self.text)
        if not self._backed_up:
            shutil.copy2(self.path, self.path + ".bak")
            self._backed_up = True
        d = os.path.dirname(self.path)
        fd, tmp = tempfile.mkstemp(prefix=".bibrb-", dir=d)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            shutil.copymode(self.path, tmp)
            os.replace(tmp, self.path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def _splice(self, edits: list[tuple[int, int, str, int | None]], keys: Counter):
        """Apply edits to the text and write it.  Each edit (start, end, text, entry_offset) replaces
        text[start:end] by `text`, which is empty or contains one validated entry at entry_offset.

        Everything outside the edits stays byte-identical, so only the new entries are parsed;
        the other Entry objects are kept (with their caches) and only shifted.  Before writing,
        the keys are checked: no new duplicate key and exactly the expected set."""
        edits = sorted(edits, key=lambda x: x[0])
        out, pos, delta = [], 0, 0
        old, oi = self.entries, 0
        kept: list[tuple[Entry, int]] = []          # (entry, shift)
        new_entries: list[Entry] = []
        order: list[tuple[int, object]] = []        # (new start, entry or ("new", index))
        for start, end, text, off in edits:
            out.append(self.text[pos:start])
            while oi < len(old) and old[oi].start < start:
                kept.append((old[oi], delta))
                order.append((old[oi].start + delta, old[oi]))
                oi += 1
            while oi < len(old) and old[oi].start < end:     # replaced / deleted
                oi += 1
            if off is not None:
                ent = parse_entry(_entry_text(text[off:]), start + delta + off)
                new_entries.append(ent)
                order.append((ent.start, ent))
            out.append(text)
            delta += len(text) - (end - start)
            pos = end
        out.append(self.text[pos:])
        while oi < len(old):
            kept.append((old[oi], delta))
            order.append((old[oi].start + delta, old[oi]))
            oi += 1
        got = Counter(e.key for _, e in order)
        had = {k for k, c in self._keys().items() if c > 1}
        dups = sorted(k for k, c in got.items() if c > 1 and k not in had)
        if dups:
            raise BibParseError(f"not saved, duplicate key: {', '.join(dups)}")
        if got != keys:
            extra, missing = sorted((got - keys).elements()), sorted((keys - got).elements())
            raise BibParseError("not saved, unexpected change of keys"
                                + (f": duplicate/new {', '.join(extra)}" if extra else "")
                                + (f"; missing {', '.join(missing)}" if missing else ""))
        text = "".join(out)
        self._write_text(text)
        # written: now update the in-memory state (shift kept entries, keep their caches)
        for e, shift in kept:
            e.start += shift
            e.end += shift
        self.text = text
        self.stamp = self._stamp()
        self._set([e for _, e in sorted(order, key=lambda x: x[0])], self.errors)

    def check_index(self) -> bool:
        """For tests: the incrementally maintained index equals a full re-parse."""
        entries, errors = parse_text(self.text)
        mine = [(e.key, e.start, e.end, e.raw) for e in self.entries]
        return mine == [(e.key, e.start, e.end, e.raw) for e in entries]

    def _keys(self) -> Counter:
        return Counter(e.key for e in self.entries)

    def _deletion_end(self, e: Entry) -> int:
        end = e.end
        while end < len(self.text) and self.text[end] in "\r\n":   # no hole left behind
            end += 1
        return end

    # ------------------------------------------------------------ mutation
    def replace_entry(self, key: str, new_raw: str | None):
        """Replace (or delete when new_raw is None) the entry with the given key."""
        self.replace_many({key: new_raw})

    def replace_many(self, new_raws: dict[str, str | None]):
        """Replace (or with None: delete) several entries in one atomic write: {key: new raw text}."""
        self.reload_if_changed()
        keys = self._keys()
        edits = []
        for k, raw in new_raws.items():
            e = self.by_key.get(k)
            if e is None:
                raise KeyError(k)
            keys[k] -= 1
            if raw is None:
                edits.append((e.start, self._deletion_end(e), "", None))
            else:
                keys[validate_entry(raw).key] += 1
                edits.append((e.start, e.end, raw.strip(), 0))
        self._splice(edits, +keys)

    def append_entry(self, raw: str) -> str:
        """Append a new entry (before a trailing JabRef @Comment if present). Returns key."""
        self.reload_if_changed()
        e = validate_entry(raw)
        if e.key in self.by_key:
            raise KeyError(f"key {e.key} already exists")
        m = re.search(r"\n@Comment\{jabref-meta:[^\n]*\}\s*$", self.text)
        if m:
            pos = m.start() + 1
            edit = (pos, pos, raw.strip() + "\n\n", 0)
        else:
            sep = "" if self.text.endswith("\n\n") else ("\n" if self.text.endswith("\n") else "\n\n")
            pos = len(self.text)
            edit = (pos, pos, sep + raw.strip() + "\n", len(sep))
        keys = self._keys()
        keys[e.key] += 1
        self._splice([edit], keys)
        return e.key

    def set_field(self, key: str, name: str, value: str | None):
        """Set (or delete with None) one field of an entry, preserving the entry's style."""
        self.reload_if_changed()
        e = self.by_key[key]
        self.replace_entry(key, set_field_raw(e, name, value))


def _entry_text(body: str) -> str:
    """The entry at the start of `body` (which may be followed by separator newlines)."""
    return body.rstrip("\n")


def set_field_raw(e: Entry, name: str, value: str | None) -> str:
    raw = e.raw
    f = e.fields.get(name.lower())
    if f is not None:
        if value is None:
            ns = f.nstart if f.nstart >= 0 else f.vstart
            ls = raw.rfind("\n", 0, ns) + 1
            if raw[ls:ns].strip():
                # other text before it on the same line ("author = {A}, file = {x},"): cut only
                # this field (and its comma), keep its neighbours
                cs = ns
                while cs > 0 and raw[cs - 1] in " \t":
                    cs -= 1
                ce = f.vend
                if ce < len(raw) and raw[ce] == ",":
                    ce += 1
                return raw[:cs] + raw[ce:]
            # remove the whole line "  name = {value},"
            le = f.vend
            if le < len(raw) and raw[le] == ",":
                le += 1
            else:
                # last field without trailing comma: drop the comma before it
                p = len(raw[:ls].rstrip())
                if p > 0 and raw[p - 1] == "," and any(
                        g.vend <= p - 1 for g in e.fields.values() if g is not f):
                    raw = raw[:p - 1] + raw[p:]
                    ls -= 1
                    le -= 1
            while le < len(raw) and raw[le] in " \t":
                le += 1
            if le < len(raw) and raw[le] == "\n":
                le += 1
            return raw[:ls] + raw[le:]
        return raw[:f.vstart] + "{" + value + "}" + raw[f.vend:]
    if value is None:
        return raw
    indent, width, upper = _field_style(e)
    fname = name.capitalize() if upper else name.lower()
    line = f"{indent}{fname.ljust(width)} = {{{value}}}"
    if e.fields:
        last = max(e.fields.values(), key=lambda x: x.vend)
        j = _skip_ws(raw, last.vend)
        if j < len(raw) and raw[j] == ",":
            return raw[:j + 1] + "\n" + line + "," + raw[j + 1:]
        return raw[:last.vend] + ",\n" + line + raw[last.vend:]
    close = raw.rstrip().rfind("}")
    return raw[:close].rstrip() + "\n" + line + ",\n" + raw[close:]


def _field_style(e: Entry) -> tuple[str, int, bool]:
    indent, width, upper = "  ", 0, False
    if e.fields:
        first = min(e.fields.values(), key=lambda x: x.vstart)
        ls = e.raw.rfind("\n", 0, first.vstart) + 1
        line = e.raw[ls:first.vstart]
        m = re.match(r"([ \t]*)(\S+?)(\s*)=", line)
        if m:
            indent = m.group(1)
            width = len(m.group(2)) + len(m.group(3)) - 1 if m.group(3) else len(m.group(2))
            upper = m.group(2)[:1].isupper()
    width = max(width, len(max(e.fields, key=len)) if e.fields else 0)
    return indent, width, upper


def format_entry(etype: str, key: str, fields: list[tuple[str, str]]) -> str:
    """Format a new entry in the aligned, lowercase JabRef style used in papers.bib."""
    fields = [(k.lower(), v) for k, v in fields if v is not None and str(v).strip() != ""]
    width = max((len(k) for k, _ in fields), default=0)
    lines = [f"@{etype}{{{key},"]
    for k, v in fields:
        lines.append(f"  {k.ljust(width)} = {{{v}}},")
    lines.append("}")
    return "\n".join(lines)


def normalize_entry(raw: str, drop: tuple[str, ...] = ()) -> str:
    """Re-format foreign BibTeX (e.g. from MathSciNet) into the house style."""
    e = parse_entry(raw.strip())
    etype = e.type.lower()
    etype = {"inproceedings": "InProceedings", "incollection": "InCollection",
             "phdthesis": "PhdThesis", "mastersthesis": "MastersThesis",
             "inbook": "InBook", "techreport": "TechReport"}.get(etype, etype.capitalize())
    order = ["author", "editor", "title", "booktitle", "journal", "fjournal", "series",
             "publisher", "address", "edition", "year", "volume", "number", "pages", "isbn",
             "issn", "doi", "url", "eprint", "archiveprefix", "primaryclass", "note",
             "mrclass", "mrnumber", "mrreviewer"]
    items = []
    for name, f in e.fields.items():
        if name in drop:
            continue
        v = re.sub(r"\s+", " ", f.value).strip()
        if v:
            items.append((name, v))
    items.sort(key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order))
    return format_entry(etype, e.key, items)
