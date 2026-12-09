// Switch 游戏 → iPhone IPA 转换器。
// 用法：用“文件”App 把 prod.keys 和游戏 NSP（每个游戏一个文件夹，更新和 DLC 放在同一个文件夹）放进本 App 的文件夹，点游戏开始转换；
// 生成的 IPA 用“分享”交给自己的签名工具安装。转换要在前台进行（切到后台 iOS 会暂停它），期间屏幕保持常亮。
import SwiftUI
import UIKit
import UniformTypeIdentifiers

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
    // 转换设置（和电脑端 build_ipa_from_nsp.py 的选项对应），记在 UserDefaults
    @Published var lang = UserDefaults.standard.string(forKey: "opt.lang") ?? "" { didSet { save("opt.lang", lang) } }   // 空 = 按游戏自动选
    @Published var launcher = UserDefaults.standard.object(forKey: "opt.launcher") as? Bool ?? true { didSet { save("opt.launcher", launcher) } }   // 打开游戏时先显示启动器设置
    @Published var fps = UserDefaults.standard.string(forKey: "opt.fps") ?? "" { didSet { save("opt.fps", fps) } }       // 不显示启动器时的帧率：空 = 游戏默认
    @Published var opmode = UserDefaults.standard.string(forKey: "opt.opmode") ?? "" { didSet { save("opt.opmode", opmode) } }   // 不显示启动器时的主机模式：空 = 游戏默认
    @Published var showFPS = UserDefaults.standard.object(forKey: "opt.showFPS") as? Bool ?? true { didSet { save("opt.showFPS", showFPS) } }
    @Published var keepExtracted = UserDefaults.standard.object(forKey: "opt.keep") as? Bool ?? true { didSet { save("opt.keep", keepExtracted) } }
    @Published var allowDamaged = UserDefaults.standard.object(forKey: "opt.damaged") as? Bool ?? false { didSet { save("opt.damaged", allowDamaged) } }
    @Published var extraEnv = UserDefaults.standard.string(forKey: "opt.env") ?? "" { didSet { save("opt.env", extraEnv) } }   // 额外的环境开关，一行一个 KEY=VALUE
    private func save(_ k: String, _ v: Any) { UserDefaults.standard.set(v, forKey: k) }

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

    // 写进游戏 IPA 的 dm/env.txt 的开关（游戏启动时读取；启动器里这些项显示但不能改）
    func envLines() -> [String] {
        var e: [String] = []
        if !launcher {
            e.append("DM_LAUNCHER=0")
            if !fps.isEmpty { e.append("DM_FPS_TARGET=\(fps)") }
            if !opmode.isEmpty { e.append("DM_OPMODE=\(opmode)") }
        }
        for raw in extraEnv.split(whereSeparator: \.isNewline) {
            let l = raw.trimmingCharacters(in: .whitespaces)
            if let eq = l.firstIndex(of: "="), eq != l.startIndex, !l.hasPrefix("#") { e.append(l) }
        }
        return e
    }

    func start(_ game: URL, name: String = "", bundleID: String = "", package: String = "") {
        guard !running else { return }
        let out = docs.appendingPathComponent(game.lastPathComponent + ".ipa")
        let log = game.appendingPathComponent("转换日志.txt")
        try? fm.createDirectory(at: support, withIntermediateDirectories: true)
        var args = [showFPS ? "--show-fps" : "--no-show-fps", keepExtracted ? "--keep-extracted" : "--no-keep-extracted"]
        if allowDamaged { args.append("--allow-damaged") }
        let n = name.trimmingCharacters(in: .whitespaces), b = bundleID.trimmingCharacters(in: .whitespaces), p = package.trimmingCharacters(in: .whitespaces)
        if !n.isEmpty { args += ["--app-name", n] }
        if !b.isEmpty { args += ["--bundle-id", b] }
        if !p.isEmpty { args += ["-p", p] }
        let env = envLines(), ef = support.appendingPathComponent("game-env.txt")
        try? fm.removeItem(at: ef)
        if !env.isEmpty {
            guard (try? (env.joined(separator: "\n") + "\n").write(to: ef, atomically: true, encoding: .utf8)) != nil else { result = "无法写入环境开关文件"; return }
            args += ["--env-file", ef.path]
        }
        let job: [String: Any] = ["bundle": Bundle.main.bundlePath, "rt": support.appendingPathComponent("rt").path, "nsp_dir": game.path,
                                  "keys": docs.appendingPathComponent("prod.keys").path, "out": out.path, "lang": lang, "log": log.path, "args": args]
        let jf = support.appendingPathComponent("job.json")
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

    // 不经过“文件”App 的文件夹，直接从任意位置导入（有的签名/安装方式下“文件”App 里看不到本 App 的文件夹）
    @Published var importing = ""
    enum ImportKind { case keys, nsps, folder }
    func importFiles(_ urls: [URL], as kind: ImportKind) {
        guard !urls.isEmpty, importing.isEmpty else { return }
        importing = "正在导入…"
        let docs = self.docs
        DispatchQueue.global(qos: .userInitiated).async {
            let fm = FileManager()
            var errs: [String] = []
            func copy(_ src: URL, _ dst: URL) {
                let ok = src.startAccessingSecurityScopedResource(); defer { if ok { src.stopAccessingSecurityScopedResource() } }
                DispatchQueue.main.async { self.importing = "正在导入：\(src.lastPathComponent)（大文件需要一些时间）" }
                do { if fm.fileExists(atPath: dst.path) { try fm.removeItem(at: dst) }; try fm.copyItem(at: src, to: dst) }
                catch { errs.append("\(src.lastPathComponent)：\(error.localizedDescription)") }
            }
            switch kind {
            case .keys: copy(urls[0], docs.appendingPathComponent("prod.keys"))
            case .folder: for u in urls { copy(u, docs.appendingPathComponent(u.lastPathComponent)) }
            case .nsps:   // 一次选的 NSP（本体、更新、DLC）放进同一个游戏文件夹，以第一个文件命名
                let dir = docs.appendingPathComponent(urls[0].deletingPathExtension().lastPathComponent)
                try? fm.createDirectory(at: dir, withIntermediateDirectories: true)
                for u in urls { copy(u, dir.appendingPathComponent(u.lastPathComponent)) }
            }
            DispatchQueue.main.async {
                self.importing = ""
                self.result = errs.isEmpty ? "导入完成" : "导入失败：" + errs.joined(separator: "；")
                self.scan()
            }
        }
    }

    func openInFiles() {   // “文件”App 直接打开本 App 的文件夹
        if let u = URL(string: "shareddocuments://" + docs.path.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed)!) { UIApplication.shared.open(u) }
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
    @State private var picked: URL?
    @State private var importKind: Model.ImportKind = .nsps
    @State private var showImporter = false

    var body: some View {
        NavigationStack {
            List {
                Section("准备") {
                    Label(m.keysOK ? "已找到 prod.keys" : "缺少 prod.keys：点下面的“导入 prod.keys”",
                          systemImage: m.keysOK ? "checkmark.circle" : "exclamationmark.triangle").foregroundStyle(m.keysOK ? Color.primary : Color.red)
                    if !m.free.isEmpty { Text("可用空间：\(m.free)（一个游戏大约要 NSP 大小的 3 倍）").font(.footnote) }
                    Button { importKind = .keys; showImporter = true } label: { Label("导入 prod.keys", systemImage: "key") }
                    Button { importKind = .nsps; showImporter = true } label: { Label("导入一个游戏的 NSP（本体、更新、DLC 一起选）", systemImage: "square.and.arrow.down") }
                    Button { importKind = .folder; showImporter = true } label: { Label("导入游戏文件夹", systemImage: "folder.badge.plus") }
                    Button { m.openInFiles() } label: { Label("在“文件”App 中打开本 App 的文件夹", systemImage: "folder") }
                    if !m.importing.isEmpty { HStack { ProgressView(); Text(m.importing).font(.footnote) } }
                    Text("本 App 的文件夹：\(m.docs.path)").font(.caption2).foregroundStyle(.secondary).textSelection(.enabled)
                }
                Section {
                    NavigationLink { SettingsView().environmentObject(m) } label: {
                        HStack {
                            Label("转换设置", systemImage: "gearshape")
                            Spacer()
                            Text(m.launcher ? "先进启动器" : "直接进游戏").font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                }
                Section {
                    if m.games.isEmpty { Text("还没有游戏。把 NSP 放进本 App 的文件夹（每个游戏一个文件夹，更新和 DLC 放在一起），再下拉刷新。").font(.footnote) }
                    ForEach(m.games, id: \.self) { g in
                        Button { picked = g } label: { Label(g.lastPathComponent, systemImage: "gamecontroller") }
                            .disabled(m.running || !m.keysOK || !m.importing.isEmpty)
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
        .sheet(item: $picked) { g in StartView(game: g).environmentObject(m) }
        .fileImporter(isPresented: $showImporter, allowedContentTypes: importKind == .folder ? [.folder] : [.item],
                      allowsMultipleSelection: importKind != .keys) { r in
            if case .success(let urls) = r { m.importFiles(urls, as: importKind) } else if case .failure(let e) = r { m.result = "无法打开：\(e.localizedDescription)" }
        }
    }
}

extension URL: @retroactive Identifiable { public var id: String { absoluteString } }

let gameLanguages = [("", "自动（英语，游戏没有英语时用它的第一种语言）"), ("zh-Hans", "简体中文"), ("zh-Hant", "繁体中文"), ("ja", "日语"), ("ko", "韩语"),
                     ("en-US", "英语（美国）"), ("en-GB", "英语（英国）"), ("fr", "法语"), ("fr-CA", "法语（加拿大）"), ("de", "德语"), ("it", "意大利语"),
                     ("es", "西班牙语"), ("es-419", "西班牙语（拉丁美洲）"), ("nl", "荷兰语"), ("pt", "葡萄牙语"), ("pt-BR", "葡萄牙语（巴西）"), ("ru", "俄语")]

// 全局转换设置：对应电脑端脚本的 LANGUAGE、SHOW_FPS、KEEP_EXTRACTED、--allow-damaged、DM_ENV_FILE，另加“打开游戏时是否先显示启动器”
struct SettingsView: View {
    @EnvironmentObject var m: Model
    var body: some View {
        Form {
            Section {
                Picker("打开游戏时", selection: $m.launcher) {
                    Text("先进启动器设置").tag(true)
                    Text("直接进游戏").tag(false)
                }
                if !m.launcher {
                    Picker("帧率", selection: $m.fps) { Text("游戏默认").tag(""); Text("30 fps").tag("30"); Text("60 fps").tag("60") }
                    Picker("主机模式", selection: $m.opmode) { Text("游戏默认").tag(""); Text("底座（TV）").tag("1"); Text("掌机").tag("0") }
                }
            } header: { Text("启动") } footer: {
                Text(m.launcher ? "游戏打开时先显示设置页（帧率、画面比例、主机模式、语言、震动等），点开始再进游戏；选择会被记住。"
                                : "游戏打开后直接开始，不显示设置页。以后想要回设置页：在“文件”App 里该游戏 App 的文件夹放一个 env.txt，写一行 DM_LAUNCHER=1。")
            }
            Section("游戏") {
                Picker("游戏语言", selection: $m.lang) { ForEach(gameLanguages, id: \.0) { Text($0.1).tag($0.0) } }
                Toggle("显示帧率（左上角）", isOn: $m.showFPS)
            }
            Section {
                Toggle("保留解包文件", isOn: $m.keepExtracted)
                Toggle("允许损坏的 NSP", isOn: $m.allowDamaged)
            } header: { Text("转换") } footer: {
                Text("保留解包文件：下次转换同一游戏更快，但占用和游戏一样大的空间。允许损坏的 NSP：校验失败的文件照原样写入并继续，游戏可能出错。")
            }
            Section {
                TextEditor(text: $m.extraEnv).font(.system(.footnote, design: .monospaced)).frame(minHeight: 90)
                    .autocorrectionDisabled().textInputAutocapitalization(.never)
            } header: { Text("额外环境开关（高级）") } footer: {
                Text("一行一个 KEY=VALUE，# 开头为注释，写进游戏 IPA 的 dm/env.txt（同电脑端的 --env-file）。不清楚用途请留空。")
            }
            Section("将写入游戏的开关") {
                let e = m.envLines()
                Text(e.isEmpty ? "（无）" : e.joined(separator: "\n")).font(.system(.caption, design: .monospaced))
            }
        }
        .navigationTitle("转换设置")
    }
}

// 点游戏后：本次转换的选项（对应 --app-name、--bundle-id、-p），然后开始
struct StartView: View {
    @EnvironmentObject var m: Model
    @Environment(\.dismiss) private var dismiss
    let game: URL
    @State private var name = ""
    @State private var bundleID = ""
    @State private var package = ""
    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("留空 = 游戏自己的名字", text: $name)
                } header: { Text("主屏幕上的名字") }
                Section {
                    TextField("留空 = org.nxnative.<游戏 ID>", text: $bundleID).autocorrectionDisabled().textInputAutocapitalization(.never)
                } header: { Text("Bundle ID") } footer: { Text("同一个游戏用同一个 ID 才能覆盖安装、保留存档。") }
                Section {
                    TextField("留空 = 文件夹里最新的版本，例如 v327680、v0", text: $package).autocorrectionDisabled().textInputAutocapitalization(.never)
                } header: { Text("打包的版本") }
                Section("当前设置") {
                    Text("打开游戏时：\(m.launcher ? "先进启动器设置" : "直接进游戏")")
                    Text("语言：\(gameLanguages.first { $0.0 == m.lang }?.1 ?? m.lang)")
                    Text("显示帧率：\(m.showFPS ? "开" : "关")；保留解包文件：\(m.keepExtracted ? "开" : "关")")
                }.font(.footnote)
            }
            .navigationTitle(game.lastPathComponent)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("开始转换") { m.start(game, name: name, bundleID: bundleID, package: package); dismiss() }.disabled(m.running || !m.keysOK)
                }
            }
        }
    }
}
