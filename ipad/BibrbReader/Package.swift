// swift-tools-version: 6.0

// Native app, built and installed with xtool (see ../README.md). The sources are symlinks to the
// Swift Playgrounds version in ../BibrbReader.swiftpm, so both stay the same app.

import PackageDescription

let package = Package(
    name: "BibrbReader",
    platforms: [
        .iOS(.v17),
        .macOS(.v14),
    ],
    products: [
        .library(name: "BibrbReader", targets: ["BibrbReader"]),
    ],
    targets: [
        .target(
            name: "BibrbReader",
            swiftSettings: [.swiftLanguageMode(.v5)]
        ),
    ]
)
