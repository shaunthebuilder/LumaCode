import Foundation

struct Approval: Decodable, Identifiable, Equatable {
    let id: String
    let session: String?
    let action: String?
    let reason: String?
    let status: String?
    let created: String?
    let title: String?
}

/// A task that ended, told once.
struct News: Decodable {
    let kind: String?
    let session: String?
    let title: String?
    let how: String?
    let line: String?
    let seconds: Int?
}

/// What changed since the last answer. GET /pulse waits until something does.
struct Pulse: Decodable {
    let v: Int
    let boot: String
    let all: Bool
    let sessions: [SessionInfo]
    let gone: [String]
    let news: [News]
    let approvals: [Approval]?
    let loops: [LoopInfo]?
}

struct SessionInfo: Decodable {
    let id: String
    let status: String?
}

struct LoopInfo: Decodable, Identifiable {
    let id: String
    let title: String?
    let goal: String?
    let status: String?
    let deadline: Double?
    var name: String { String((title ?? goal ?? id).prefix(48)) }
    var live: Bool { ["running", "paused", "stopping"].contains(status ?? "") }
}

enum Daemon {
    static let base = URL(string: "http://127.0.0.1:7788")!

    static var dataHome: URL {
        if let h = ProcessInfo.processInfo.environment["LUMACODE_HOME"], !h.isEmpty {
            return URL(fileURLWithPath: h)
        }
        return FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/LumaCode")
    }

    static func token() -> String? {
        guard let s = try? String(contentsOf: dataHome.appendingPathComponent("api.token"), encoding: .utf8) else { return nil }
        let t = s.trimmingCharacters(in: .whitespacesAndNewlines)
        return t.isEmpty ? nil : t
    }

    static func lumaPath() -> String? {
        guard let s = try? String(contentsOf: dataHome.appendingPathComponent("luma.path"), encoding: .utf8) else { return nil }
        let p = s.trimmingCharacters(in: .whitespacesAndNewlines)
        return FileManager.default.isExecutableFile(atPath: p) ? p : nil
    }

    static let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 2
        c.timeoutIntervalForResource = 2
        return URLSession(configuration: c)
    }()

    static func request(_ path: String, method: String = "GET", body: [String: Any]? = nil) -> URLRequest {
        var r = URLRequest(url: URL(string: base.absoluteString + "/" + path)!)
        r.httpMethod = method
        if let t = token() { r.setValue(t, forHTTPHeaderField: "X-Luma-Token") }
        if let body {
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
            r.httpBody = try? JSONSerialization.data(withJSONObject: body)
        }
        return r
    }

    private static let patient: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 120  // the service answers within 100 s, news or not
        c.timeoutIntervalForResource = 120
        return URLSession(configuration: c)
    }()

    static func pulse(since v: Int, boot: String) async -> Pulse? {
        guard let (data, resp) = try? await patient.data(for: request("pulse?since=\(v)&boot=\(boot)")),
              (resp as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        return try? JSONDecoder().decode(Pulse.self, from: data)
    }

    static func healthy() async -> Bool {
        guard let (_, resp) = try? await session.data(for: request("health")) else { return false }
        return (resp as? HTTPURLResponse)?.statusCode == 200
    }

    static func get<T: Decodable>(_ path: String, as: T.Type) async -> T? {
        guard let (data, resp) = try? await session.data(for: request(path)),
              (resp as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        return try? JSONDecoder().decode(T.self, from: data)
    }

    @discardableResult
    static func decide(_ id: String, approve: Bool) async -> Bool {
        let r = request("approvals/\(id)", method: "POST", body: ["decision": approve ? "approve" : "deny"])
        guard let (_, resp) = try? await session.data(for: r) else { return false }
        return (resp as? HTTPURLResponse)?.statusCode == 200
    }

    static func liveLoops() async -> [LoopInfo] {
        (await get("loops", as: [LoopInfo].self) ?? []).filter(\.live)
    }

    /// Stop a loop and wait until it has (the daemon answers once the work is cancelled, within a few seconds).
    @discardableResult
    static func stopLoop(_ id: String) async -> Bool {
        var r = request("loops/\(id)/stop", method: "POST", body: [:])
        r.timeoutInterval = 12
        guard let (_, resp) = try? await URLSession.shared.data(for: r) else { return false }
        return (resp as? HTTPURLResponse)?.statusCode == 200
    }

    /// Start the daemon via the recorded bin/luma path. Returns false if no path is known.
    static func start() async -> Bool {
        guard let p = lumaPath() else { return false }
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: p)
        proc.arguments = ["daemon", "start"]
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        do { try proc.run() } catch { return false }
        for _ in 0..<20 {
            if await healthy() { return true }
            try? await Task.sleep(nanoseconds: 500_000_000)
        }
        return await healthy()
    }
}
