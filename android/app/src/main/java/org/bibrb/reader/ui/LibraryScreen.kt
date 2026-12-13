package org.bibrb.reader.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.LibraryBooks
import androidx.compose.material.icons.filled.CalendarMonth
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Clear
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Description
import androidx.compose.material.icons.filled.FilterList
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.History
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Sell
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.InputChipDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.NavigationDrawerItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.SuggestionChip
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.rememberDrawerState
import androidx.compose.material3.DrawerValue
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import org.bibrb.reader.FilterToken
import org.bibrb.reader.LibraryStore
import org.bibrb.reader.SearchScope
import org.bibrb.reader.Shelf
import org.bibrb.reader.SortOrder
import org.bibrb.reader.pdfTextSupported

/**
 * The phone layout of the iPad app: shelves (folders, groups) in a drawer, the search field with
 * filter chips and the Papers / Full text switch above one list; a paper's information opens in a
 * bottom sheet.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LibraryScreen(store: LibraryStore, chooseFolder: () -> Unit) {
    val drawer = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    var journalPicker by remember { mutableStateOf(false) }

    BackHandler(drawer.isOpen) { scope.launch { drawer.close() } }
    // back steps out of what narrows the list before leaving the app
    BackHandler(!drawer.isOpen && (store.query.isNotEmpty() || store.tokens.isNotEmpty() || store.shelf != Shelf.All)) {
        when {
            store.query.isNotEmpty() || store.tokens.isNotEmpty() -> { store.query = ""; store.tokens.clear() }
            else -> store.shelf = Shelf.All
        }
    }

    ModalNavigationDrawer(
        drawerState = drawer,
        gesturesEnabled = drawer.isOpen,       // rows swipe sideways; the ☰ button opens it
        drawerContent = {
            ModalDrawerSheet {
                Drawer(store, close = { scope.launch { drawer.close() } })
            }
        },
    ) {
        Scaffold(
            topBar = {
                TopAppBar(
                    title = {
                        val count = if (store.scope == SearchScope.FullText) store.textResults.size else store.results.size
                        Column {
                            Text(store.shelf.title, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(
                                "$count" + (if (store.scope == SearchScope.FullText) " documents" else
                                    if (store.onlyWithPDF) " with PDF" else " papers"),
                                style = MaterialTheme.typography.labelMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    },
                    navigationIcon = {
                        IconButton(onClick = { scope.launch { drawer.open() } }) { Icon(Icons.Default.Menu, "Library") }
                    },
                    actions = {
                        SortFilterMenu(store, chooseFolder, pickJournal = { journalPicker = true })
                    },
                )
            },
        ) { padding ->
            Column(Modifier.padding(padding).fillMaxSize().imePadding()) {
                SearchArea(store)
                when (store.scope) {
                    SearchScope.Papers -> EntryList(store)
                    SearchScope.FullText -> TextHitList(store)
                }
            }
        }
    }

    store.entry(store.selection)?.takeIf { store.scope == SearchScope.Papers }?.let { e ->
        EntrySheet(store, e, close = { store.selection = null })
    }

    if (journalPicker) {
        AlertDialog(
            onDismissRequest = { journalPicker = false },
            title = { Text("Journal") },
            text = {
                LazyColumn(Modifier.heightIn(max = 480.dp)) {
                    items(store.topJournals) { j ->
                        Text(
                            j,
                            Modifier.fillMaxWidth()
                                .clickableRow { store.addToken(FilterToken(FilterToken.Kind.Journal, j)); journalPicker = false }
                                .padding(vertical = 12.dp),
                        )
                    }
                }
            },
            confirmButton = { TextButton(onClick = { journalPicker = false }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun SearchArea(store: LibraryStore) {
    val focus = LocalFocusManager.current
    val fullText = store.scope == SearchScope.FullText
    LaunchedEffect(store.query, store.scope, store.textIndex) {
        if (store.scope == SearchScope.FullText) store.searchText()
    }
    Column(Modifier.padding(horizontal = 12.dp)) {
        OutlinedTextField(
            value = store.query,
            onValueChange = { store.query = it },
            placeholder = {
                Text(
                    if (fullText) "Words in the PDFs · \"a phrase\"" else "Title, author, key · y:2020- · j:journal",
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            },
            leadingIcon = { Icon(Icons.Default.Search, null) },
            trailingIcon = {
                if (store.query.isNotEmpty()) {
                    IconButton(onClick = { store.query = "" }) { Icon(Icons.Default.Clear, "Clear") }
                }
            },
            singleLine = true,
            keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { focus.clearFocus() }),
            modifier = Modifier.fillMaxWidth(),
        )

        // the chips in use, then suggestions for the word being typed
        val suggestions = store.suggestions(store.query)
        if (store.tokens.isNotEmpty() || suggestions.isNotEmpty()) {
            Row(
                Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(top = 4.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                for (t in store.tokens.toList()) {
                    InputChip(
                        selected = true,
                        onClick = { store.tokens.remove(t) },
                        label = { Text(t.value, maxLines = 1) },
                        leadingIcon = { Icon(t.icon, null, Modifier.height(InputChipDefaults.IconSize)) },
                        trailingIcon = { Icon(Icons.Default.Close, "Remove", Modifier.height(InputChipDefaults.IconSize)) },
                    )
                }
                for (t in suggestions) {
                    SuggestionChip(
                        onClick = { store.applySuggestion(t) },
                        label = { Text(t.value, maxLines = 1) },
                        icon = { Icon(t.icon, null) },
                    )
                }
            }
        }

        SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
            val options = listOf(SearchScope.Papers to "Papers", SearchScope.FullText to "Full text")
            options.forEachIndexed { i, (s, label) ->
                SegmentedButton(
                    selected = store.scope == s,
                    onClick = { store.scope = s },
                    shape = SegmentedButtonDefaults.itemShape(i, options.size),
                ) { Text(label) }
            }
        }
    }
}

val FilterToken.icon: ImageVector
    get() = when (kind) {
        FilterToken.Kind.Author -> Icons.Default.Person
        FilterToken.Kind.Journal -> Icons.AutoMirrored.Filled.LibraryBooks
    }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun EntryList(store: LibraryStore) {
    val results = store.results
    val list = rememberLazyListState()
    // a new search starts at the top
    LaunchedEffect(store.query, store.tokens.toList(), store.shelf, store.sort, store.onlyWithPDF) {
        list.scrollToItem(0)
    }
    // "Show the entry" from the full text: bring it into view
    LaunchedEffect(store.selection) {
        val i = results.indexOfFirst { it.key == store.selection }
        if (i >= 0 && list.layoutInfo.visibleItemsInfo.none { it.index == i }) list.animateScrollToItem(i)
    }
    PullToRefreshBox(
        isRefreshing = store.loading && store.index != null,
        onRefresh = { store.reload(force = true) },
        modifier = Modifier.fillMaxSize(),
    ) {
        LazyColumn(Modifier.fillMaxSize(), state = list) {
            itemsIndexed(results, key = { i, e -> "$i/${e.key}" }) { _, e ->
                EntryRow(store, e)
                HorizontalDivider(Modifier.padding(start = 48.dp), thickness = 0.5.dp)
            }
        }
        val idx = store.index
        val problem = store.problem
        when {
            store.loading && idx == null -> Message("Reading the index…", progress = true)
            problem != null && idx == null -> Message("No library index\n\n$problem")
            idx != null && results.isEmpty() ->
                if (store.shelf == Shelf.Recent && store.query.isEmpty() && store.tokens.isEmpty())
                    Message("Nothing opened yet\n\nPapers you open appear here.")
                else Message("No results" + (if (store.query.isNotBlank()) " for “${store.query.trim()}”" else ""))
        }
    }
}

@Composable
private fun TextHitList(store: LibraryStore) {
    val hits = store.textResults
    val list = rememberLazyListState()
    LaunchedEffect(store.textHitsAll) { list.scrollToItem(0) }
    Box(Modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize(), state = list) {
            items(hits, key = { it.rel }) { hit ->
                TextHitRow(store, hit)
                HorizontalDivider(thickness = 0.5.dp)
            }
        }
        if (store.textSearching) LinearProgressIndicator(Modifier.fillMaxWidth())
        val ti = store.textIndex
        when {
            ti == null -> Message(
                "No full-text index\n\nRun /export in bibrb on the computer (with fulltext on) and let " +
                    "Syncthing bring .bibrb/fulltext.sqlite over."
            )
            store.query.isBlank() -> Message(
                "Search the text of all PDFs\n\nEvery word must occur; \"a phrase\" in quotes. " +
                    "${ti.count} documents indexed." +
                    (if (pdfTextSupported) "" else "\n\nPassages and highlighted words need Android 15.")
            )
            hits.isEmpty() && !store.textSearching -> Message("No results for “${store.query.trim()}”")
        }
    }
}

@Composable
private fun Message(text: String, progress: Boolean = false) {
    Column(
        Modifier.fillMaxSize().padding(32.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        if (progress) {
            LinearProgressIndicator(Modifier.fillMaxWidth(0.5f))
            Spacer(Modifier.height(16.dp))
        }
        Text(
            text,
            textAlign = TextAlign.Center,
            style = MaterialTheme.typography.bodyLarge,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun SortFilterMenu(store: LibraryStore, chooseFolder: () -> Unit, pickJournal: () -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        IconButton(onClick = { open = true }) {
            Icon(Icons.Default.FilterList, "Sort and filter",
                tint = if (store.onlyWithPDF) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            MenuHeader("Sort")
            for (s in SortOrder.entries) {
                DropdownMenuItem(
                    text = { Text(s.label) },
                    leadingIcon = { if (store.sort == s) Icon(Icons.Default.Check, null) else Spacer(Modifier.height(24.dp)) },
                    onClick = { store.sort = s; open = false },
                )
            }
            HorizontalDivider()
            MenuHeader("Filter")
            DropdownMenuItem(
                text = { Text("Only with PDF") },
                leadingIcon = { Icon(Icons.Default.Description, null) },
                trailingIcon = { Switch(checked = store.onlyWithPDF, onCheckedChange = null) },
                onClick = { store.showOnlyWithPDF(!store.onlyWithPDF) },
            )
            DropdownMenuItem(
                text = { Text("This year and last") },
                leadingIcon = { Icon(Icons.Default.CalendarMonth, null) },
                onClick = { store.addRecentYearsFilter(); open = false },
            )
            DropdownMenuItem(
                text = { Text("Journal…") },
                leadingIcon = { Icon(Icons.AutoMirrored.Filled.LibraryBooks, null) },
                onClick = { open = false; pickJournal() },
            )
            HorizontalDivider()
            DropdownMenuItem(
                text = { Text("Reload index") },
                leadingIcon = { Icon(Icons.Default.Refresh, null) },
                onClick = { store.reload(force = true); open = false },
            )
            DropdownMenuItem(
                text = { Text("Choose library folder…") },
                leadingIcon = { Icon(Icons.Default.Folder, null) },
                onClick = { open = false; chooseFolder() },
            )
        }
    }
}

@Composable
private fun MenuHeader(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp),
    )
}

@Composable
private fun Drawer(store: LibraryStore, close: () -> Unit) {
    fun pick(s: Shelf) {
        store.shelf = s
        close()
    }
    LazyColumn(Modifier.padding(horizontal = 12.dp)) {
        item {
            Text("Library", style = MaterialTheme.typography.titleLarge, modifier = Modifier.padding(16.dp))
        }
        item { ShelfItem(store, Shelf.All, Icons.AutoMirrored.Filled.LibraryBooks, store.total) { pick(it) } }
        item { ShelfItem(store, Shelf.Recent, Icons.Default.History, null) { pick(it) } }
        item {
            Row(
                Modifier.fillMaxWidth().clickableRow { store.showOnlyWithPDF(!store.onlyWithPDF) }.padding(16.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Default.Description, null)
                Text("Only with PDF", Modifier.weight(1f).padding(start = 12.dp))
                Switch(checked = store.onlyWithPDF, onCheckedChange = { store.showOnlyWithPDF(it) })
            }
        }
        if (store.folders.isNotEmpty()) {
            item { DrawerHeader("Folders") }
            items(store.folders, key = { "f/" + it.name }) { f ->
                ShelfItem(store, Shelf.Folder(f.name), Icons.Default.Folder, f.count) { pick(it) }
            }
        }
        if (store.groups.isNotEmpty()) {
            item { DrawerHeader("Groups") }
            items(store.groups, key = { "g/" + it.name }) { g ->
                ShelfItem(store, Shelf.Group(g.name), Icons.Default.Sell, g.count) { pick(it) }
            }
        }
        item { Spacer(Modifier.height(24.dp)) }
    }
}

@Composable
private fun DrawerHeader(text: String) {
    Text(text, style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(start = 16.dp, top = 16.dp, bottom = 8.dp))
}

@Composable
private fun ShelfItem(store: LibraryStore, shelf: Shelf, icon: ImageVector, count: Int?, pick: (Shelf) -> Unit) {
    NavigationDrawerItem(
        label = { Text(shelf.title, maxLines = 1, overflow = TextOverflow.Ellipsis) },
        icon = { Icon(icon, null) },
        badge = { if (count != null) Text("$count") },
        selected = store.shelf == shelf,
        onClick = { pick(shelf) },
    )
}
