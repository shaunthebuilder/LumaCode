import AppKit
import Foundation

let args = CommandLine.arguments
guard args.count > 1 else { print("{\"default\":null,\"apps\":[]}"); exit(0) }
let url = URL(fileURLWithPath: args[1])
let ws = NSWorkspace.shared
func entry(_ u: URL) -> [String: String] {
    var name = FileManager.default.displayName(atPath: u.path)
    if name.hasSuffix(".app") { name = String(name.dropLast(4)) }
    return ["name": name, "path": u.path]
}
var out: [String: Any] = ["default": NSNull()]
if let d = ws.urlForApplication(toOpen: url) { out["default"] = entry(d) }
out["apps"] = ws.urlsForApplications(toOpen: url).map(entry)
let data = try! JSONSerialization.data(withJSONObject: out)
print(String(data: data, encoding: .utf8)!)
