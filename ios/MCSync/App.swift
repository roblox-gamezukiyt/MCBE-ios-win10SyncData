import SwiftUI
import UniformTypeIdentifiers

@main
struct MCSyncApp: App {
    var body: some Scene { WindowGroup { ContentView() } }
}

final class Model: ObservableObject {
    @Published var log = ""
    @Published var busy = false
    func add(_ s: String) {
        let f = DateFormatter(); f.dateFormat = "HH:mm:ss"
        let line = "\(f.string(from: Date())) \(s)\n"
        DispatchQueue.main.async { self.log += line }
    }
}

struct FolderPicker: UIViewControllerRepresentable {
    var onPick: (URL) -> Void
    func makeUIViewController(context: Context) -> UIDocumentPickerViewController {
        let p = UIDocumentPickerViewController(forOpeningContentTypes: [.folder])
        p.delegate = context.coordinator
        return p
    }
    func updateUIViewController(_ vc: UIDocumentPickerViewController, context: Context) {}
    func makeCoordinator() -> Coord { Coord(onPick) }
    final class Coord: NSObject, UIDocumentPickerDelegate {
        let onPick: (URL) -> Void
        init(_ f: @escaping (URL) -> Void) { onPick = f }
        func documentPicker(_ c: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
            if let u = urls.first { onPick(u) }
        }
    }
}

struct ContentView: View {
    @AppStorage("host") var host = "192.168.0.10:8765"
    @AppStorage("token") var token = ""
    @AppStorage("root") var root = "user"
    @AppStorage("cats") var catsRaw = "worlds"
    @AppStorage("mode") var mode = "both"
    @AppStorage("auto") var auto = false
    @AppStorage("interval") var interval = 15
    @AppStorage("backup") var backup = true
    @AppStorage("folderName") var folderName = ""
    @StateObject var model = Model()
    @State var showPicker = false
    @State var loop: Task<Void, Never>?

    let allCats: [(String, String)] = [
        ("all", "すべて"), ("worlds", "ワールド"), ("behavior_packs", "ビヘイビアパック"),
        ("resource_packs", "リソースパック"), ("skin_packs", "スキンパック"),
        ("world_templates", "テンプレート"), ("settings", "設定(minecraftpe)"),
        ("screenshots", "スクリーンショット"), ("development", "開発用パック"),
    ]

    func catBinding(_ k: String) -> Binding<Bool> {
        Binding(
            get: { Set(catsRaw.split(separator: ",").map(String.init)).contains(k) },
            set: { on in
                var s = Set(catsRaw.split(separator: ",").map(String.init))
                if on { s.insert(k) } else { s.remove(k) }
                catsRaw = s.sorted().joined(separator: ",")
            })
    }

    var body: some View {
        NavigationView {
            Form {
                Section("PC") {
                    TextField("ホスト (例 192.168.0.10:8765)", text: $host)
                        .autocapitalization(.none).disableAutocorrection(true).keyboardType(.URL)
                    TextField("トークン", text: $token).autocapitalization(.none).disableAutocorrection(true)
                    Picker("PC側データ", selection: $root) {
                        Text("user").tag("user"); Text("shared").tag("shared")
                    }.pickerStyle(.segmented)
                }
                Section("iPhone側 com.mojang フォルダ") {
                    Button(folderName.isEmpty ? "フォルダを選択 (ファイル > このiPhone内 > Minecraft > games > com.mojang)"
                                              : "選択中: \(folderName)  (変更)") { showPicker = true }
                }
                Section("同期するデータ") {
                    ForEach(allCats, id: \.0) { Toggle($0.1, isOn: catBinding($0.0)) }
                    Picker("方向", selection: $mode) {
                        Text("双方向(新しい方を採用)").tag("both")
                        Text("PC → iPhone のみ").tag("pull")
                        Text("iPhone → PC のみ").tag("push")
                    }
                    Toggle("同期前にバックアップ", isOn: $backup)
                }
                Section("自動同期 (アプリ起動中のみ)") {
                    Toggle("自動同期 ON", isOn: $auto)
                    Stepper("間隔: \(interval) 分", value: $interval, in: 1...240)
                }
                Section {
                    Button(model.busy ? "同期中…" : "今すぐ同期") { Task { await runSync() } }
                        .disabled(model.busy)
                    Text(model.log).font(.system(size: 11, design: .monospaced))
                }
            }
            .navigationTitle("MC Sync")
        }
        .navigationViewStyle(.stack)
        .sheet(isPresented: $showPicker) {
            FolderPicker { url in
                FolderStore.save(url)
                folderName = url.lastPathComponent
                showPicker = false
            }
        }
        .onAppear { restartLoop() }
        .onChange(of: auto) { _ in restartLoop() }
        .onChange(of: interval) { _ in restartLoop() }
    }

    @MainActor func runSync() async {
        guard !model.busy else { return }
        guard let folder = FolderStore.resolve() else { model.add("先にMinecraftのcom.mojangフォルダを選択してください"); return }
        model.busy = true
        let cfg = SyncConfig(host: host, token: token, root: root,
                             cats: catsRaw.split(separator: ",").map(String.init).isEmpty ? ["all"] : catsRaw.split(separator: ",").map(String.init),
                             mode: mode, backup: backup, folder: folder)
        model.add("同期開始")
        do { try await Syncer(cfg, log: model.add).run(); model.add("完了") }
        catch { model.add("エラー: \(error.localizedDescription)") }
        model.busy = false
    }

    @MainActor func restartLoop() {
        loop?.cancel()
        UIApplication.shared.isIdleTimerDisabled = auto
        guard auto else { return }
        let mins = max(1, interval)
        loop = Task { @MainActor in
            while !Task.isCancelled {
                await runSync()
                try? await Task.sleep(nanoseconds: UInt64(mins) * 60 * 1_000_000_000)
            }
        }
    }
}
