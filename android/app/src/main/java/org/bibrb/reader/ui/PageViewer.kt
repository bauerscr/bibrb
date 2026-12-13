package org.bibrb.reader.ui

import android.graphics.Bitmap
import android.graphics.RectF
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.BottomAppBar
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import org.bibrb.reader.LibraryStore
import org.bibrb.reader.PageView
import org.bibrb.reader.PdfDoc
import java.io.File
import kotlin.math.roundToInt

private const val MAX_RENDER_WIDTH = 2400        // pixels; beyond that a zoomed page is scaled up

/**
 * A PDF opened at a full-text hit: starts at the page, highlights the search words (Android 15+),
 * and steps through the matching pages with the arrows. Pinch to zoom; "Open in app" hands the
 * document to the phone's PDF viewer.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PageViewer(store: LibraryStore, item: PageView, close: () -> Unit) {
    BackHandler(onBack = close)
    val doc = remember(item.path) { PdfDoc.open(File(item.path)) }
    DisposableEffect(doc) {
        onDispose { doc?.let { d -> CoroutineScope(Dispatchers.IO).launch { d.close() } } }
    }
    val pageCount = doc?.pageCount ?: 0
    val list = rememberLazyListState(initialFirstVisibleItemIndex = (item.start - 1).coerceIn(0, maxOf(0, pageCount - 1)))
    var match by remember { mutableIntStateOf(item.pages.indexOf(item.start).coerceAtLeast(0)) }
    var zoom by remember { mutableFloatStateOf(1f) }
    val hScroll = rememberScrollState()
    val scope = rememberCoroutineScope()
    val highlightPages = remember(item) { item.pages.take(50).toSet() }   // searching whole books takes long

    // the page in the middle of the screen
    val current by remember {
        derivedStateOf {
            val info = list.layoutInfo
            val mid = (info.viewportStartOffset + info.viewportEndOffset) / 2
            (info.visibleItemsInfo.firstOrNull { it.offset <= mid && it.offset + it.size > mid }?.index
                ?: list.firstVisibleItemIndex) + 1
        }
    }

    fun goToMatch(i: Int) {
        match = i
        val p = item.pages.getOrNull(i) ?: return
        scope.launch { list.scrollToItem(p - 1) }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(item.title, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                navigationIcon = { IconButton(onClick = close) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") } },
                actions = {
                    val f = File(item.path)
                    IconButton(onClick = { store.share(f, item.title) }) { Icon(Icons.Default.Share, "Share") }
                    IconButton(onClick = { store.openFile(f) }) { Icon(Icons.AutoMirrored.Filled.OpenInNew, "Open in app") }
                },
            )
        },
        bottomBar = {
            BottomAppBar {
                Text(
                    "p. $current of $pageCount" + if (item.pages.size > 1) "  ·  match ${match + 1} of ${item.pages.size}" else "",
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.padding(start = 16.dp).weight(1f),
                )
                if (item.pages.size > 1) {
                    IconButton(onClick = { goToMatch(match - 1) }, enabled = match > 0) {
                        Icon(Icons.Default.KeyboardArrowUp, "Previous matching page")
                    }
                    IconButton(onClick = { goToMatch(match + 1) }, enabled = match < item.pages.size - 1) {
                        Icon(Icons.Default.KeyboardArrowDown, "Next matching page")
                    }
                }
            }
        },
    ) { padding ->
        if (doc == null) {
            Box(Modifier.fillMaxSize().padding(padding), contentAlignment = Alignment.Center) {
                Text("Could not open the PDF")
            }
            return@Scaffold
        }
        BoxWithConstraints(
            Modifier.fillMaxSize().padding(padding).background(MaterialTheme.colorScheme.surfaceContainerHighest)
                // pinch: two fingers zoom (taken before the list scrolls); one finger scrolls
                .pointerInput(Unit) {
                    awaitEachGesture {
                        awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
                        do {
                            val event = awaitPointerEvent(PointerEventPass.Initial)
                            if (event.changes.count { it.pressed } >= 2) {
                                val factor = event.calculateZoom()
                                if (factor != 1f) {
                                    val old = zoom
                                    zoom = (zoom * factor).coerceIn(1f, 5f)
                                    val k = zoom / old
                                    val cx = event.calculateCentroid().x
                                    scope.launch {
                                        hScroll.scrollTo(((hScroll.value + cx) * k - cx).roundToInt())
                                        list.scrollToItem(list.firstVisibleItemIndex,
                                            (list.firstVisibleItemScrollOffset * k).roundToInt())
                                    }
                                }
                                event.changes.forEach { it.consume() }
                            }
                        } while (event.changes.any { it.pressed })
                    }
                },
        ) {
            val density = LocalDensity.current
            val pageWidth = maxWidth * zoom
            val renderWidth = with(density) { (maxWidth.toPx() * zoom).roundToInt() }.coerceAtMost(MAX_RENDER_WIDTH)
            Box(Modifier.fillMaxSize().horizontalScroll(hScroll, enabled = zoom > 1f)) {
                LazyColumn(
                    Modifier.width(pageWidth).fillMaxHeight(),
                    state = list,
                    contentPadding = PaddingValues(vertical = 8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    items(pageCount) { i ->
                        PdfPage(doc, i, renderWidth, if (i + 1 in highlightPages) item.words else emptyList())
                    }
                }
            }
        }
    }
}

@Composable
private fun PdfPage(doc: PdfDoc, index: Int, renderWidth: Int, words: List<String>) {
    // a new rendering when zooming changes the size; the old one is shown meanwhile
    val page by produceState<Pair<Bitmap, RectF>?>(null, index, renderWidth) { value = doc.render(index, renderWidth) }
    val marks by produceState(emptyList<RectF>(), index, words) { value = doc.find(index, words) }
    val p = page
    val aspect = p?.let { it.second.width() / it.second.height() } ?: doc.firstAspect
    Box(Modifier.fillMaxWidth().aspectRatio(aspect).background(Color.White)) {
        if (p != null) {
            Image(p.first.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.FillBounds)
            if (marks.isNotEmpty()) {
                Canvas(Modifier.fillMaxSize()) {
                    val k = size.width / p.second.width()
                    for (r in marks) {
                        drawRect(
                            Color(0x66FFD600),
                            topLeft = Offset(r.left * k, r.top * k),
                            size = Size(r.width() * k, r.height() * k),
                        )
                    }
                }
            }
        }
    }
}
