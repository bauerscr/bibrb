package org.bibrb.reader

import org.json.JSONArray
import org.json.JSONObject

/** `.bibrb/index.json`, written by `/export` in bibrb (see bibrb/index.py). */
class LibraryIndex(
    val version: Int,
    val generated: String,
    val bibfile: String,
    val count: Int,
    val journals: Map<String, Int>,
    val entries: List<BibEntry>,
) {
    companion object {
        fun parse(json: String): LibraryIndex {
            val o = JSONObject(json)
            val js = o.optJSONObject("journals")
            val journals = buildMap {
                js?.keys()?.forEach { k -> put(k, js.optInt(k)) }
            }
            val arr = o.getJSONArray("entries")
            val entries = ArrayList<BibEntry>(arr.length())
            for (i in 0 until arr.length()) entries.add(BibEntry.from(arr.getJSONObject(i)))
            return LibraryIndex(
                version = o.optInt("version"),
                generated = o.optString("generated"),
                bibfile = o.optString("bibfile"),
                count = o.optInt("count", entries.size),
                journals = journals,
                entries = entries,
            )
        }
    }
}

class BibEntry(
    val key: String,
    val type: String,
    val authors: List<String>,
    val editors: List<String>,
    val title: String,
    val year: String,
    val journal: String,
    val booktitle: String,
    val publisher: String,
    val volume: String,
    val number: String,
    val pages: String,
    val doi: String,
    val arxiv: String,
    val mr: String,
    val url: String,
    val groups: List<String>,
    val files: List<String>,
    val status: String,          // ok | missing | none (as seen on the computer)
    val search: String,          // pre-normalised search text
    val names: String,           // " last1 last2 …" (normalised)
    val titlewords: String,      // " word word …" (normalised)
    val bibtex: String,
) {
    override fun equals(other: Any?) = other is BibEntry && other.key == key
    override fun hashCode() = key.hashCode()

    val people: List<String> get() = authors.ifEmpty { editors }

    /** "Last1, Last2" or "Last1 et al." */
    val shortAuthors: String
        get() {
            val last = people.map { lastName(it) }
            return if (last.size > 3) "${last[0]} et al." else last.joinToString(", ")
        }

    val venue: String
        get() = when {
            journal.isNotEmpty() -> buildString {
                append(journal)
                if (volume.isNotEmpty()) append(" $volume")
                if (pages.isNotEmpty()) append(", $pages")
            }
            booktitle.isNotEmpty() -> booktitle
            publisher.isNotEmpty() -> publisher
            arxiv.isNotEmpty() -> "arXiv:$arxiv"
            else -> ""
        }

    /** First four-digit year, e.g. "1980/81" → 1980. */
    val yearValue: Int? by lazy { YEAR_RE.find(year)?.value?.toInt() }

    val hasFile: Boolean get() = files.isNotEmpty()

    val displayTitle: String get() = title.ifEmpty { key }

    companion object {
        private val YEAR_RE = Regex("\\d{4}")

        private fun JSONObject.str(k: String) = if (isNull(k)) "" else optString(k, "")
        private fun JSONObject.list(k: String): List<String> {
            val a: JSONArray = optJSONArray(k) ?: return emptyList()
            return List(a.length()) { a.optString(it) }
        }

        fun from(o: JSONObject) = BibEntry(
            key = o.str("key"), type = o.str("type"),
            authors = o.list("authors"), editors = o.list("editors"),
            title = o.str("title"), year = o.str("year"), journal = o.str("journal"),
            booktitle = o.str("booktitle"), publisher = o.str("publisher"),
            volume = o.str("volume"), number = o.str("number"), pages = o.str("pages"),
            doi = o.str("doi"), arxiv = o.str("arxiv"), mr = o.str("mr"), url = o.str("url"),
            groups = o.list("groups"), files = o.list("files"), status = o.str("status"),
            search = o.str("search"), names = o.str("names"), titlewords = o.str("titlewords"),
            bibtex = o.str("bibtex"),
        )
    }
}

/** What the drawer shows. */
sealed class Shelf {
    data object All : Shelf()
    data object Recent : Shelf()
    data class Folder(val name: String) : Shelf()
    data class Group(val name: String) : Shelf()

    val title: String
        get() = when (this) {
            All -> "All papers"
            Recent -> "Recently opened"
            is Folder -> name
            is Group -> name
        }
}

/** A filter shown as a chip above the list (an author, a journal). */
data class FilterToken(val kind: Kind, val value: String) {
    enum class Kind { Author, Journal }

    fun matches(e: BibEntry): Boolean = when (kind) {
        Kind.Author -> e.names.contains(" " + authorToken(value))
        Kind.Journal -> normalize(e.journal) == normalize(value)
    }

    companion object {
        fun author(name: String) = FilterToken(Kind.Author, lastName(name))
    }
}

/** A name with a count (drawer folders and groups, journals). */
data class NamedCount(val name: String, val count: Int)

/** "Bauerschmidt, Roland" → "Bauerschmidt"; "Roland Bauerschmidt" → "Bauerschmidt". */
fun lastName(name: String): String {
    val comma = name.indexOf(',')
    if (comma >= 0) return name.substring(0, comma).trim()
    return name.split(' ').lastOrNull { it.isNotEmpty() } ?: name
}

enum class SearchScope { Papers, FullText }

/** A PDF to show at a page (a full-text hit), with the words to highlight. */
data class PageView(
    val path: String,
    val title: String,
    val pages: List<Int>,        // the matching pages, to step through
    val start: Int,
    val words: List<String>,
)

/** A short passage around the first search word on a page. */
data class Snippet(val page: Int, val text: String) {
    companion object {
        private val WS = Regex("\\s+")

        fun find(pageText: String, words: List<String>, page: Int): Snippet? {
            val text = pageText.replace(WS, " ")
            val first = words.firstOrNull() ?: return null
            val r = findFolded(text, first) ?: return null
            val lo = maxOf(0, r.first - 70)
            val hi = minOf(text.length, r.last + 1 + 150)
            val s = text.substring(lo, hi).trim()
            return Snippet(page, (if (lo > 0) "…" else "") + s + (if (hi < text.length) "…" else ""))
        }
    }
}

/**
 * Where `word` occurs in `text`, ignoring case and accents (positions in `text`).
 * Folds character by character so that the positions stay those of the original text.
 */
fun findFolded(text: String, word: String): IntRange? {
    val w = normalize(word)
    if (w.isEmpty()) return null
    val folded = StringBuilder()
    val origin = ArrayList<Int>(text.length)
    for ((i, ch) in text.withIndex()) {
        val f = normalize(ch.toString())
        folded.append(f)
        repeat(f.length) { origin.add(i) }
    }
    val at = folded.indexOf(w)
    if (at < 0) return null
    return origin[at]..origin[at + w.length - 1]
}
