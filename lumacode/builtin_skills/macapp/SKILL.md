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
3. **Build** with `swift build --disable-sandbox` (plain `swift build` can't start its own sandbox inside this one) and fix every error and warning you caused. Build output is long: pipe through `tail -30`.
4. **Look at it** with `app_check` on the package folder: it opens the app out of sight and shows you its windows, or its menu-bar panel, in light and dark. It also clicks, types and presses keys: give it `actions`, up to 30 in one call, and name each control by its label. Go to every screen that way. What the app saves is still there at the next `app_check`; to start it fresh, delete the `home` folder in `.luma/render/<app name>/`. Fix cut-off labels, cramped or uneven spacing and anything unreadable, build again, and look again. Then run `visual_review` on the folder once and fix every high-severity issue.
5. **Reply** with the path, how to run it (`swift run` or the built binary path), and what it does.

## Rules

- Dark mode: a colour of your own needs a light and a dark value, and this is the call that works: `Color(nsColor: NSColor(name: nil, dynamicProvider: { $0.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? darkNSColor : lightNSColor }))`. Never fix the app to light only.
- A keyboard shortcut goes on a button: `.keyboardShortcut("1", modifiers: .command)`. Always with a modifier: a plain letter would fire while someone types.
- SwiftUI first; AppKit only for what SwiftUI can't do.
- Give the window an opening size that shows its biggest screen whole, on the scene: `WindowGroup { ... }.defaultSize(width: 1000, height: 760)` suits a calendar or a board. With only a minimum it opens at the minimum.
- State in one `@Observable` model (macOS 14), views small.
- Never write `==` or `hash(into:)` for the things a list shows. Swift's own compare every value; one that compares only the `id` leaves the old words on screen after an edit.
- **Taste on a Mac is restraint**: standard controls, materials and SF Symbols, one accent colour, generous margins (20 pt), and two or three text styles (`.title2`, `.body`, `.secondary`). Give its one important number, picture or list the most space, and let everything else step back.
- Timers: `Timer.publish` or a `Task` loop with `try await Task.sleep(for:)`; keep time from a start date so sleep doesn't drift it.
- Notifications: `UserNotifications`, ask permission once on first use, handle denial quietly.
- Standard controls, SF Symbols, system colors so light and dark both work, keyboard shortcuts for the main actions.
- No third-party packages unless asked. No network unless asked.
