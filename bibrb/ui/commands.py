"""The slash commands, their completions, and the labels of the lists ("modes")."""

from __future__ import annotations

from dataclasses import dataclass



@dataclass
class Command:
    name: str
    args: str
    help: str
    alias: tuple[str, ...] = ()
    group: str = ""
    modes: tuple[str, ...] = ()     # only offered in these lists (e.g. /as in the journals list)
    key: str = ""                   # its key, e.g. "^g"


@dataclass
class CommandGroup:
    """A heading in the command menu (not selectable)."""
    title: str


# the command menu's sections, in this order
GROUPS = ["List", "Selected entry", "Add papers", "Library"]
GROUP_OF = {
    "library": "List", "filter": "List", "sort": "List", "text": "List", "check": "List", "mark": "List",
    "all": "List", "as": "List",
    "open": "Selected entry", "history": "Selected entry", "link": "Selected entry", "unlink": "Selected entry", "download": "Selected entry",
    "edit": "Selected entry", "copy": "Selected entry", "groups": "Selected entry",
    "arxiv": "Add papers", "mr": "Add papers",
    "cites": "Library", "export": "Library", "undo": "Library", "reload": "Library", "commit": "Library",
    "pull": "Library", "help": "Library", "quit": "Library",
}


COMMANDS = [
    Command("filter", "[au: y: j: g:]", "filter by author, year, journal, group (tab completes; empty clears)", ("f",)),
    Command("groups", "", "add / remove groups of the selected entry", ("group",), key="^g"),
    Command("sort", "[author|year]", "sort by last name then year, or year then last name"),
    Command("arxiv", "[query]", "search arXiv (empty: use selected entry / file)", ("a",)),
    Command("mr", "[query]", "search MathSciNet (au: ti: y:, or MR number)", ("mathscinet", "m")),
    Command("as", "<journal>", "use this name for the selected journal", modes=("journals",)),
    Command("library", "", "back to the library", ("lib", "l")),
    Command("link", "", "link a document to the selected entry", key="^l"),
    Command("open", "", "open the selected document", key="^o"),
    Command("edit", "", "edit the selected entry in $EDITOR", key="^e"),
    Command("copy", "", "copy the citation key (with entries marked: all their keys)", key="^y"),
    Command("download", "", "download the PDF of the selected entry, or of all marked (DOI, else arXiv)", key="^d"),
    Command("unlink", "", "remove the file field of the selected entry"),
    Command("history", "[key]", "the versions of the selected entry in git; ⏎ restores one"),
    Command("check", "[what]", "overview of all checks with counts; /check <what> opens one (tab lists them)"),
    Command("text", "<words>", 'search the text of all PDFs (every word must occur, "a phrase" in quotes)'),
    Command("cites", "<file.tex|folder>", "write the .bib file of a LaTeX project: the entries it \\cites (cleaned like /export)"),
    Command("all", "[score]", "accept all suggestions of this list (asks first; /all 95: score ≥ 95)", ("acceptall",),
            modes=("match", "find", "dups", "eprints", "publish", "versions")),
    Command("mark", "<words>|all|none", "mark the entries matching the words (and /filter), all, or none", key="^t"),
    Command("export", "[marked FILE]", "write all.bib for LaTeX and the iPad indexes; marked FILE: only the marked entries"),
    Command("undo", "", "undo the last change to papers.bib (asks first)", key="^z"),
    Command("reload", "", "re-read papers.bib and rescan document folders", key="^r"),
    Command("help", "", "keys and commands", ("?",)),
    Command("commit", "[message]", "git: commit papers.bib (and push)"),
    Command("pull", "", "git: get changes pushed from other machines"),
    Command("quit", "", "exit (offers to commit and push first)", ("q", "exit")),
]

# /check <name>: the review lists (the names also work alone, e.g. /unlinked)
CHECKS = [
    Command("broken", "", "entries whose file is missing on disk  (!pdf)"),
    Command("nopdf", "", "entries without a file  (same as typing -pdf in the library)"),
    Command("unlinked", "", "documents not linked to any entry", ("files",)),
    Command("identify", "[words]", "unlinked documents: ⏎ finds BibTeX online; with words (papers, books, inbox) all", ("find",)),
    Command("autolink", "", "suggest entry ↔ file links for unlinked PDFs", ("match",)),
    Command("duplicates", "", "find duplicate entries and merge them", ("dups",)),
    Command("journals", "[all]", "unify spellings of journal names (recommends ISO 4)", ("uniformize",)),
    Command("mismatches", "[words]", "linked PDFs that seem to be a different paper (checks the PDF's first pages)"),
    Command("arxivids", "[words]", "find missing arXiv ids (eprint) for entries: MathSciNet, then arXiv", ("eprints",)),
    Command("published", "[words]", "find published versions (MathSciNet) of arXiv preprints and replace them"),
    Command("updates", "[words]", "check linked arXiv PDFs for newer arXiv versions and replace them", ("versions",)),
]
for _c in COMMANDS:
    _c.group = GROUP_OF[_c.name]
for _c in CHECKS:
    _c.group = "List"

# the list each check opens (for commands offered only there, e.g. /all, /as)
CHECK_MODE = {"broken": "library", "nopdf": "library", "unlinked": "files", "identify": "find",
              "autolink": "match", "duplicates": "dups", "journals": "journals", "mismatches": "mismatches",
              "arxivids": "eprints", "published": "publish", "updates": "versions"}

CMD_BY_NAME = {n: c for c in COMMANDS + CHECKS for n in (c.name, *c.alias)}
CHECK_BY_NAME = {n: c for c in CHECKS for n in (c.name, *c.alias)}


@dataclass
class Completion:
    label: str
    insert: str | None   # full new prompt text, None = not insertable (just a hint)
    detail: str = ""

MODE_LABEL = {
    "library": "",
    "arxiv": "arXiv",
    "mr": "MathSciNet",
    "files": "unlinked",
    "match": "autolink",
    "journals": "journals",
    "find": "identify",
    "dups": "duplicates",
    "eprints": "arXiv ids",
    "versions": "updates",
    "mismatches": "mismatches",
    "cites": "cites",
    "check": "check",
    "text": "full text",
    "history": "history",
    "publish": "published",
    "cmd": "",
}
PLACEHOLDER = {
    "library": "Search papers.bib  ·  / for commands",
    "arxiv": "Search arXiv — words, au:name, ti:word, cat:math.PR, or an arXiv id",
    "mr": "Search MathSciNet — au:name ti:words y:2020, or an MR number",
    "files": "Filter unlinked documents",
    "match": "Filter suggestions",
    "journals": "Filter journals",
    "find": "Filter documents",
    "dups": "Filter duplicates",
    "eprints": "Filter entries",
    "versions": "Filter entries",
    "mismatches": "Filter entries",
    "cites": "Filter cited keys",
    "check": "Filter checks",
    "text": "Search the text of all PDFs",
    "history": "Filter versions",
    "publish": "Filter entries",
}


def menu(typed: str, mode: str = "") -> tuple[list, Command | None]:
    """The command menu for what was typed after "/" in list `mode`: the matching commands under
    their group headings, and the command to select (an exact match, else the first)."""
    typed = typed.lower()
    match = [c for c in COMMANDS if (not c.modes or mode in c.modes)
             and (c.name.startswith(typed) or any(a.startswith(typed) for a in c.alias))]
    rows: list = []
    for g in GROUPS:
        cs = [c for c in match if c.group == g]
        if cs:
            rows += [CommandGroup(g)] + cs
    exact = CMD_BY_NAME.get(typed)
    return rows, (exact if exact in match else (match[0] if match else None))
