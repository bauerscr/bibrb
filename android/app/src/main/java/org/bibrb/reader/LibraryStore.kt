package org.bibrb.reader

import android.app.Application
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.webkit.MimeTypeMap
import android.widget.Toast
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.FileProvider
import androidx.core.content.edit
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import java.io.File
import java.util.Calendar

/** The library folder (chosen once, remembered) and its index. Reads only; never writes there. */
@OptIn(ExperimentalCoroutinesApi::class)
class LibraryStore(app: Application) : AndroidViewModel(app) {
    private val prefs = app.getSharedPreferences("bibrb", Context.MODE_PRIVATE)

    var folder by mutableStateOf(prefs.getString("folder", null)?.let(::File))
        private set
    var index by mutableStateOf<LibraryIndex?>(null)
        private set
    var problem by mutableStateOf<String?>(null)
        private set
    var loading by mutableStateOf(false)
        private set

    var query by mutableStateOf("")
    var sort by mutableStateOf(SortOrder.Relevance)
    var shelf by mutableStateOf<Shelf>(Shelf.All)
    /** Only entries with a document: a filter that stays on while you change shelves. */
    var onlyWithPDF by mutableStateOf(prefs.getBoolean("onlyWithPDF", false))
        private set
    val tokens = mutableStateListOf<FilterToken>()
    var scope by mutableStateOf(SearchScope.Papers)
    var pageView by mutableStateOf<PageView?>(null)       // a PDF opened at a page (full-text hits)
    /** The entry whose details are shown (bottom sheet). */
    var selection by mutableStateOf<String?>(null)
    val recents = mutableStateListOf<String>().apply {
        addAll(prefs.getString("recentKeys", "")!!.split('\n').filter { it.isNotEmpty() })
    }

    // derived from the index when it is loaded
    private var byKey: Map<String, BibEntry> = emptyMap()
    private var entriesByFile: Map<String, List<BibEntry>> = emptyMap()
    private var folderCounts = listOf<NamedCount>()
    private var folderCountsPDF = listOf<NamedCount>()
    private var groupCounts = listOf<NamedCount>()
    private var groupCountsPDF = listOf<NamedCount>()
    private var totalPDF = 0
    private var journalCounts = listOf<NamedCount>()
    private var authorCounts = listOf<Triple<String, String, Int>>()     // token, name, count
    private var indexDate: Long? = null

    // full text: the index is used from one thread only
    private val textThread = Dispatchers.IO.limitedParallelism(1)
    var textIndex by mutableStateOf<FullTextIndex?>(null)
        private set
    private var textIndexDate: Long? = null
    var textHitsAll by mutableStateOf<List<TextHit>>(emptyList())
        private set
    private var textQuery = ""                   // the query textHitsAll belong to
    var textSearching by mutableStateOf(false)
        private set
    private var textJob: Job? = null
    private val snippets = mutableStateMapOf<String, Snippet>()
    private val snippetsTried = HashSet<String>()
    private val snippetPermits = Semaphore(2)

    init {
        if (folder != null) reload(force = true)
    }

    // MARK: results

    val results: List<BibEntry> by derivedStateOf {
        val idx = index ?: return@derivedStateOf emptyList()
        var pool = if (onlyWithPDF) idx.entries.filter { it.hasFile } else idx.entries
        val recentPos = HashMap<String, Int>()
        when (val s = shelf) {
            Shelf.All -> {}
            Shelf.Recent -> {
                recents.forEachIndexed { i, k -> recentPos.putIfAbsent(k, i) }
                pool = pool.filter { it.key in recentPos }
            }
            is Shelf.Folder -> pool = pool.filter { e -> e.files.any { it.startsWith(s.name + "/") } }
            is Shelf.Group -> pool = pool.filter { s.name in it.groups }
        }
        val toks = tokens.toList()
        if (toks.isNotEmpty()) pool = pool.filter { e -> toks.all { it.matches(e) } }
        var res = search(pool, query, sort)
        if (shelf == Shelf.Recent && query.isBlank() && sort == SortOrder.Relevance) {
            res = res.sortedBy { recentPos[it.key] ?: 0 }        // most recent first
        }
        res
    }

    /** Drawer counts (counting only entries with a document while that filter is on). */
    val folders: List<NamedCount> get() = if (onlyWithPDF) folderCountsPDF else folderCounts
    val groups: List<NamedCount> get() = if (onlyWithPDF) groupCountsPDF else groupCounts
    val total: Int? get() = index?.let { if (onlyWithPDF) totalPDF else it.count }
    val topJournals: List<String> get() = journalCounts.take(40).map { it.name }

    fun entry(key: String?): BibEntry? = key?.let { byKey[it] }

    fun showOnlyWithPDF(on: Boolean) {
        onlyWithPDF = on
        prefs.edit { putBoolean("onlyWithPDF", on) }
    }

    fun addToken(t: FilterToken) {
        if (t !in tokens) tokens.add(t)
    }

    /** A suggestion was chosen: it replaces the word being typed. */
    fun applySuggestion(t: FilterToken) {
        addToken(t)
        query = query.substringBeforeLast(' ', "").let { if (it.isEmpty()) "" else "$it " }
    }

    /** Add a text filter such as `y:2024-` to the search. */
    fun addFilter(f: String) {
        val q = query.trim()
        query = if (q.isEmpty()) "$f " else "$q $f "
    }

    fun addRecentYearsFilter() {
        addFilter("y:${Calendar.getInstance().get(Calendar.YEAR) - 1}-")
    }

    /** Papers by this author: an author chip, in the whole library. */
    fun showAuthor(name: String) {
        tokens.clear()
        tokens.add(FilterToken.author(name))
        query = ""
        shelf = Shelf.All
        scope = SearchScope.Papers
        selection = null
    }

    /** Search suggestions for the word being typed: authors (most papers first), then journals. */
    fun suggestions(text: String): List<FilterToken> {
        if (text.endsWith(" ")) return emptyList()
        val last = text.split(' ').lastOrNull { it.isNotEmpty() } ?: return emptyList()
        val word = normalize(last)
        if (word.length < 2 || ':' in word) return emptyList()
        val out = authorCounts.asSequence().filter { it.first.startsWith(word) }.take(5)
            .map { FilterToken(FilterToken.Kind.Author, it.second) }.toMutableList()
        out += journalCounts.asSequence().filter { normalize(it.name).contains(word) }.take(3)
            .map { FilterToken(FilterToken.Kind.Journal, it.name) }
        return out.filter { it !in tokens }
    }

    private fun rebuildDerived(idx: LibraryIndex) {
        val bk = HashMap<String, BibEntry>()
        val byFile = HashMap<String, MutableList<BibEntry>>()
        val f = HashMap<String, Int>()
        val fp = HashMap<String, Int>()
        val g = HashMap<String, Int>()
        val gp = HashMap<String, Int>()
        val a = HashMap<String, Pair<String, Int>>()
        for (e in idx.entries) {
            bk.putIfAbsent(e.key, e)
            for (rel in e.files) byFile.getOrPut(rel) { mutableListOf() }.add(e)
            for (top in e.files.filter { '/' in it }.map { it.substringBefore('/') }.toSet()) {
                f.merge(top, 1, Int::plus)
                if (e.hasFile) fp.merge(top, 1, Int::plus)
            }
            for (grp in e.groups) {
                g.merge(grp, 1, Int::plus)
                if (e.hasFile) gp.merge(grp, 1, Int::plus)
            }
            for (name in e.people) {
                val last = lastName(name)
                val tok = authorToken(last)
                val old = a[tok]
                a[tok] = (old?.first ?: last) to ((old?.second ?: 0) + 1)
            }
        }
        val byCount = compareByDescending<NamedCount> { it.count }.thenBy { it.name }
        byKey = bk
        entriesByFile = byFile
        // only real folders of the library (not "http:" from web links, or broken paths)
        folderCounts = f.filter { ':' !in it.key && folderExists(it.key) }
            .map { NamedCount(it.key, it.value) }.sortedWith(byCount)
        folderCountsPDF = folderCounts.map { NamedCount(it.name, fp[it.name] ?: 0) }
        groupCounts = g.map { NamedCount(it.key, it.value) }.sortedWith(compareBy(String.CASE_INSENSITIVE_ORDER) { it.name })
        groupCountsPDF = groupCounts.map { NamedCount(it.name, gp[it.name] ?: 0) }
        totalPDF = idx.entries.count { it.hasFile }
        journalCounts = idx.journals.map { NamedCount(it.key, it.value) }.sortedWith(byCount)
        authorCounts = a.map { Triple(it.key, it.value.first, it.value.second) }
            .sortedWith(compareByDescending<Triple<String, String, Int>> { it.third }.thenBy { it.second })
    }

    // MARK: full text

    /** Open `.bibrb/fulltext.sqlite` (written by /export) when it is new or changed. */
    private fun loadTextIndex() {
        val file = file(TEXT_INDEX_PATH) ?: return
        val date = file.lastModified().takeIf { file.isFile }
        if (date != null && date == textIndexDate && textIndex != null) return
        viewModelScope.launch {
            val opened = withContext(textThread) {
                textIndex?.close()
                if (date == null) null else FullTextIndex.open(file)
            }
            textIndex = opened
            textIndexDate = if (opened != null) date else null
            textQuery = ""
            textHitsAll = emptyList()
            snippets.clear()
            snippetsTried.clear()
            searchText()
        }
    }

    /** Search the full text for the current query (after a short pause in typing). */
    fun searchText() {
        val q = query.trim()
        if (q == textQuery && textIndex != null) return
        textJob?.cancel()
        if (q.isEmpty() || textIndex == null) {
            textQuery = q
            textHitsAll = emptyList()
            textSearching = false
            return
        }
        textJob = viewModelScope.launch {
            delay(250)
            textSearching = true
            val hits = withContext(textThread) { textIndex?.search(q) ?: emptyList() }
            textQuery = q
            textHitsAll = hits
            textSearching = false
        }
    }

    /** Full-text hits limited by the drawer (folder, group, recent) and the chips. */
    val textResults: List<TextHit> by derivedStateOf {
        val toks = tokens.toList()
        val s = shelf
        textHitsAll.filter { hit ->
            val es = entriesByFile[hit.rel] ?: emptyList()
            val inShelf = when (s) {
                Shelf.All -> true
                Shelf.Recent -> es.any { it.key in recents }
                is Shelf.Folder -> hit.rel.startsWith(s.name + "/")
                is Shelf.Group -> es.any { s.name in it.groups }
            }
            inShelf && (toks.isEmpty() || es.any { e -> toks.all { it.matches(e) } })
        }
    }

    fun entry(hit: TextHit): BibEntry? = entriesByFile[hit.rel]?.firstOrNull()

    /** Open a document at the first page of a hit (or at `page`), with the words highlighted. */
    fun open(hit: TextHit, page: Int? = null) {
        val f = file(hit.rel)?.takeIf { it.isFile } ?: return toast("${hit.rel} is not on this phone")
        val e = entry(hit)
        e?.let { noteRecent(it.key) }
        pageView = PageView(
            path = f.path,
            title = e?.displayTitle ?: f.name,
            pages = hit.pages,
            start = page ?: hit.pages.firstOrNull() ?: 1,
            words = FullTextIndex.words(textQuery),
        )
    }

    fun snippet(hit: TextHit): Snippet? = snippets[hit.rel + "|" + textQuery]

    /** The passage on the first matching page (Android 15+, off the main thread). */
    fun loadSnippet(hit: TextHit) {
        if (!pdfTextSupported) return
        val key = hit.rel + "|" + textQuery
        if (!snippetsTried.add(key)) return
        val f = file(hit.rel) ?: return
        val page = hit.pages.firstOrNull() ?: return
        val words = FullTextIndex.words(textQuery)
        viewModelScope.launch {
            val found = snippetPermits.withPermit {
                withContext(Dispatchers.IO) {
                    PdfDoc.pageText(f, page)?.let { Snippet.find(it, words, page) }
                }
            }
            if (found != null) snippets[key] = found
        }
    }

    // MARK: documents

    /** The first document of the entry that is on this phone. */
    fun firstFile(e: BibEntry): File? = e.files.firstOrNull { fileExists(it) }?.let { file(it) }

    fun canOpen(e: BibEntry) = firstFile(e) != null

    /** Open a document in the phone's viewer for its type (a PDF app, a DjVu reader, …). */
    fun open(e: BibEntry, rel: String? = null) {
        val f = if (rel != null) file(rel)?.takeIf { it.isFile } else firstFile(e)
        if (f == null) return toast("The document is not on this phone (yet)")
        noteRecent(e.key)
        openFile(f)
    }

    /** Hand a document to the phone's viewer for its type. */
    fun openFile(f: File) {
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri(f), mimeType(f))
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        try {
            getApplication<Application>().startActivity(intent)
        } catch (ex: ActivityNotFoundException) {
            toast("No app on this phone opens ${f.extension.uppercase()} files")
        }
    }

    /** The share sheet for a document (send it, or open it in another app). */
    fun share(f: File, title: String? = null) {
        val send = Intent(Intent.ACTION_SEND).apply {
            type = mimeType(f)
            putExtra(Intent.EXTRA_STREAM, uri(f))
            title?.let { putExtra(Intent.EXTRA_SUBJECT, it) }
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        val chooser = Intent.createChooser(send, title ?: f.name).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        getApplication<Application>().startActivity(chooser)
    }

    fun openWeb(url: String) {
        try {
            getApplication<Application>().startActivity(
                Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            )
        } catch (ex: ActivityNotFoundException) {
            toast("No browser")
        }
    }

    fun copy(text: String, what: String) {
        val cm = getApplication<Application>().getSystemService(ClipboardManager::class.java)
        cm.setPrimaryClip(ClipData.newPlainText(what, text))
        // Android 13+ confirms copying itself
        if (Build.VERSION.SDK_INT < 33) toast("Copied $what")
    }

    fun toast(msg: String) {
        Toast.makeText(getApplication(), msg, Toast.LENGTH_SHORT).show()
    }

    private fun uri(f: File): Uri =
        FileProvider.getUriForFile(getApplication(), getApplication<Application>().packageName + ".files", f)

    private fun mimeType(f: File): String = when (f.extension.lowercase()) {
        "pdf" -> "application/pdf"
        "djvu", "djv" -> "image/vnd.djvu"
        else -> MimeTypeMap.getSingleton().getMimeTypeFromExtension(f.extension.lowercase()) ?: "*/*"
    }

    private fun noteRecent(key: String) {
        recents.remove(key)
        recents.add(0, key)
        while (recents.size > 50) recents.removeAt(recents.size - 1)
        prefs.edit { putString("recentKeys", recents.joinToString("\n")) }
    }

    // MARK: folder

    /** "All files access" (Settings): needed to read the Syncthing folder. Checked again on resume. */
    var hasStorageAccess by mutableStateOf(Environment.isExternalStorageManager())
        private set

    /** The app came to the foreground: access may have been granted, a new index may have come. */
    fun resumed() {
        val had = hasStorageAccess
        hasStorageAccess = Environment.isExternalStorageManager()
        reload(force = !had && hasStorageAccess || index == null)
    }

    fun useFolder(dir: File) {
        prefs.edit { putString("folder", dir.path) }
        folder = dir
        shelf = Shelf.All
        reload(force = true)
    }

    fun file(rel: String): File? = folder?.let { File(it, rel) }
    fun folderExists(rel: String) = file(rel)?.isDirectory == true
    fun fileExists(rel: String) = file(rel)?.exists() == true

    // MARK: index

    /** Reload the index if it changed on disk (Syncthing brings a new one after /export). */
    fun reload(force: Boolean = false) {
        val f = file(INDEX_PATH) ?: return
        if (!hasStorageAccess) {
            problem = "Bibrb needs access to all files to read the library folder."
            return
        }
        val date = f.lastModified().takeIf { f.isFile }
        loadTextIndex()                     // the full-text index may have changed on its own
        if (!force && date != null && date == indexDate) return
        loading = true
        viewModelScope.launch {
            val result = withContext(Dispatchers.IO) { runCatching { LibraryIndex.parse(f.readText()) } }
            result.onSuccess { idx ->
                withContext(Dispatchers.Default) { rebuildDerived(idx) }
                index = idx
                indexDate = date
                problem = null
            }.onFailure { ex ->
                problem = if (f.isFile) "Could not read $INDEX_PATH: ${ex.message}"
                else "No $INDEX_PATH in ${folder?.path} yet. Run /export in bibrb on the computer " +
                    "and let Syncthing bring it over."
            }
            loading = false
        }
    }

    override fun onCleared() {
        // viewModelScope is cancelled by now; close on the index's own thread
        textIndex?.let { idx -> CoroutineScope(textThread).launch { idx.close() } }
    }

    companion object {
        const val INDEX_PATH = ".bibrb/index.json"
        const val TEXT_INDEX_PATH = ".bibrb/fulltext.sqlite"
    }
}
