package org.bibrb.reader.ui

import androidx.compose.animation.core.Animatable
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.DataObject
import androidx.compose.material.icons.filled.Description
import androidx.compose.material.icons.filled.FormatQuote
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.Key
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.filled.Share
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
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
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import org.bibrb.reader.BibEntry
import org.bibrb.reader.LibraryStore
import org.bibrb.reader.SearchScope
import org.bibrb.reader.TextHit
import org.bibrb.reader.lastName
import kotlin.math.abs
import kotlin.math.roundToInt

fun Modifier.clickableRow(onClick: () -> Unit): Modifier = this.clickable(onClick = onClick)

/**
 * A row that can be swiped: right past the threshold runs `onRight`, left runs `onLeft`; the row
 * springs back either way (like the iPad's swipe actions).
 */
@Composable
fun SwipeRow(
    right: Pair<ImageVector, String>?,
    onRight: () -> Unit,
    left: Pair<ImageVector, String>?,
    onLeft: () -> Unit,
    content: @Composable () -> Unit,
) {
    val offset = remember { Animatable(0f) }
    val scope = rememberCoroutineScope()
    val haptic = LocalHapticFeedback.current
    val threshold = with(LocalDensity.current) { 96.dp.toPx() }
    var armed by remember { mutableStateOf(false) }
    Box(
        Modifier.pointerInput(right != null, left != null) {
            detectHorizontalDragGestures(
                onDragEnd = {
                    val v = offset.value
                    if (v > threshold && right != null) onRight()
                    if (v < -threshold && left != null) onLeft()
                    armed = false
                    scope.launch { offset.animateTo(0f) }
                },
                onDragCancel = { armed = false; scope.launch { offset.animateTo(0f) } },
            ) { change, dx ->
                val next = offset.value + dx
                if ((next > 0 && right == null) || (next < 0 && left == null)) return@detectHorizontalDragGestures
                change.consume()
                val nowArmed = abs(next) > threshold
                if (nowArmed && !armed) haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                armed = nowArmed
                scope.launch { offset.snapTo(next) }
            }
        }
    ) {
        val v = offset.value
        if (v != 0f) {
            val action = if (v > 0) right else left
            val bg = when {
                v > 0 -> if (armed) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.primaryContainer
                else -> if (armed) MaterialTheme.colorScheme.secondary else MaterialTheme.colorScheme.surfaceVariant
            }
            val fg = when {
                v > 0 -> if (armed) MaterialTheme.colorScheme.onPrimary else MaterialTheme.colorScheme.onPrimaryContainer
                else -> if (armed) MaterialTheme.colorScheme.onSecondary else MaterialTheme.colorScheme.onSurfaceVariant
            }
            Row(
                Modifier.matchParentSize().background(bg).padding(horizontal = 24.dp),
                horizontalArrangement = if (v > 0) Arrangement.Start else Arrangement.End,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                if (action != null) {
                    Icon(action.first, null, tint = fg)
                    Text("  " + action.second, color = fg, style = MaterialTheme.typography.labelLarge)
                }
            }
        }
        Box(Modifier.offset { IntOffset(offset.value.roundToInt(), 0) }.background(MaterialTheme.colorScheme.surface)) {
            content()
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun EntryRow(store: LibraryStore, e: BibEntry) {
    var menu by remember { mutableStateOf(false) }
    val haptic = LocalHapticFeedback.current
    val canOpen = e.hasFile
    SwipeRow(
        right = if (canOpen) Icons.AutoMirrored.Filled.OpenInNew to "Open" else null,
        onRight = { store.open(e) },
        left = Icons.Default.ContentCopy to "Copy key",
        onLeft = { store.copy(e.key, "key") },
    ) {
        Box {
            Row(
                Modifier.fillMaxWidth()
                    .combinedClickable(
                        onClick = { store.selection = e.key },
                        onLongClick = { haptic.performHapticFeedback(HapticFeedbackType.LongPress); menu = true },
                    )
                    .padding(horizontal = 16.dp, vertical = 10.dp),
                verticalAlignment = Alignment.Top,
            ) {
                Icon(
                    if (e.hasFile) Icons.Filled.Description else Icons.Outlined.Description,
                    if (e.hasFile) "Has document" else "No document",
                    tint = if (e.hasFile) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant,
                    modifier = Modifier.padding(top = 2.dp).size(18.dp),
                )
                Spacer(Modifier.width(14.dp))
                Column(Modifier.weight(1f)) {
                    Text(
                        e.displayTitle,
                        style = MaterialTheme.typography.bodyLarge,
                        fontWeight = FontWeight.Medium,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        listOf(e.shortAuthors, e.year, e.journal).filter { it.isNotEmpty() }.joinToString("  ·  "),
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                EntryMenuItems(store, e, done = { menu = false })
            }
        }
    }
}

/** Long-press menu of an entry (also the ⋮ menu of its sheet). */
@Composable
fun EntryMenuItems(store: LibraryStore, e: BibEntry, done: () -> Unit) {
    val file = store.firstFile(e)
    DropdownMenuItem(
        text = { Text("Open") }, enabled = file != null,
        leadingIcon = { Icon(Icons.AutoMirrored.Filled.OpenInNew, null) },
        onClick = { done(); store.open(e) },
    )
    if (file != null) {
        DropdownMenuItem(
            text = { Text("Share…") },
            leadingIcon = { Icon(Icons.Default.Share, null) },
            onClick = { done(); store.share(file, e.displayTitle) },
        )
    }
    HorizontalDivider()
    DropdownMenuItem(
        text = { Text("Copy key") }, leadingIcon = { Icon(Icons.Default.Key, null) },
        onClick = { done(); store.copy(e.key, "key") },
    )
    DropdownMenuItem(
        text = { Text("Copy \\cite{${e.key}}", maxLines = 1, overflow = TextOverflow.Ellipsis) },
        leadingIcon = { Icon(Icons.Default.FormatQuote, null) },
        onClick = { done(); store.copy("\\cite{${e.key}}", "\\cite") },
    )
    DropdownMenuItem(
        text = { Text("Copy BibTeX") }, leadingIcon = { Icon(Icons.Default.DataObject, null) },
        onClick = { done(); store.copy(e.bibtex, "BibTeX") },
    )
    if (e.people.isNotEmpty()) {
        HorizontalDivider()
        for (name in e.people.take(4)) {
            DropdownMenuItem(
                text = { Text("Papers by ${lastName(name)}") },
                leadingIcon = { Icon(Icons.Default.Person, null) },
                onClick = { done(); store.showAuthor(name) },
            )
        }
    }
}

/** A full-text hit: the paper (or file), its matching pages and a passage. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun TextHitRow(store: LibraryStore, hit: TextHit) {
    var menu by remember { mutableStateOf(false) }
    val haptic = LocalHapticFeedback.current
    val e = store.entry(hit)
    val snippet = store.snippet(hit)
    LaunchedEffect(hit.rel, store.textHitsAll) { store.loadSnippet(hit) }
    Box {
        Column(
            Modifier.fillMaxWidth()
                .combinedClickable(
                    onClick = { store.open(hit) },
                    onLongClick = { haptic.performHapticFeedback(HapticFeedbackType.LongPress); menu = true },
                )
                .padding(horizontal = 16.dp, vertical = 10.dp),
        ) {
            Row(verticalAlignment = Alignment.Top) {
                Text(
                    e?.displayTitle ?: hit.rel.substringAfterLast('/'),
                    style = MaterialTheme.typography.bodyLarge,
                    fontWeight = FontWeight.Medium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    pagesText(hit),
                    style = MaterialTheme.typography.labelMedium,
                    color = if (hit.together) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (e != null) {
                Text(
                    listOf(e.shortAuthors, e.year).filter { it.isNotEmpty() }.joinToString(" · "),
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
            if (snippet != null) {
                Text(
                    snippet.text,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 2, overflow = TextOverflow.Ellipsis,
                )
            }
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            for (p in hit.pages.take(12)) {
                DropdownMenuItem(text = { Text("Open at page $p") }, onClick = { menu = false; store.open(hit, p) })
            }
            HorizontalDivider()
            if (e != null) {
                DropdownMenuItem(
                    text = { Text("Show the entry") }, leadingIcon = { Icon(Icons.Default.Info, null) },
                    onClick = { menu = false; store.scope = SearchScope.Papers; store.selection = e.key },
                )
                DropdownMenuItem(
                    text = { Text("Copy key") }, leadingIcon = { Icon(Icons.Default.Key, null) },
                    onClick = { menu = false; store.copy(e.key, "key") },
                )
            }
            store.file(hit.rel)?.takeIf { it.isFile }?.let { f ->
                DropdownMenuItem(
                    text = { Text("Share…") }, leadingIcon = { Icon(Icons.Default.Share, null) },
                    onClick = { menu = false; store.share(f, e?.displayTitle) },
                )
            }
        }
    }
}

private fun pagesText(hit: TextHit): String {
    val shown = hit.pages.take(4).joinToString(", ")
    return (if (hit.pages.size == 1) "p. " else "pp. ") + shown + (if (hit.pages.size > 4) " +${hit.pages.size - 4}" else "")
}
