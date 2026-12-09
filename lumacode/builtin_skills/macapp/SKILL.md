---
name: macapp
description: Build a small native Mac app or menu-bar utility in SwiftUI with Swift Package Manager. Load this before writing Swift.
---

# Small Mac apps

1. **Name the one job** the app does, in one line.
2. **Package layout** (Swift Package Manager, no Xcode project):
   - `Package.swift` with `// swift-tools-version:5.9`, `platforms: [.macOS(.v14)]`, one `.executableTarget`.
   - `Sources/<Name>/<Name>App.swift` with `@main struct <Name>App: App`.
   - Menu-bar apps use `MenuBarExtra("Name", systemImage: "...") { ... }` with `.menuBarExtraStyle(.window)` and set `NSApp.setActivationPolicy(.accessory)` in an `init` or app delegate so no Dock icon shows.
3. **Build** with `swift build` and fix every error and warning you caused. Build output is long: pipe through `tail -30`.
4. **Check it runs** with `app_check` if available, or `swift run` briefly in the background and confirm the process starts.
5. **Reply** with the path, how to run it (`swift run` or the built binary path), and what it does.

## Rules

- SwiftUI first; AppKit only for what SwiftUI can't do.
- State in one `@Observable` model (macOS 14), views small.
- Timers: `Timer.publish` or a `Task` loop with `try await Task.sleep(for:)`; keep time from a start date so sleep doesn't drift it.
- Notifications: `UserNotifications`, ask permission once on first use, handle denial quietly.
- Standard controls, SF Symbols, system colors so light and dark both work, keyboard shortcuts for the main actions.
- No third-party packages unless asked. No network unless asked.
