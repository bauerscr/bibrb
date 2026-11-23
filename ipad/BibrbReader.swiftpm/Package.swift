// swift-tools-version: 5.9

// Swift Playgrounds app package: open this folder (BibrbReader.swiftpm) in Swift Playgrounds on the iPad.

import PackageDescription
import AppleProductTypes

let package = Package(
    name: "Bibrb Reader",
    platforms: [
        .iOS("17.0")
    ],
    products: [
        .iOSApplication(
            name: "Bibrb Reader",
            targets: ["AppModule"],
            bundleIdentifier: "org.bibrb.reader",
            displayVersion: "0.1",
            bundleVersion: "1",
            appIcon: .placeholder(icon: .leaf),
            accentColor: .presetColor(.orange),
            supportedDeviceFamilies: [
                .pad,
                .phone
            ],
            supportedInterfaceOrientations: [
                .portrait,
                .landscapeRight,
                .landscapeLeft,
                .portraitUpsideDown(.when(deviceFamilies: [.pad]))
            ]
        )
    ],
    targets: [
        .executableTarget(
            name: "AppModule",
            path: "."
        )
    ]
)
