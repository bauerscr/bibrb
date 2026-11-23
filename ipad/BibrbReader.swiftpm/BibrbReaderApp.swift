import SwiftUI

@main
struct BibrbReaderApp: App {
    @StateObject private var store = LibraryStore()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(store)
                .tint(Color(red: 0.85, green: 0.47, blue: 0.34))      // bibrb coral
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { store.reload() }                    // pick up a new index
        }
    }
}
