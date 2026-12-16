package org.bibrb.reader.ui

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.DocumentsContract
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.unit.dp
import org.bibrb.reader.LibraryStore
import java.io.File

@Composable
fun BibrbTheme(content: @Composable () -> Unit) {
    val dark = isSystemInDarkTheme()
    val ctx = LocalContext.current
    val colors = when {
        Build.VERSION.SDK_INT >= 31 -> if (dark) dynamicDarkColorScheme(ctx) else dynamicLightColorScheme(ctx)
        dark -> darkColorScheme()
        else -> lightColorScheme()
    }
    MaterialTheme(colorScheme = colors, content = content)
}

@Composable
fun App(store: LibraryStore) {
    // the system folder picker; its answer is turned into a plain path (see treeToFile)
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) {
            val dir = treeToFile(uri)
            if (dir != null) store.useFolder(dir) else store.toast("That folder is not on the phone's storage")
        }
    }
    val chooseFolder = { picker.launch(null) }

    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        if (store.folder == null || !store.hasStorageAccess) {
            Onboarding(store, chooseFolder)
        } else {
            LibraryScreen(store, chooseFolder)
            // over the library, so that its list, scroll position and drawer stay as they were
            store.pageView?.let { pv ->
                Dialog(
                    onDismissRequest = { store.pageView = null },
                    properties = DialogProperties(usePlatformDefaultWidth = false),
                ) {
                    Surface(Modifier.fillMaxSize()) {
                        PageViewer(store, pv, close = { store.pageView = null })
                    }
                }
            }
        }
    }
}

/** "primary:Literature" → /storage/emulated/0/Literature; "1234-ABCD:x" → /storage/1234-ABCD/x. */
fun treeToFile(uri: Uri): File? {
    val id = try { DocumentsContract.getTreeDocumentId(uri) } catch (e: IllegalArgumentException) { return null }
    val volume = id.substringBefore(':')
    val path = id.substringAfter(':', "")
    val base = if (volume.equals("primary", ignoreCase = true)) Environment.getExternalStorageDirectory()
    else File("/storage/$volume")
    val dir = if (path.isEmpty()) base else File(base, path)
    return dir.takeIf { it.isDirectory }
}

/** Likely places of the synced Literature folder, for a one-tap start. */
private fun candidates(): List<File> {
    val root = Environment.getExternalStorageDirectory()
    return listOf("Literature", "Sync/Literature", "Syncthing/Literature", "Documents/Literature")
        .map { File(root, it) }
        .filter { File(it, LibraryStore.INDEX_PATH).isFile }
}

@Composable
private fun Onboarding(store: LibraryStore, chooseFolder: () -> Unit) {
    val ctx = LocalContext.current
    var typed by remember { mutableStateOf(store.folder?.path ?: "") }
    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text("Bibrb Reader", style = MaterialTheme.typography.headlineMedium)
        Text(
            "Search your bibrb library and open its documents on the phone. The app reads " +
                ".bibrb/index.json (written by /export in bibrb) and the documents from your Literature " +
                "folder as Syncthing keeps it. Nothing there is changed.",
            style = MaterialTheme.typography.bodyLarge,
        )

        Text("1. Access to the folder", style = MaterialTheme.typography.titleMedium)
        if (store.hasStorageAccess) {
            Text("✓ Allowed", color = MaterialTheme.colorScheme.primary)
        } else {
            Text(
                "Android lets an app read a synced folder in place only with “All files access”. " +
                    "Turn it on for Bibrb on the next screen, then come back.",
                style = MaterialTheme.typography.bodyMedium,
            )
            Button(onClick = {
                val i = Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:" + ctx.packageName))
                try { ctx.startActivity(i) } catch (e: Exception) {
                    ctx.startActivity(Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION))
                }
            }) {
                Icon(Icons.Default.Lock, null)
                Text("  Allow access to all files")
            }
        }

        Text("2. The Literature folder", style = MaterialTheme.typography.titleMedium)
        val folder = store.folder
        if (folder != null) Text("Chosen: ${folder.path}", style = MaterialTheme.typography.bodyMedium)
        if (store.hasStorageAccess) {
            for (c in candidates().filter { it != folder }) {
                FilledTonalButton(onClick = { store.useFolder(c) }, modifier = Modifier.fillMaxWidth()) {
                    Icon(Icons.Default.Check, null)
                    Text("  Use ${c.path}")
                }
            }
        }
        Button(onClick = chooseFolder, enabled = store.hasStorageAccess) {
            Icon(Icons.Default.Folder, null)
            Text("  Choose Literature folder…")
        }
        OutlinedTextField(
            value = typed,
            onValueChange = { typed = it },
            label = { Text("…or type its path") },
            singleLine = true,
            enabled = store.hasStorageAccess,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done, autoCorrectEnabled = false),
            modifier = Modifier.fillMaxWidth(),
        )
        TextButton(
            onClick = {
                val d = File(typed.trim())
                if (d.isDirectory) store.useFolder(d) else store.toast("No folder ${d.path}")
            },
            enabled = store.hasStorageAccess && typed.isNotBlank(),
        ) { Text("Use this path") }
    }
}
