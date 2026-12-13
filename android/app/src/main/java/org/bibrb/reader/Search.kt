package org.bibrb.reader

import java.text.Normalizer

/**
 * Same search rules as the terminal app (and the iPad app): every word must occur (accents /
 * case ignored); filters `au:name` (start of a last name; all must match), `y:2020`,
 * `y:2015-2020`, `y:2020-`, `y:-1990`, `j:journal words` (runs to the next filter; several j:
 * are OR-ed), `+pdf` / `-pdf`.
 */
class SearchQuery(text: String) {
    val terms = mutableListOf<String>()
    val authors = mutableListOf<String>()
    val journals = mutableListOf<String>()
    var yearLo: Int? = null
        private set
    var yearHi: Int? = null
        private set
    var pdf: Boolean? = null
        private set

    val isEmpty: Boolean
        get() = terms.isEmpty() && authors.isEmpty() && journals.isEmpty() &&
            yearLo == null && yearHi == null && pdf == null

    init {
        var journalWords: MutableList<String>? = null       // collecting the words of a j: filter
        for (tok in text.split(' ', '\t').filter { it.isNotEmpty() }) {
            val low = tok.lowercase()
            val isAuthor = low.startsWith("au:") || low.startsWith("a:")
            val isFilter = isAuthor || low.startsWith("y:") || low.startsWith("j:") ||
                low == "+pdf" || low == "-pdf"
            if (isFilter && journalWords != null) {
                if (journalWords.isNotEmpty()) journals.add(normalize(journalWords.joinToString(" ")))
                journalWords = null
            }
            when {
                isAuthor -> {
                    val value = tok.substringAfter(':', "")
                    if (value.isNotEmpty()) authors.add(normalize(value))
                }
                low.startsWith("y:") -> {
                    val parts = tok.substring(2).split('-').map { it.toIntOrNull() }
                    if (parts.size == 1) { yearLo = parts[0]; yearHi = parts[0] }
                    else if (parts.size == 2) { yearLo = parts[0]; yearHi = parts[1] }
                }
                low.startsWith("j:") -> {
                    val value = tok.substring(2)
                    journalWords = if (value.isEmpty()) mutableListOf() else mutableListOf(value)
                }
                low == "+pdf" || low == "-pdf" -> pdf = (low == "+pdf")
                journalWords != null -> journalWords.add(tok)
                else -> terms.add(normalize(tok))
            }
        }
        journalWords?.let { if (it.isNotEmpty()) journals.add(normalize(it.joinToString(" "))) }
    }

    fun matches(e: BibEntry): Boolean {
        pdf?.let { if (e.hasFile != it) return false }
        if (yearLo != null || yearHi != null) {
            val y = e.yearValue ?: return false
            yearLo?.let { if (y < it) return false }
            yearHi?.let { if (y > it) return false }
        }
        for (a in authors) if (!e.names.contains(" $a")) return false
        if (journals.isNotEmpty()) {
            val j = normalize(e.journal)
            if (journals.none { j.contains(it) }) return false
        }
        for (t in terms) if (!e.search.contains(t)) return false
        return true
    }

    /** Like the TUI: key 5, last name (word start) 3, title (word start) 2. */
    fun score(e: BibEntry): Int {
        var s = 0
        for (t in terms) {
            s += when {
                t == e.key.lowercase() -> 5
                e.names.contains(" $t") -> 3
                e.titlewords.contains(" $t") -> 2
                else -> 0
            }
        }
        return s
    }
}

enum class SortOrder(val label: String) {
    Relevance("Relevance / recently added"),
    Author("Author, then year"),
    YearNew("Year (newest first)"),
    YearOld("Year (oldest first)"),
}

/**
 * Search token for an author: the last word of the last name ("van der Berg" → "berg",
 * "Lévy-Bruhl" → "bruhl"), normalised; matched at word starts of the entry's last names.
 */
fun authorToken(name: String): String {
    val comma = name.indexOf(',')
    val last = if (comma >= 0) name.substring(0, comma) else (name.split(' ').lastOrNull { it.isNotEmpty() } ?: name)
    val n = normalize(last)
    return n.split(Regex("[^\\p{L}\\p{N}]+")).lastOrNull { it.isNotEmpty() } ?: n
}

private val MARKS = Regex("\\p{Mn}+")
private val SPECIAL = listOf("ß" to "ss", "ø" to "o", "ł" to "l", "æ" to "ae", "œ" to "oe", "ı" to "i")

/** Lowercase, without accents and the usual special letters, like bibrb's latex.normalize. */
fun normalize(s: String): String {
    var t = Normalizer.normalize(s, Normalizer.Form.NFKD).replace(MARKS, "").lowercase()
    for ((a, b) in SPECIAL) if (t.contains(a)) t = t.replace(a, b)
    return t
}

fun search(entries: List<BibEntry>, text: String, sort: SortOrder): List<BibEntry> {
    val q = SearchQuery(text)
    // index order is file order; recently added entries are at the end
    val res = entries.withIndex().filter { q.matches(it.value) }
    val sorted = when (sort) {
        SortOrder.Relevance ->
            if (q.terms.isEmpty()) res.sortedByDescending { it.index }
            else res.sortedWith(compareByDescending<IndexedValue<BibEntry>> { q.score(it.value) }
                .thenByDescending { it.index })
        SortOrder.Author ->
            res.sortedWith(compareBy<IndexedValue<BibEntry>> { it.value.names }
                .thenBy { it.value.yearValue ?: 9999 })
        SortOrder.YearNew, SortOrder.YearOld -> {
            val newest = sort == SortOrder.YearNew
            res.sortedWith { a, b ->
                val ya = a.value.yearValue
                val yb = b.value.yearValue
                when {
                    ya != yb -> when {
                        ya == null -> 1                  // no year: last
                        yb == null -> -1
                        newest -> yb.compareTo(ya)
                        else -> ya.compareTo(yb)
                    }
                    else -> a.value.names.compareTo(b.value.names)
                }
            }
        }
    }
    return sorted.map { it.value }
}
