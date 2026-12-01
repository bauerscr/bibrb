"""The slash commands, their completions, and the labels of the lists ("modes")."""

from __future__ import annotations

from dataclasses import dataclass



@dataclass
class Command:
    name: str
    args: str
    help: str
    alias: tuple[str, ...] = ()


COMMANDS = [
    Command("filter", "[au: y: j: g:]", "filter by author, year, journal, group (tab completes; empty clears)", ("f",)),
    Command("groups", "", "add / remove groups of the selected entry                ^g", ("group",)),
    Command("sort", "[author|year]", "sort by last name then year, or year then last name"),
    Command("arxiv", "[query]", "search arXiv (empty: use selected entry / file)", ("a",)),
    Command("mr", "[query]", "search MathSciNet (au: ti: y:, or MR number)", ("mathscinet", "m")),
    Command("journals", "[all]", "unify spellings of journal names (recommends ISO 4)", ("uniformize",)),
    Command("as", "<journal>", "/journals: use this name for the selected journal"),
    Command("unlinked", "", "documents not linked to any entry", ("files",)),
    Command("identify", "[words]", "unlinked documents: ⏎ finds BibTeX online; with words (papers, books, inbox) all", ("find",)),
    Command("autolink", "", "suggest entry ↔ file links for unlinked PDFs", ("match",)),
    Command("library", "", "back to the library", ("lib", "l")),
    Command("nopdf", "", "library: entries without a file  (same as typing -pdf)"),
    Command("broken", "", "library: entries whose file is missing  (!pdf)"),
    Command("link", "", "link a document to the selected entry          ^l"),
    Command("open", "", "open the selected document                     ^o"),
    Command("edit", "", "edit the selected entry in $EDITOR             ^e"),
    Command("copy", "", "copy the citation key                          ^y"),
    Command("download", "", "download the PDF of the selected entry (DOI, else arXiv)         ^d"),
    Command("published", "[words]", "find published versions (MathSciNet) of arXiv preprints and replace them"),
    Command("updates", "[words]", "check linked arXiv PDFs for newer arXiv versions and replace them", ("versions",)),
    Command("arxivids", "[words]", "find missing arXiv ids (eprint) for entries: MathSciNet, then arXiv", ("eprints",)),
    Command("unlink", "", "remove the file field of the selected entry"),
    Command("duplicates", "", "find duplicate entries and merge them", ("dups",)),
    Command("mismatches", "[words]", "linked PDFs that seem to be a different paper (checks the PDF's first pages)"),
    Command("all", "[score]", "accept all suggestions of the current review list (asks first)", ("acceptall",)),
    Command("export", "", "write all.bib for LaTeX (export_file) and the iPad index (index_file)"),
    Command("reload", "", "re-read papers.bib and rescan document folders  ^r"),
    Command("help", "", "keys and commands", ("?",)),
    Command("commit", "[message]", "git: commit papers.bib (and push)"),
    Command("pull", "", "git: get changes pushed from other machines"),
    Command("quit", "", "exit (offers to commit and push first)", ("q", "exit")),
]
CMD_BY_NAME = {n: c for c in COMMANDS for n in (c.name, *c.alias)}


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
    "publish": "Filter entries",
}
