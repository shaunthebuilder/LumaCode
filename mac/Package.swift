// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "LumaCode",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "LumaCode", path: "Sources/LumaCode",
                          linkerSettings: [.linkedFramework("Carbon"), .linkedFramework("WebKit")])
    ]
)
