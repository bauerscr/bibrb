package org.bibrb.reader

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import org.bibrb.reader.ui.App
import org.bibrb.reader.ui.BibrbTheme

class MainActivity : ComponentActivity() {
    private val store: LibraryStore by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            BibrbTheme { App(store) }
        }
    }

    override fun onResume() {
        super.onResume()
        store.resumed()            // pick up a new index, or the access just granted
    }
}
