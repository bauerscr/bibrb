package org.bibrb.reader

import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.RectF
import android.graphics.pdf.PdfRenderer
import android.os.Build
import android.os.ParcelFileDescriptor
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.withContext
import java.io.File

/** Page text and search need Android 15 (PdfRenderer's text API); older phones show pages only. */
val pdfTextSupported: Boolean get() = Build.VERSION.SDK_INT >= 35

/**
 * A PDF open for viewing: renders pages and finds the search words on them. PdfRenderer allows one
 * page at a time, so everything runs on one thread of its own.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class PdfDoc private constructor(private val fd: ParcelFileDescriptor, private val renderer: PdfRenderer) {
    private val thread = Dispatchers.IO.limitedParallelism(1)
    val pageCount: Int = renderer.pageCount
    /** Width / height of the first page, for placeholders until a page is drawn. */
    val firstAspect: Float = renderer.openPage(0).use { it.width.toFloat() / it.height }
    private var closed = false

    /** Page `index` (0-based) drawn `width` pixels wide, with the size of the page in points. */
    suspend fun render(index: Int, width: Int): Pair<Bitmap, RectF>? = withContext(thread) {
        if (closed) return@withContext null
        renderer.openPage(index).use { page ->
            // at most MAX_PIXELS (a tall page is drawn narrower and scaled up; no out-of-memory)
            val ratio = page.height.toDouble() / page.width.coerceAtLeast(1)
            val w = minOf(width.toDouble(), Math.sqrt(MAX_PIXELS / ratio)).toInt().coerceAtLeast(1)
            val h = (w * ratio).toInt().coerceIn(1, MAX_PIXELS / w)
            val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
            bmp.eraseColor(Color.WHITE)
            page.render(bmp, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
            bmp to RectF(0f, 0f, page.width.toFloat(), page.height.toFloat())
        }
    }

    /** Where the words are on page `index`, in points (empty before Android 15). */
    suspend fun find(index: Int, words: List<String>): List<RectF> = withContext(thread) {
        if (closed || words.isEmpty() || Build.VERSION.SDK_INT < 35) return@withContext emptyList()
        renderer.openPage(index).use { page ->
            words.flatMap { w -> page.searchText(w).flatMap { it.bounds } }
        }
    }

    suspend fun close() = withContext(thread) {
        if (!closed) {
            closed = true
            renderer.close()
            fd.close()
        }
    }

    companion object {
        private const val MAX_PIXELS = 12_000_000

        fun open(file: File): PdfDoc? = try {
            val fd = ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
            try {
                PdfDoc(fd, PdfRenderer(fd))
            } catch (e: Exception) {
                fd.close()
                null
            }
        } catch (e: Exception) {
            null
        }

        /** The text of one page (1-based), or null (Android < 15, damaged file, no such page). */
        fun pageText(file: File, page: Int): String? {
            if (Build.VERSION.SDK_INT < 35) return null
            return try {
                ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY).use { fd ->
                    PdfRenderer(fd).use { r ->
                        if (page < 1 || page > r.pageCount) return null
                        r.openPage(page - 1).use { p -> p.textContents.joinToString("\n") { it.text } }
                    }
                }
            } catch (e: Exception) {
                null
            }
        }
    }
}
