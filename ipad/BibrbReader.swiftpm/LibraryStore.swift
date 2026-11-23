import Foundation
import SwiftUI

/// The library folder (chosen once, remembered as a bookmark) and its index.
@MainActor
final class LibraryStore: ObservableObject {
    @Published var folder: URL? = nil
    @Published var index: LibraryIndex? = nil
    @Published var problem: String? = nil
    @Published var loading = false
    @Published var query = ""
    @Published var sort: SortOrder = .relevance

    private let bookmarkKey = "libraryFolderBookmark"
    private var indexDate: Date? = nil

    static let indexPath = ".bibrb/index.json"

    init() {
        restoreFolder()
    }

    var results: [BibEntry] {
        guard let index else { return [] }
        return search(index.entries, text: query, sort: sort)
    }

    var topJournals: [String] {
        guard let index else { return [] }
        return index.journals.sorted { $0.value != $1.value ? $0.value > $1.value : $0.key < $1.key }
            .prefix(40).map { $0.key }
    }

    // MARK: folder

    func setFolder(_ url: URL) {
        _ = url.startAccessingSecurityScopedResource()
        do {
            let data = try url.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil)
            UserDefaults.standard.set(data, forKey: bookmarkKey)
        } catch {
            problem = "Could not remember the folder: \(error.localizedDescription)"
        }
        folder = url
        reload(force: true)
    }

    private func restoreFolder() {
        guard let data = UserDefaults.standard.data(forKey: bookmarkKey) else { return }
        var stale = false
        do {
            let url = try URL(resolvingBookmarkData: data, options: [], relativeTo: nil, bookmarkDataIsStale: &stale)
            _ = url.startAccessingSecurityScopedResource()
            if stale, let fresh = try? url.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil) {
                UserDefaults.standard.set(fresh, forKey: bookmarkKey)
            }
            folder = url
            reload(force: true)
        } catch {
            problem = "The library folder is no longer accessible. Please choose it again."
        }
    }

    func fileURL(_ relative: String) -> URL? {
        folder?.appendingPathComponent(relative)
    }

    func fileExists(_ relative: String) -> Bool {
        guard let url = fileURL(relative) else { return false }
        return FileManager.default.fileExists(atPath: url.path)
    }

    // MARK: index

    /// Reload the index if it changed on disk (Möbius Sync brings a new one after /export).
    func reload(force: Bool = false) {
        guard let folder else { return }
        let indexPath = Self.indexPath
        let url = folder.appendingPathComponent(indexPath)
        let date = (try? FileManager.default.attributesOfItem(atPath: url.path)[.modificationDate]) as? Date
        if !force, date != nil, date == indexDate { return }
        loading = true
        Task.detached(priority: .userInitiated) {
            let result: Result<LibraryIndex, Error>
            do {
                let data = try Data(contentsOf: url)
                result = .success(try JSONDecoder().decode(LibraryIndex.self, from: data))
            } catch {
                result = .failure(error)
            }
            await MainActor.run {
                self.loading = false
                switch result {
                case .success(let idx):
                    self.index = idx
                    self.indexDate = date
                    self.problem = nil
                case .failure(let error):
                    if FileManager.default.fileExists(atPath: url.path) {
                        self.problem = "Could not read \(indexPath): \(error.localizedDescription)"
                    } else {
                        self.problem = "No \(indexPath) in this folder yet. Run /export in bibrb on the "
                            + "computer and let Möbius Sync bring it over."
                    }
                }
            }
        }
    }
}
