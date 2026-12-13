package org.bibrb.reader

import androidx.sqlite.SQLiteConnection
import androidx.sqlite.SQLiteException
import androidx.sqlite.driver.bundled.BundledSQLiteDriver
import androidx.sqlite.driver.bundled.SQLITE_OPEN_READONLY
import androidx.sqlite.driver.bundled.SQLITE_OPEN_URI
import java.io.File

/** A document found by full-text search, with the pages where the words are. */
data class TextHit(
    val rel: String,             // path relative to the library folder
    val pages: List<Int>,        // pages with all the words (else: with the first word)
    val together: Boolean,       // all words on one page somewhere
    val score: Double,           // relevance of the best page (bm25: lower is better)
)

/** Pages of one document matching an FTS5 expression, and the best bm25 score among them. */
class DocPages(val pages: MutableSet<Int> = mutableSetOf(), var score: Double = 0.0)

/**
 * `.bibrb/fulltext.sqlite`, written by /export in bibrb: an SQLite FTS5 index with one row per
 * page (row id = document id * 100000 + page). Read-only; same search rules as the terminal app:
 * every word (or "quoted phrase") must occur in the document; documents with the words together
 * on a page come first, ordered by their best page.
 *
 * Not thread-safe: use it from one thread at a time.
 */
class FullTextIndex private constructor(private val db: SQLiteConnection) : AutoCloseable {
    val docs = HashMap<Long, String>()        // document id -> relative path

    val count: Int get() = docs.size

    override fun close() = db.close()

    /** doc id -> pages and best bm25 score for an FTS5 expression; null if FTS5 cannot parse it. */
    private fun pages(expr: String): Map<Long, DocPages>? {
        val out = HashMap<Long, DocPages>()
        return try {
            db.prepare("SELECT rowid, bm25(fts) FROM fts WHERE fts MATCH ?").use { st ->
                st.bindText(1, expr)
                while (st.step()) {
                    val rowid = st.getLong(0)
                    val score = st.getDouble(1)
                    val d = out.getOrPut(rowid / PAGES_PER_DOC) { DocPages() }
                    d.pages.add((rowid % PAGES_PER_DOC).toInt())
                    d.score = minOf(d.score, score)
                }
            }
            out
        } catch (e: SQLiteException) {
            null
        }
    }

    fun search(text: String, limit: Int = 1000): List<TextHit> = rank(text, docs, limit) { pages(it) }

    companion object {
        const val VERSION = 3                  // bibrb/fulltext.py VERSION
        const val PAGES_PER_DOC = 100_000L

        /** Open the index in place; null if it is missing, unreadable or of another version. */
        fun open(file: File): FullTextIndex? {
            if (!file.isFile) return null
            return try {
                // immutable: no locking and no journal files next to it (the folder is synced)
                val uri = file.toURI().toString() + "?immutable=1"
                val db = BundledSQLiteDriver().open(uri, SQLITE_OPEN_READONLY or SQLITE_OPEN_URI)
                val version = db.prepare("PRAGMA user_version").use { if (it.step()) it.getLong(0).toInt() else -1 }
                if (version != VERSION) {
                    db.close()
                    return null
                }
                val idx = FullTextIndex(db)
                db.prepare("SELECT id, rel FROM docs").use { st ->
                    while (st.step()) {
                        if (!st.isNull(1)) idx.docs[st.getLong(0)] = st.getText(1)
                    }
                }
                idx
            } catch (e: SQLiteException) {
                null
            }
        }

        /** FTS5 terms: each word (a hyphenated word is a phrase) or "quoted phrase", quoted for FTS5. */
        fun terms(text: String): List<String> {
            val out = mutableListOf<String>()
            var inQuote = false
            val current = StringBuilder()
            fun phrase(s: String) {
                val words = s.split(Regex("[^\\p{L}\\p{N}_]+")).filter { it.isNotEmpty() }
                if (words.isNotEmpty()) out.add("\"" + words.joinToString(" ") + "\"")
            }
            fun flush() {
                if (inQuote) phrase(current.toString())
                else current.split(' ', '\t', '\n').filter { it.isNotEmpty() }.forEach(::phrase)
                current.clear()
            }
            for (ch in text) {
                if (ch == '"') {
                    flush()
                    inQuote = !inQuote
                } else {
                    current.append(ch)
                }
            }
            flush()
            return out
        }

        /** The words to highlight and to look for in passages (without the FTS5 quotes). */
        fun words(text: String): List<String> = terms(text).map { it.trim('"') }

        /** Combine the per-term matches into ranked hits (separate from SQLite, for the tests). */
        fun rank(
            text: String,
            docs: Map<Long, String>,
            limit: Int = 1000,
            pages: (String) -> Map<Long, DocPages>?,
        ): List<TextHit> {
            val ts = terms(text)
            if (ts.isEmpty()) return emptyList()
            val together = pages(ts.joinToString(" AND ")) ?: return emptyList()
            val perTerm: List<Map<Long, DocPages>> =
                if (ts.size > 1) ts.map { pages(it) ?: return emptyList() } else listOf(together)
            val ids = perTerm[0].keys.toMutableSet()
            for (p in perTerm.drop(1)) ids.retainAll(p.keys)
            val hits = ids.mapNotNull { d ->
                val rel = docs[d] ?: return@mapNotNull null
                val both = together[d]
                if (both != null && both.pages.isNotEmpty()) {
                    TextHit(rel, both.pages.sorted(), true, both.score)
                } else {
                    TextHit(rel, perTerm[0][d]?.pages?.sorted() ?: emptyList(), false, 0.0)
                }
            }
            return hits.sortedWith(
                compareByDescending<TextHit> { it.together }.thenBy { it.score }.thenBy { it.rel }
            ).take(limit)
        }
    }
}
