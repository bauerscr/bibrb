package org.bibrb.reader.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.CloudOff
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.Description
import androidx.compose.material.icons.filled.ExpandLess
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Public
import androidx.compose.material.icons.filled.Sell
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withLink
import androidx.compose.ui.unit.dp
import org.bibrb.reader.BibEntry
import org.bibrb.reader.LibraryStore

/** Information about a paper, in a bottom sheet: half height at first, drag up for all of it. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun EntrySheet(store: LibraryStore, e: BibEntry, close: () -> Unit) {
    val state = rememberModalBottomSheetState(skipPartiallyExpanded = false)
    ModalBottomSheet(onDismissRequest = close, sheetState = state) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp)
                .padding(bottom = 32.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Row(verticalAlignment = Alignment.Top) {
                SelectionContainer(Modifier.weight(1f)) {
                    Text(e.displayTitle, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.SemiBold)
                }
                var more by remember { mutableStateOf(false) }
                Box {
                    IconButton(onClick = { more = true }) { Icon(Icons.Default.MoreVert, "More") }
                    DropdownMenu(expanded = more, onDismissRequest = { more = false }) {
                        EntryMenuItems(store, e, done = { more = false })
                    }
                }
            }

            if (e.people.isNotEmpty()) Authors(e, store::showAuthor)
            val venue = listOf(e.venue, e.year).filter { it.isNotEmpty() }.joinToString(" · ")
            if (venue.isNotEmpty()) {
                Text(venue, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }

            Actions(store, e)
            Documents(store, e)
            Links(store, e)

            if (e.groups.isNotEmpty()) {
                @OptIn(ExperimentalLayoutApi::class)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (g in e.groups) {
                        AssistChip(
                            onClick = {
                                store.shelf = org.bibrb.reader.Shelf.Group(g)
                                close()
                            },
                            label = { Text(g) },
                            leadingIcon = { Icon(Icons.Default.Sell, null, Modifier.size(18.dp)) },
                        )
                    }
                }
            }

            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Key  ", color = MaterialTheme.colorScheme.onSurfaceVariant)
                SelectionContainer { Text(e.key, fontFamily = FontFamily.Monospace) }
            }

            var showBib by remember { mutableStateOf(false) }
            TextButton(onClick = { showBib = !showBib }) {
                Text("BibTeX")
                Icon(if (showBib) Icons.Default.ExpandLess else Icons.Default.ExpandMore, null)
            }
            if (showBib) {
                SelectionContainer {
                    Text(
                        e.bibtex,
                        style = MaterialTheme.typography.bodySmall,
                        fontFamily = FontFamily.Monospace,
                        modifier = Modifier.fillMaxWidth()
                            .background(MaterialTheme.colorScheme.surfaceVariant, RoundedCornerShape(8.dp))
                            .padding(10.dp),
                    )
                }
            }
        }
    }
}

/** Each name is a link: tap → that author's papers. */
@Composable
private fun Authors(e: BibEntry, searchAuthor: (String) -> Unit) {
    val linkStyle = TextLinkStyles(SpanStyle(color = MaterialTheme.colorScheme.primary))
    val text = buildAnnotatedString {
        e.people.forEachIndexed { i, name ->
            if (i > 0) append("; ")
            withLink(LinkAnnotation.Clickable("author:$name", linkStyle) { searchAuthor(name) }) {
                append(name)
            }
        }
    }
    Text(text, style = MaterialTheme.typography.bodyLarge)
}

/** Open · Share · Copy */
@Composable
private fun Actions(store: LibraryStore, e: BibEntry) {
    val file = store.firstFile(e)
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        if (file != null) {
            Button(onClick = { store.open(e) }) {
                Icon(Icons.AutoMirrored.Filled.OpenInNew, null, Modifier.size(18.dp))
                Text("  Open")
            }
            OutlinedButton(onClick = { store.share(file, e.displayTitle) }) {
                Icon(Icons.Default.Share, null, Modifier.size(18.dp))
                Text("  Share")
            }
        }
        var copyMenu by remember { mutableStateOf(false) }
        Box {
            OutlinedButton(onClick = { copyMenu = true }) {
                Icon(Icons.Default.ContentCopy, null, Modifier.size(18.dp))
                Text("  Copy")
            }
            DropdownMenu(expanded = copyMenu, onDismissRequest = { copyMenu = false }) {
                DropdownMenuItem(text = { Text("Key") }, onClick = { copyMenu = false; store.copy(e.key, "key") })
                DropdownMenuItem(
                    text = { Text("\\cite{${e.key}}") },
                    onClick = { copyMenu = false; store.copy("\\cite{${e.key}}", "\\cite") },
                )
                DropdownMenuItem(text = { Text("BibTeX") }, onClick = { copyMenu = false; store.copy(e.bibtex, "BibTeX") })
            }
        }
    }
}

/** Only shown when there is something to say: no document, several, or one not on this phone. */
@Composable
private fun Documents(store: LibraryStore, e: BibEntry) {
    when {
        e.files.isEmpty() -> Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Default.Description, null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
            Text("  No document", color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        e.files.size > 1 || !store.canOpen(e) -> Column {
            for (rel in e.files) {
                val name = rel.substringAfterLast('/')
                if (store.fileExists(rel)) {
                    TextButton(onClick = { store.open(e, rel) }) {
                        Icon(Icons.Default.Description, null, Modifier.size(18.dp))
                        Text("  $name", maxLines = 1, overflow = TextOverflow.MiddleEllipsis)
                    }
                } else {
                    Row(Modifier.padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Default.CloudOff, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                        Text(
                            "  $name: not on this phone (yet)",
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            style = MaterialTheme.typography.bodyMedium,
                            maxLines = 1, overflow = TextOverflow.MiddleEllipsis,
                        )
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Links(store: LibraryStore, e: BibEntry) {
    val links = buildList {
        if (e.arxiv.isNotEmpty()) add("arXiv:${e.arxiv}" to "https://arxiv.org/abs/${e.arxiv}")
        if (e.doi.isNotEmpty()) add("DOI" to "https://doi.org/${e.doi}")
        if (e.mr.isNotEmpty()) add("MR${e.mr}" to "https://mathscinet.ams.org/mathscinet/article?mr=${e.mr}")
        if (e.arxiv.isEmpty() && e.doi.isEmpty() && (e.url.startsWith("http://") || e.url.startsWith("https://"))) {
            add((android.net.Uri.parse(e.url).host ?: "Web page") to e.url)
        }
    }
    if (links.isEmpty()) return
    FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        for ((label, url) in links) {
            TextButton(onClick = { store.openWeb(url) }) {
                Icon(Icons.Default.Public, null, Modifier.size(18.dp))
                Text("  $label")
            }
        }
    }
}
