package org.bibrb.reader

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File

class SearchTest {
    private fun entry(
        key: String, title: String = "", authors: List<String> = emptyList(), year: String = "",
        journal: String = "", files: List<String> = emptyList(),
    ): BibEntry {
        val lasts = authors.map { lastName(it) }
        return BibEntry(
            key = key, type = "article", authors = authors, editors = emptyList(), title = title, year = year,
            journal = journal, booktitle = "", publisher = "", volume = "", number = "", pages = "", doi = "",
            arxiv = "", mr = "", url = "", groups = emptyList(), files = files, status = "none",
            search = normalize("$key $title ${authors.joinToString(" ")} $year $journal"),
            names = " " + lasts.joinToString(" ") { normalize(it) },
            titlewords = " " + normalize(title).split(Regex("[^a-z0-9]+")).filter { it.isNotEmpty() }.joinToString(" "),
            bibtex = "@article{$key}",
        )
    }

    private val lib = listOf(
        entry("A1", "Log-Sobolev inequality", listOf("Bauerschmidt, Roland", "Bodineau, Thierry"), "2019",
            "Probab. Theory Related Fields", listOf("papers/a1.pdf")),
        entry("B2", "Gaussian free field", listOf("Lévy, Paul"), "1980/81", "Ann. Probab."),
        entry("C3", "Renormalisation group", listOf("Brydges, David"), "2015", "J. Stat. Phys.", listOf("papers/c3.pdf")),
        entry("D4", "No year at all", listOf("van der Berg, Jan")),
    )

    @Test fun normalizeFoldsAccentsAndSpecialLetters() {
        assertEquals("levy", normalize("Lévy"))
        assertEquals("strasse", normalize("Straße"))
        assertEquals("lukasz", normalize("Łukasz"))
        assertEquals("fi", normalize("ﬁ"))
    }

    @Test fun authorTokens() {
        assertEquals("berg", authorToken("van der Berg, Jan"))
        assertEquals("bruhl", authorToken("Lévy-Bruhl"))
        assertEquals("Bauerschmidt", lastName("Roland Bauerschmidt"))
        assertEquals("van der Berg", lastName("van der Berg, Jan"))
    }

    @Test fun yearValueTakesFirstFourDigits() {
        assertEquals(1980, lib[1].yearValue)
        assertNull(lib[3].yearValue)
    }

    @Test fun shortAuthors() {
        assertEquals("Bauerschmidt, Bodineau", lib[0].shortAuthors)
        assertEquals("A et al.", entry("x", authors = listOf("A, x", "B, y", "C, z", "D, w")).shortAuthors)
    }

    @Test fun queryParsing() {
        val q = SearchQuery("gauss au:Lévy y:1970-1990 j:Ann. Probab. +pdf")
        assertEquals(listOf("gauss"), q.terms)
        assertEquals(listOf("levy"), q.authors)
        assertEquals(listOf("ann. probab."), q.journals)
        assertEquals(1970, q.yearLo)
        assertEquals(1990, q.yearHi)
        assertEquals(true, q.pdf)
        val open = SearchQuery("y:2020-")
        assertEquals(2020, open.yearLo)
        assertNull(open.yearHi)
        assertTrue(SearchQuery("  ").isEmpty)
    }

    @Test fun filters() {
        fun keys(t: String, s: SortOrder = SortOrder.Relevance) = search(lib, t, s).map { it.key }
        assertEquals(listOf("A1"), keys("sobolev"))
        assertEquals(listOf("B2"), keys("levy"))                   // accents ignored
        assertEquals(listOf("C3", "A1"), keys("+pdf"))             // newest added first
        assertEquals(listOf("D4", "B2"), keys("-pdf"))
        assertEquals(listOf("C3", "A1"), keys("y:2010-", SortOrder.YearOld))
        assertEquals(listOf("C3"), keys("j:Stat"))
        assertEquals(listOf("B2", "C3"), keys("j:Stat j:Ann", SortOrder.YearOld))   // several j: are OR-ed
        assertEquals(listOf("A1"), keys("au:bod"))
        assertEquals(listOf("A1", "C3", "B2", "D4"), keys("", SortOrder.YearNew))   // no year last
    }

    @Test fun relevancePrefersNamesOverTitles() {
        val l = listOf(entry("x1", "Brydges in the title"), entry("x2", "Other", listOf("Brydges, David")))
        assertEquals(listOf("x2", "x1"), search(l, "brydges", SortOrder.Relevance).map { it.key })
    }

    @Test fun filterTokens() {
        assertTrue(FilterToken.author("Thierry Bodineau").matches(lib[0]))
        assertFalse(FilterToken.author("Bodineau").matches(lib[1]))
        assertTrue(FilterToken(FilterToken.Kind.Journal, "J. Stat. Phys.").matches(lib[2]))
    }

    @Test fun ftsTerms() {
        assertEquals(listOf("\"log Sobolev\"", "\"Polchinski\""), FullTextIndex.terms("log-Sobolev Polchinski"))
        assertEquals(listOf("\"free field\"", "\"gauss\""), FullTextIndex.terms("\"free field\" gauss"))
        assertEquals(listOf("log Sobolev"), FullTextIndex.words("log-Sobolev"))
        assertTrue(FullTextIndex.terms("  -- ").isEmpty())
    }

    @Test fun rankPutsWordsTogetherFirst() {
        val docs = mapOf(1L to "papers/a.pdf", 2L to "papers/b.pdf", 3L to "papers/c.pdf")
        fun dp(vararg p: Int, score: Double = 0.0) = DocPages(p.toMutableSet(), score)
        val table = mapOf(
            "\"a\" AND \"b\"" to mapOf(2L to dp(4, score = -3.0), 3L to dp(1, 2, score = -5.0)),
            "\"a\"" to mapOf(1L to dp(1, 7), 2L to dp(4), 3L to dp(1, 2)),
            "\"b\"" to mapOf(1L to dp(3), 2L to dp(4), 3L to dp(2)),
        )
        val hits = FullTextIndex.rank("a b", docs) { table[it] }
        assertEquals(listOf("papers/c.pdf", "papers/b.pdf", "papers/a.pdf"), hits.map { it.rel })
        assertEquals(listOf(1, 7), hits[2].pages)                  // apart: the pages of the first word
        assertFalse(hits[2].together)
        assertTrue(FullTextIndex.rank("a b", docs) { null }.isEmpty())   // FTS5 could not parse it
    }

    @Test fun snippetAroundFirstWord() {
        val s = Snippet.find("x".repeat(100) + " the Lévy   process " + "y".repeat(200), listOf("levy"), 3)!!
        assertEquals(3, s.page)
        assertTrue(s.text.startsWith("…"))
        assertTrue(s.text.contains("the Lévy process"))
        assertTrue(s.text.endsWith("…"))
        assertNull(Snippet.find("nothing here", listOf("levy"), 1))
    }

    /** The real index of this computer's library, if there is one: it must parse and search. */
    @Test fun realIndex() {
        val f = File(System.getProperty("user.home"), "Literature/.bibrb/index.json")
        assumeTrue(f.isFile)
        val idx = LibraryIndex.parse(f.readText())
        assertEquals(idx.count, idx.entries.size)
        assertTrue(idx.entries.isNotEmpty())
        val withPdf = search(idx.entries, "+pdf", SortOrder.Relevance)
        assertTrue(withPdf.all { it.hasFile })
        val e = idx.entries.first { it.people.isNotEmpty() }
        assertTrue(search(idx.entries, "au:" + authorToken(e.people[0]), SortOrder.Relevance).contains(e))
    }
}
