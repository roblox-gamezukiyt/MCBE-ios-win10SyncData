import Foundation

struct Entry: Codable { let p: String; let s: Int; let m: Int }

let catFolders: [String: [String]] = [
    "worlds": ["minecraftWorlds"],
    "behavior_packs": ["behavior_packs"],
    "resource_packs": ["resource_packs"],
    "skin_packs": ["skin_packs"],
    "world_templates": ["world_templates"],
    "settings": ["minecraftpe"],
    "screenshots": ["Screenshots"],
    "development": ["development_behavior_packs", "development_resource_packs", "development_skin_packs"],
]

struct SyncConfig {
    var host: String
    var token: String
    var root: String
    var cats: [String]
    var mode: String      // both / pull(PC→iPhone) / push(iPhone→PC)
    var backup: Bool
    var folder: URL       // iPhoneのcom.mojang
}

enum FolderStore {
    static func save(_ url: URL) {
        let ok = url.startAccessingSecurityScopedResource()
        if let d = try? url.bookmarkData() { UserDefaults.standard.set(d, forKey: "bookmark") }
        if ok { url.stopAccessingSecurityScopedResource() }
    }
    static func resolve() -> URL? {
        guard let d = UserDefaults.standard.data(forKey: "bookmark") else { return nil }
        var stale = false
        return try? URL(resolvingBookmarkData: d, bookmarkDataIsStale: &stale)
    }
}

final class Syncer {
    let c: SyncConfig
    let log: (String) -> Void
    init(_ c: SyncConfig, log: @escaping (String) -> Void) { self.c = c; self.log = log }

    private func enc(_ s: String) -> String {
        s.addingPercentEncoding(withAllowedCharacters:
            CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")) ?? s
    }

    private func make(_ path: String, _ q: [String: String], _ method: String) -> URLRequest {
        let qs = q.map { "\($0.key)=\(enc($0.value))" }.joined(separator: "&")
        var r = URLRequest(url: URL(string: "http://\(c.host)\(path)?\(qs)")!)
        r.httpMethod = method
        r.setValue(c.token, forHTTPHeaderField: "X-Token")
        r.timeoutInterval = 120
        return r
    }

    private func check(_ resp: URLResponse) throws {
        if let h = resp as? HTTPURLResponse, h.statusCode >= 300 {
            throw NSError(domain: "mcsync", code: h.statusCode,
                          userInfo: [NSLocalizedDescriptionKey: "HTTP \(h.statusCode)"])
        }
    }

    private var folderNames: [String] {
        c.cats.contains("all") ? [""] : c.cats.flatMap { catFolders[$0] ?? [] }
    }

    func localManifest() -> [String: Entry] {
        var out = [String: Entry]()
        let fm = FileManager.default
        for f in folderNames {
            let top = f.isEmpty ? c.folder : c.folder.appendingPathComponent(f)
            guard let en = fm.enumerator(atPath: top.path) else { continue }
            for case let e as String in en {
                if (e as NSString).lastPathComponent == "LOCK" { continue }
                let rel = f.isEmpty ? e : f + "/" + e
                guard let a = try? fm.attributesOfItem(atPath: c.folder.appendingPathComponent(rel).path),
                      (a[.type] as? FileAttributeType) == .typeRegular else { continue }
                let size = (a[.size] as? NSNumber)?.intValue ?? 0
                let m = Int((a[.modificationDate] as? Date)?.timeIntervalSince1970 ?? 0)
                out[rel] = Entry(p: rel, s: size, m: m)
            }
        }
        return out
    }

    func localBackup() throws {
        let fm = FileManager.default
        let docs = fm.urls(for: .documentDirectory, in: .userDomainMask)[0].appendingPathComponent("Backups")
        let f = DateFormatter(); f.dateFormat = "yyyyMMdd-HHmmss"
        let dest = docs.appendingPathComponent(f.string(from: Date()))
        try fm.createDirectory(at: dest, withIntermediateDirectories: true)
        for n in folderNames {
            let src = n.isEmpty ? c.folder : c.folder.appendingPathComponent(n)
            guard fm.fileExists(atPath: src.path) else { continue }
            try fm.copyItem(at: src, to: dest.appendingPathComponent(n.isEmpty ? "all" : n))
        }
        let list = ((try? fm.contentsOfDirectory(atPath: docs.path)) ?? []).sorted()
        for old in list.dropLast(5) { try? fm.removeItem(at: docs.appendingPathComponent(old)) }
    }

    func download(_ p: String, m: Int) async throws {
        let (tmp, resp) = try await URLSession.shared.download(for: make("/file", ["root": c.root, "path": p], "GET"))
        try check(resp)
        let dest = c.folder.appendingPathComponent(p)
        let fm = FileManager.default
        try fm.createDirectory(at: dest.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? fm.removeItem(at: dest)
        try fm.moveItem(at: tmp, to: dest)
        try fm.setAttributes([.modificationDate: Date(timeIntervalSince1970: TimeInterval(m))], ofItemAtPath: dest.path)
    }

    func upload(_ p: String, m: Int) async throws {
        var r = make("/file", ["root": c.root, "path": p], "PUT")
        r.setValue(String(m), forHTTPHeaderField: "X-Mtime")
        let (_, resp) = try await URLSession.shared.upload(for: r, fromFile: c.folder.appendingPathComponent(p))
        try check(resp)
    }

    func run() async throws {
        let ok = c.folder.startAccessingSecurityScopedResource()
        defer { if ok { c.folder.stopAccessingSecurityScopedResource() } }

        let q = ["root": c.root, "cats": c.cats.joined(separator: ",")]
        let (data, resp) = try await URLSession.shared.data(for: make("/manifest", q, "GET"))
        try check(resp)
        let remote = Dictionary(uniqueKeysWithValues: try JSONDecoder().decode([Entry].self, from: data).map { ($0.p, $0) })

        if c.backup {
            try localBackup()
            _ = try? await URLSession.shared.data(for: make("/backup", q, "POST"))
            log("バックアップ済み(iPhone/PC)")
        }

        let local = localManifest()
        let pull = c.mode != "push", push = c.mode != "pull"
        var down = 0, up = 0, fail = 0
        for p in Set(remote.keys).union(local.keys).sorted() {
            do {
                switch (remote[p], local[p]) {
                case let (r?, nil):
                    if pull { try await download(p, m: r.m); down += 1 }
                case let (nil, l?):
                    if push { try await upload(p, m: l.m); up += 1 }
                case let (r?, l?):
                    if r.s == l.s && abs(r.m - l.m) <= 2 { continue }
                    if r.m > l.m && pull { try await download(p, m: r.m); down += 1 }
                    else if l.m > r.m && push { try await upload(p, m: l.m); up += 1 }
                default: break
                }
            } catch {
                fail += 1
                log("失敗 \(p): \(error.localizedDescription)")
            }
        }
        log("DL \(down) / UL \(up) / 失敗 \(fail)")
    }
}
