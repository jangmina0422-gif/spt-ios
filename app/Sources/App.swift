// Switch 游戏 → iPhone IPA 转换器。
// 用法：用“文件”App 把 prod.keys 和游戏 NSP（每个游戏一个文件夹，更新和 DLC 放在同一个文件夹）放进本 App 的文件夹，点游戏开始转换；
// 生成的 IPA 用“分享”交给自己的签名工具安装。转换要在前台进行（切到后台 iOS 会暂停它），期间屏幕保持常亮。
import SwiftUI
import UIKit

@main
struct ConverterApp: App {
    @StateObject private var m = Model()
    var body: some Scene { WindowGroup { ContentView().environmentObject(m) } }
}

struct LogLine: Identifiable { let id: Int; let text: String; let red: Bool }

final class Model: ObservableObject {
    @Published var games: [URL] = []
    @Published var ipas: [URL] = []
    @Published var keysOK = false
    @Published var free = ""
    @Published var running = false
    @Published var stage = ""
    @Published var step = ""
    @Published var lines: [LogLine] = []
    @Published var result = ""
    @Published var lang = ""   // 空 = 按游戏自动选

    let fm = FileManager.default
    var docs: URL { fm.urls(for: .documentDirectory, in: .userDomainMask)[0] }
    var support: URL { fm.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0] }
    private var timer: Timer?
    private var logURL: URL?
    private var logPos: UInt64 = 0
    private var partial = Data()
    private var nLines = 0

    init() { ensureDocs(); scan() }

    // “文件”App 不显示空的 Documents，所以首次启动时放一份说明，让“Switch 转换”文件夹出现
    func ensureDocs() {
        try? fm.createDirectory(at: docs, withIntermediateDirectories: true)
        let readme = docs.appendingPathComponent("使用说明.txt")
        if !fm.fileExists(atPath: readme.path) {
            let text = """
            把 prod.keys 放在这个文件夹（和本说明同一层）。
            每个游戏建一个文件夹，把 NSP（本体、更新、DLC）放进去；直接放在这里的单个 NSP 会自动移进同名文件夹。
            回到“Switch 转换”App，下拉刷新，点游戏开始转换。转换日志在游戏文件夹里的“转换日志.txt”。

            """
            try? text.write(to: readme, atomically: true, encoding: .utf8)
        }
    }

    func scan() {
        // 文件夹最上层的单个 NSP：挪进同名文件夹（转换脚本以文件夹为单位，生成的工作文件也放在那里）
        let top = (try? fm.contentsOfDirectory(at: docs, includingPropertiesForKeys: [.isDirectoryKey])) ?? []
        for u in top where u.pathExtension.lowercased() == "nsp" {
            let d = docs.appendingPathComponent(u.deletingPathExtension().lastPathComponent)
            try? fm.createDirectory(at: d, withIntermediateDirectories: true)
            try? fm.moveItem(at: u, to: d.appendingPathComponent(u.lastPathComponent))
        }
        let all = (try? fm.contentsOfDirectory(at: docs, includingPropertiesForKeys: [.isDirectoryKey])) ?? []
        games = all.filter { u in
            ((try? u.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) ?? false) &&
            ((try? fm.contentsOfDirectory(atPath: u.path)) ?? []).contains { $0.lowercased().hasSuffix(".nsp") }
        }.sorted { $0.lastPathComponent < $1.lastPathComponent }
        ipas = all.filter { $0.pathExtension.lowercased() == "ipa" }.sorted { $0.lastPathComponent < $1.lastPathComponent }
        keysOK = fm.fileExists(atPath: docs.appendingPathComponent("prod.keys").path)
        if let v = try? docs.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]).volumeAvailableCapacityForImportantUsage {
            free = ByteCountFormatter.string(fromByteCount: v, countStyle: .file)
        }
    }

    func start(_ game: URL) {
        guard !running else { return }
        let out = docs.appendingPathComponent(game.lastPathComponent + ".ipa")
        let log = game.appendingPathComponent("转换日志.txt")
        let job: [String: Any] = ["bundle": Bundle.main.bundlePath, "rt": support.appendingPathComponent("rt").path, "nsp_dir": game.path,
                                  "keys": docs.appendingPathComponent("prod.keys").path, "out": out.path, "lang": lang, "log": log.path]
        let jf = support.appendingPathComponent("job.json")
        try? fm.createDirectory(at: support, withIntermediateDirectories: true)
        guard let data = try? JSONSerialization.data(withJSONObject: job), (try? data.write(to: jf)) != nil else { result = "无法写入任务文件"; return }
        try? fm.removeItem(at: log); fm.createFile(atPath: log.path, contents: nil)
        running = true; stage = "启动 Python…"; step = ""; lines = []; nLines = 0; result = ""
        logURL = log; logPos = 0; partial = Data()
        UIApplication.shared.isIdleTimerDisabled = true
        timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in self?.tail() }
        nxr_run(Bundle.main.bundlePath, jf.path) { [weak self] rc, err in
            guard let self else { return }
            self.tail(); self.timer?.invalidate(); self.timer = nil
            self.running = false; UIApplication.shared.isIdleTimerDisabled = false
            if let err { self.result = "Python 启动失败：\(err)" }
            else if self.result.isEmpty { self.result = rc == 0 ? "转换脚本已结束" : "转换脚本出错（\(rc)），详见日志" }
            self.scan()
        }
    }

    private func add(_ s: String, red: Bool = false) {
        nLines += 1; lines.append(LogLine(id: nLines, text: s, red: red || s.contains("[RED]") || s.contains("FAIL")))
        if lines.count > 400 { lines.removeFirst(lines.count - 400) }
    }

    private func tail() {
        guard let u = logURL, let h = try? FileHandle(forReadingFrom: u) else { return }
        defer { try? h.close() }
        try? h.seek(toOffset: logPos)
        let d = h.readDataToEndOfFile(); logPos += UInt64(d.count)
        partial.append(d)
        while let nl = partial.firstIndex(of: 10) {
            let line = String(decoding: partial[partial.startIndex..<nl], as: UTF8.self); partial.removeSubrange(partial.startIndex...nl)
            guard line.hasPrefix("{"), let o = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any], let ev = o["ev"] as? String else {
                if !line.trimmingCharacters(in: .whitespaces).isEmpty { add(line) }
                continue
            }
            switch ev {
            case "stage":
                stage = "第 \(o["k"] ?? "?")/\(o["n"] ?? "?") 步：\(o["name"] ?? "")"; step = (o["step"] as? String) ?? ""
            case "step":
                step = (o["step"] as? String) ?? (o["msg"] as? String) ?? step
            case "stage_end":
                let ok = (o["ok"] as? Bool) ?? false
                add("\(ok ? "✓" : "✗") \(o["name"] ?? "")  \(o["summary"] ?? "")", red: !ok)
            case "say":
                add((o["msg"] as? String) ?? "")
            case "app_done":
                let rc = (o["rc"] as? Int) ?? -1
                result = rc == 0 ? "完成" : "失败（\(rc)），详见日志"
            default:
                if let s = o["msg"] as? String { add(s) } else if let s = o["step"] as? String { step = s }
            }
        }
    }

    func cleanup() {   // 每个游戏文件夹里的 <title ID>_build 工作文件夹（解包和中间产物，几 GB）
        for g in games {
            for n in (try? fm.contentsOfDirectory(atPath: g.path)) ?? [] where n.hasSuffix("_build") || n.hasSuffix("-work") {
                try? fm.removeItem(at: g.appendingPathComponent(n))
            }
        }
        scan()
    }
}

struct ContentView: View {
    @EnvironmentObject var m: Model
    @State private var confirmClean = false
    let langs = [("", "按游戏自动"), ("zh-Hans", "简体中文"), ("zh-Hant", "繁体中文"), ("ja", "日语"), ("en-US", "英语"), ("ko", "韩语")]

    var body: some View {
        NavigationStack {
            List {
                Section("准备") {
                    Label(m.keysOK ? "已找到 prod.keys" : "缺少 prod.keys：用“文件”App 放进本 App 的文件夹",
                          systemImage: m.keysOK ? "checkmark.circle" : "exclamationmark.triangle").foregroundStyle(m.keysOK ? Color.primary : Color.red)
                    if !m.free.isEmpty { Text("可用空间：\(m.free)（一个游戏大约要 NSP 大小的 3 倍）").font(.footnote) }
                    Picker("游戏语言", selection: $m.lang) { ForEach(langs, id: \.0) { Text($0.1).tag($0.0) } }
                }
                Section {
                    if m.games.isEmpty { Text("还没有游戏。把 NSP 放进本 App 的文件夹（每个游戏一个文件夹，更新和 DLC 放在一起），再下拉刷新。").font(.footnote) }
                    ForEach(m.games, id: \.self) { g in
                        Button { m.start(g) } label: { Label(g.lastPathComponent, systemImage: "gamecontroller") }
                            .disabled(m.running || !m.keysOK)
                    }
                } header: { Text("游戏（点一下开始转换）") }
                if m.running || !m.lines.isEmpty || !m.result.isEmpty {
                    Section("进度") {
                        if m.running { HStack { ProgressView(); Text(m.stage).bold() } } else if !m.result.isEmpty { Text(m.result).bold() }
                        if !m.step.isEmpty && m.running { Text(m.step).font(.caption).foregroundStyle(.secondary) }
                        if m.running { Text("转换期间请留在本 App，切到后台 iOS 会暂停转换。").font(.caption2).foregroundStyle(.secondary) }
                        ForEach(m.lines.suffix(80)) { l in
                            Text(l.text).font(.system(.caption2, design: .monospaced)).foregroundStyle(l.red ? Color.red : Color.primary)
                        }
                    }
                }
                Section("已生成的 IPA（分享给签名工具安装）") {
                    if m.ipas.isEmpty { Text("还没有").font(.footnote) }
                    ForEach(m.ipas, id: \.self) { u in
                        ShareLink(item: u) { Label(u.lastPathComponent, systemImage: "square.and.arrow.up") }
                            .swipeActions { Button("删除", role: .destructive) { try? FileManager.default.removeItem(at: u); m.scan() } }
                    }
                }
                Section {
                    Button("删除工作文件（解包和中间产物）", role: .destructive) { confirmClean = true }.disabled(m.running)
                }
            }
            .navigationTitle("Switch → iPhone")
            .refreshable { m.scan() }
            .confirmationDialog("删除各游戏文件夹里的 _build 工作文件夹？NSP 和已生成的 IPA 不受影响；再次转换同一个游戏会从头解包。", isPresented: $confirmClean, titleVisibility: .visible) {
                Button("删除", role: .destructive) { m.cleanup() }
            }
        }
        .onAppear { m.scan() }
    }
}
