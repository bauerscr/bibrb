import SwiftUI

@main
struct BibrbReaderApp: App {
    @StateObject private var store = LibraryStore()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(store)
                .tint(.blue)
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { store.reload() }                    // pick up a new index
        }
    }
}
