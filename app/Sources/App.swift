// Switch 游戏 → iPhone IPA 转换器。界面和选项照 Windows 版「Switch 移植工具」的「移植」页：游戏、iOS · IPA、通用与步骤。
// 用法：点「打开本 App 的文件夹」，放 prod.keys 和游戏 NSP（每个游戏一个文件夹，更新和 DLC 放在同一个文件夹），回来点游戏开始；
// 生成的 IPA 用「分享」交给签名工具（例如万能签）安装。转换要在前台进行（切到后台 iOS 会暂停它），期间屏幕保持常亮。
import SwiftUI
import UIKit

@main
struct ConverterApp: App {
    @StateObject private var m = Model()
    var body: some Scene { WindowGroup { ContentView().environmentObject(m) } }
}

struct LogLine: Identifiable { let id: Int; let text: String; let red: Bool }

// 选项都记在 UserDefaults，下次打开还是上次的选择（同电脑端的 config.json）
@propertyWrapper struct Saved<T> {
    let key: String; let initial: T
    init(wrappedValue: T, _ key: String) { self.key = "opt2." + key; initial = wrappedValue }
    var wrappedValue: T {
        get { UserDefaults.standard.object(forKey: key) as? T ?? initial }
        nonmutating set { UserDefaults.standard.set(newValue, forKey: key) }
    }
}

final class Model: ObservableObject {
    @Published var games: [URL] = []
    @Published var ipas: [URL] = []
    @Published var keysOK = false
    @Published var keysFile: URL?          // 找到的密钥文件（不一定叫 prod.keys）
    @Published var keysNote = ""           // 没找到时，文件夹里有什么（帮助排查）
    @Published var free = ""
    @Published var running = false
    @Published var current: URL?           // 正在转换的游戏
    @Published var queue: [QueuedJob] = [] // 排队等着转换的游戏（同电脑版的转换队列：一个做完自动做下一个）
    @Published var history: [String] = []  // 这一轮排队里做完的游戏和结果
    @Published var stage = ""
    @Published var step = ""
    @Published var lines: [LogLine] = []
    @Published var result = ""
    @Published var shareIPA: URL?

    // iOS · IPA
    @Published var ipaDirect: Bool { didSet { s_ipaDirect = ipaDirect } }        // 打开 App 直接进游戏（DM_LAUNCHER=0）
    @Published var showFPS: Bool { didSet { s_showFPS = showFPS } }
    @Published var openShare: Bool { didSet { s_openShare = openShare } }        // 做完打开分享（交给签名工具）
    @Published var romfs: String { didSet { s_romfs = romfs } }                   // separate 外置 / bundle 打进 IPA（--romfs）
    @Published var menuOn: Bool { didSet { s_menuOn = menuOn } }                  // 游戏内菜单按钮（关 = DM_MENU_BUTTON=off）
    @Published var menuButton: String { didSet { s_menuButton = menuButton } }    // normal / dim / fade
    @Published var menuLang: String { didSet { s_menuLang = menuLang } }          // 菜单语言：auto / zh / en / … / off
    @Published var bcCPU: Bool { didSet { s_bcCPU = bcCPU } }                     // DM_TEX_BC_CPU=1
    @Published var motion: Bool { didSet { s_motion = motion } }                  // --motion / --no-motion
    @Published var shaderFiles: Bool { didSet { s_shaderFiles = shaderFiles } }   // --shader-files
    @Published var cheats: Bool { didSet { s_cheats = cheats } }                  // --fetch-cheats
    // 做出来的游戏的默认设定（启动器和游戏内菜单里还能改）
    @Published var rotation: String { didSet { s_rotation = rotation } }          // DM_ROTATION：auto 跟着转 / landscape 锁横屏 / portrait 锁竖屏
    @Published var portraitFull: Bool { didSet { s_portraitFull = portraitFull } } // 竖屏时画面顶到最上面（DM_SCREEN_ASPECT=portrait-full）
    @Published var lanPlay: Bool { didSet { s_lanPlay = lanPlay } }               // 局域网联机（DM_NETWORK=lan）；关 = 离线
    // 通用与步骤
    @Published var lang: String { didSet { s_lang = lang } }
    @Published var langFallback: Bool { didSet { s_langFallback = langFallback } }
    @Published var allowDamaged: Bool { didSet { s_allowDamaged = allowDamaged } }
    @Published var makeFolder: Bool { didSet { s_makeFolder = makeFolder } }
    @Published var copyIcon: Bool { didSet { s_copyIcon = copyIcon } }
    @Published var renameFolder: Bool { didSet { s_renameFolder = renameFolder } }
    @Published var saveLog: Bool { didSet { s_saveLog = saveLog } }
    @Published var outInGame: Bool { didSet { s_outInGame = outInGame } }       // 保存位置：游戏文件夹里 / App 文件夹最上层
    // 高级（电脑端没有界面，脚本本身有的选项）
    @Published var keepExtracted: Bool { didSet { s_keep = keepExtracted } }
    @Published var extraEnv: String { didSet { s_env = extraEnv } }
    @Published var quickStart: Bool { didSet { s_quick = quickStart } }       // 点游戏直接开始，用记住的选项，不再弹出确认页
    // 屏幕按键（触控）的默认显示：写进游戏的 dm/env.txt 的 DM_TOUCH_HIDE（spt-ios 的引擎补丁；游戏内菜单 → 触控按键 里还能改，关了菜单按钮也生效）
    @Published var touchLStick: Bool { didSet { s_touchLStick = touchLStick } }
    @Published var touchDpad: Bool { didSet { s_touchDpad = touchDpad } }
    @Published var touchRStick: Bool { didSet { s_touchRStick = touchRStick } }
    @Published var touchL3R3: Bool { didSet { s_touchL3R3 = touchL3R3 } }

    @Saved("ipaDirect") private var s_ipaDirect = false
    @Saved("showFPS") private var s_showFPS = true
    @Saved("openShare") private var s_openShare = true
    @Saved("romfs") private var s_romfs = "separate"
    @Saved("menuOn") private var s_menuOn = true
    @Saved("menuButton") private var s_menuButton = "normal"
    @Saved("menuLang") private var s_menuLang = "auto"
    @Saved("bcCPU") private var s_bcCPU = true
    @Saved("motion") private var s_motion = true
    @Saved("shaderFiles") private var s_shaderFiles = false
    @Saved("cheats") private var s_cheats = false
    @Saved("rotation") private var s_rotation = "auto"
    @Saved("portraitFull") private var s_portraitFull = false
    @Saved("lanPlay") private var s_lanPlay = false
    @Saved("lang") private var s_lang = "zh-Hans"
    @Saved("langFallback") private var s_langFallback = true
    @Saved("allowDamaged") private var s_allowDamaged = false
    @Saved("makeFolder") private var s_makeFolder = true
    @Saved("copyIcon") private var s_copyIcon = true
    @Saved("renameFolder") private var s_renameFolder = true
    @Saved("saveLog") private var s_saveLog = true
    @Saved("outInGame") private var s_outInGame = false
    @Saved("keep") private var s_keep = true
    @Saved("env") private var s_env = ""
    @Saved("quick") private var s_quick = false
    @Saved("touchLStick") private var s_touchLStick = true
    @Saved("touchDpad") private var s_touchDpad = true
    @Saved("touchRStick") private var s_touchRStick = true
    @Saved("touchL3R3") private var s_touchL3R3 = true

    let fm = FileManager.default
    var docs: URL { fm.urls(for: .documentDirectory, in: .userDomainMask)[0] }
    var support: URL { fm.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0] }
    private var timer: Timer?
    private var logURL: URL?
    private var logPos: UInt64 = 0
    private var partial = Data()
    private var nLines = 0

    init() {
        ipaDirect = false; showFPS = true; openShare = true; lang = "zh-Hans"; langFallback = true; allowDamaged = false
        makeFolder = true; copyIcon = true; renameFolder = true; saveLog = true; outInGame = false; keepExtracted = true; extraEnv = ""; quickStart = false
        romfs = "separate"; menuOn = true; menuButton = "normal"; menuLang = "auto"; bcCPU = true; motion = true; shaderFiles = false; cheats = false
        rotation = "auto"; portraitFull = false; lanPlay = false
        touchLStick = true; touchDpad = true; touchRStick = true; touchL3R3 = true
        touchLStick = s_touchLStick; touchDpad = s_touchDpad; touchRStick = s_touchRStick; touchL3R3 = s_touchL3R3
        ipaDirect = s_ipaDirect; showFPS = s_showFPS; openShare = s_openShare; lang = s_lang; langFallback = s_langFallback; allowDamaged = s_allowDamaged
        makeFolder = s_makeFolder; copyIcon = s_copyIcon; renameFolder = s_renameFolder; saveLog = s_saveLog; outInGame = s_outInGame
        keepExtracted = s_keep; extraEnv = s_env; quickStart = s_quick
        romfs = s_romfs; menuOn = s_menuOn; menuButton = s_menuButton; menuLang = s_menuLang; bcCPU = s_bcCPU; motion = s_motion; shaderFiles = s_shaderFiles; cheats = s_cheats
        rotation = s_rotation; portraitFull = s_portraitFull; lanPlay = s_lanPlay
        if !gameLanguages.contains(where: { $0.0 == lang }) { lang = "zh-Hans" }
        ensureDocs(); scan()
    }

    // “文件”App 不显示空的 Documents，所以首次启动时放一份说明，让“Switch 转换”文件夹出现
    func ensureDocs() {
        try? fm.createDirectory(at: docs, withIntermediateDirectories: true)
        let readme = docs.appendingPathComponent("使用说明.txt")
        let text = """
        把 prod.keys 放在这个文件夹（和本说明同一层）。
        每个游戏建一个文件夹，把 NSP（本体、更新、DLC）放进去；直接放在这里的单个 NSP 会自动移进新建的文件夹。
        回到“Switch 转换”App，下拉刷新，点游戏开始转换。转换日志在游戏文件夹里的“打包日志.txt”。

        """
        // 旧版本写的说明（日志文件名不对）也换成新的
        if (try? String(contentsOf: readme, encoding: .utf8)) != text { try? text.write(to: readme, atomically: true, encoding: .utf8) }
    }

    func isDir(_ u: URL) -> Bool { (try? u.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) ?? false }
    func list(_ u: URL) -> [URL] { (try? fm.contentsOfDirectory(at: u, includingPropertiesForKeys: [.isDirectoryKey, .fileSizeKey])) ?? [] }

    func scan() {
        // 单个游戏文件：新建文件夹并移进去（文件夹名：文件名里的游戏 ID，没有就用文件名；做完后可再改成游戏名）
        if makeFolder {
            for u in list(docs) where gameExts.contains(u.pathExtension.lowercased()) {
                let base = u.deletingPathExtension().lastPathComponent
                let d = docs.appendingPathComponent(String((titleIDs(in: base).first ?? base).prefix(60)))
                try? fm.createDirectory(at: d, withIntermediateDirectories: true)
                try? fm.moveItem(at: u, to: d.appendingPathComponent(u.lastPathComponent))
            }
        }
        let all = list(docs)
        games = all.filter { isDir($0) && list($0).contains { gameExts.contains($0.pathExtension.lowercased()) } }
            .sorted { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending }
        ipas = (all + games.flatMap { list($0) }).filter { $0.pathExtension.lowercased() == "ipa" }
            .sorted { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending }
        findKeys(all)
        free = freeSpace().map { ByteCountFormatter.string(fromByteCount: $0, countStyle: .file) } ?? ""
    }

    // 密钥：最上层的 prod.keys；没有就认名字里带 .keys 的文件（例如「23.0.0 prod.keys」「prod.keys.txt」「PROD.KEYS」），再找游戏文件夹里
    func findKeys(_ top: [URL]) {
        func isKeys(_ u: URL) -> Bool {
            let n = u.lastPathComponent.lowercased()
            return !isDir(u) && (n.hasSuffix(".keys") || n.hasSuffix(".keys.txt") || n == "prod.keys") && !n.contains("title")
        }
        func rank(_ u: URL) -> Int { let n = u.lastPathComponent.lowercased(); return n == "prod.keys" ? 0 : n.contains("prod") ? 1 : 2 }
        var found = top.filter(isKeys).sorted { rank($0) < rank($1) }.first
        if found == nil { found = games.flatMap { list($0) }.filter(isKeys).sorted { rank($0) < rank($1) }.first }
        // iCloud 里还没下载的文件是 .xxx.icloud 占位
        let cloud = top.first { $0.lastPathComponent.lowercased().contains("keys") && $0.pathExtension == "icloud" }
        keysFile = found; keysOK = found != nil
        if found != nil { keysNote = "" }
        else if cloud != nil { keysNote = "密钥还在 iCloud 里没下载到手机：在“文件”App 里点一下它，等下载完再回来" }
        else {
            let names = top.map(\.lastPathComponent).filter { $0 != "使用说明.txt" && !games.map(\.lastPathComponent).contains($0) }
            keysNote = names.isEmpty ? "文件夹里没有其他文件" : "文件夹里有：" + names.prefix(8).joined(separator: "、")
        }
    }

    func freeSpace() -> Int64? { try? docs.resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey]).volumeAvailableCapacityForImportantUsage }

    // 写进游戏 IPA 的 dm/env.txt 的开关（游戏启动时读取）
    func envLines() -> [String] {
        var e: [String] = []
        // 和电脑端 ipa_env_text 一样：菜单文字（NX2Apple 的 l10n.ios_env_file_text，含 BC 那一行），再菜单按钮、启动器
        let ml = effectiveMenuLang()
        if ml != "off", let t = menuText[ml] {
            if bcCPU { e.append("DM_TEX_BC_CPU=1") }
            e += t.split(separator: "\n").map(String.init).filter { !$0.isEmpty }
        } else if bcCPU { e.append("DM_TEX_BC_CPU=1") }
        if !menuOn { e.append("DM_MENU_BUTTON=off") } else if menuButton != "normal" { e.append("DM_MENU_BUTTON=\(menuButton)") }
        if ipaDirect { e.append("DM_LAUNCHER=0") }
        let hide = [(touchLStick, "lstick"), (touchDpad, "dpad"), (touchRStick, "rstick"), (touchL3R3, "l3r3")].filter { !$0.0 }.map { $0.1 }
        if !hide.isEmpty { e.append("DM_TOUCH_HIDE=" + hide.joined(separator: ",")) }
        for raw in extraEnv.split(whereSeparator: \.isNewline) {
            let l = raw.trimmingCharacters(in: .whitespaces)
            if let eq = l.firstIndex(of: "="), eq != l.startIndex, !l.hasPrefix("#") { e.append(l) }
        }
        return e
    }

    // 游戏启动器里这几行的默认值（nxios.pack 改 launcher.json 的 default，不锁定）
    func launcherDefaults() -> [String: String] {
        var d = ["DM_ROTATION": rotation, "DM_NETWORK": lanPlay ? "lan" : "off"]
        if portraitFull { d["DM_SCREEN_ASPECT"] = "portrait-full" }
        return d
    }

    func effectiveMenuLang() -> String {   // 电脑端 menu_lang：auto = 跟着游戏语言
        if menuLang != "auto" { return menuLang }
        let g = lang.lowercased()
        if g == "pt-br" { return "pt-br" }
        return ["zh", "ja", "ko", "de", "fr", "es", "it", "sv"].first { g.hasPrefix($0) } ?? "en"
    }
    // 菜单文字：nxios/menu_l10n.json（从 NX2Apple 的 l10n.ios_env_file_text 生成）
    lazy var menuText: [String: String] = {
        let u = URL(fileURLWithPath: Bundle.main.bundlePath).appendingPathComponent("pyios/nxios/menu_l10n.json")
        guard let d = try? Data(contentsOf: u), let o = try? JSONSerialization.jsonObject(with: d) as? [String: String] else { return [:] }
        return o
    }()

    // 每个游戏自己的选项（应用名、Bundle ID、打包的版本）：按游戏 ID 记住（文件夹改名后也认得），认不出 ID 时按文件夹名
    struct GameOpts: Codable { var name = ""; var bundleID = ""; var package = "" }
    func gameKey(_ game: URL) -> String { "game." + (describe(game).tid ?? game.lastPathComponent) }
    func gameOpts(_ game: URL) -> GameOpts {
        guard let d = UserDefaults.standard.data(forKey: gameKey(game)), let o = try? JSONDecoder().decode(GameOpts.self, from: d) else { return GameOpts() }
        return o
    }
    func saveGameOpts(_ game: URL, _ o: GameOpts) {
        if let d = try? JSONEncoder().encode(o) { UserDefaults.standard.set(d, forKey: gameKey(game)) }
    }
    func startRemembered(_ game: URL) { let o = gameOpts(game); start(game, name: o.name, bundleID: o.bundleID, package: o.package) }

    // 排队：转换中再点别的游戏就排到后面，做完一个自动做下一个（引擎一次只能转一个游戏：它的设置是整个程序共用的）
    func isQueued(_ game: URL) -> Bool { queue.contains { $0.game == game } }
    var touchSummary: String {
        let off: [String] = [(touchLStick, "左摇杆"), (touchDpad, "十字键"), (touchRStick, "右摇杆"), (touchL3R3, "L3/R3")].filter { !$0.0 }.map { "不要" + $0.1 }
        return off.isEmpty ? "全部显示" : off.joined(separator: "、")
    }
    func dequeue(_ game: URL) { queue.removeAll { $0.game == game } }
    private func next() {
        guard !running, !queue.isEmpty else { return }
        let j = queue.removeFirst()
        guard fm.fileExists(atPath: j.game.path) else { history.append("✗ \(j.game.lastPathComponent)：文件夹不在了，跳过"); next(); return }
        start(j.game, name: j.name, bundleID: j.bundleID, package: j.package)
    }

    // 网盘的入口和网盘的游戏：文件夹里的 网盘.nsp 是 nxios/pan.py 写的记录（JSON），不是游戏
    func panKind(_ game: URL) -> String? {
        let m = game.appendingPathComponent("网盘.nsp")
        guard let size = (try? m.resourceValues(forKeys: [.fileSizeKey]))?.fileSize, size < 1 << 20,
              let d = try? Data(contentsOf: m), let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { return nil }
        return o["minatool_pan"] as? String
    }

    func outURL(_ game: URL) -> URL {
        (outInGame ? game : docs).appendingPathComponent(game.lastPathComponent + ".ipa")
    }

    func start(_ game: URL, name: String = "", bundleID: String = "", package: String = "") {
        if running {
            if current != game && !isQueued(game) { queue.append(QueuedJob(game: game, name: name, bundleID: bundleID, package: package)) }
            return
        }
        if queue.isEmpty { history = [] }
        let out = outURL(game)
        let log = game.appendingPathComponent("打包日志.txt")
        try? fm.createDirectory(at: support, withIntermediateDirectories: true)
        // 外置游戏数据要留着解包出来的 RomFS.img（它就是要拷进游戏 App 的 romfs.img）
        var args = [showFPS ? "--show-fps" : "--no-show-fps", (keepExtracted || romfs == "separate") ? "--keep-extracted" : "--no-keep-extracted",
                    "--romfs", romfs, motion ? "--motion" : "--no-motion"]
        if shaderFiles { args.append("--shader-files") }
        if cheats { args.append("--fetch-cheats") }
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
        let rf = support.appendingPathComponent("result.json")
        try? fm.removeItem(at: rf)
        let job: [String: Any] = ["bundle": Bundle.main.bundlePath, "rt": support.appendingPathComponent("rt").path, "nsp_dir": game.path,
                                  "keys": (keysFile ?? docs.appendingPathComponent("prod.keys")).path, "out": out.path, "lang": lang, "log": log.path, "args": args,
                                  "lang_fallback": langFallback, "result": rf.path, "defaults": launcherDefaults()]
        let jf = support.appendingPathComponent("job.json")
        guard let data = try? JSONSerialization.data(withJSONObject: job), (try? data.write(to: jf)) != nil else { result = "无法写入任务文件"; return }
        try? fm.removeItem(at: log); fm.createFile(atPath: log.path, contents: nil); try? fm.removeItem(atPath: jf.path + ".err")
        running = true; current = game; stage = "启动 Python…"; step = ""; lines = []; nLines = 0; result = ""
        logURL = log; logPos = 0; partial = Data()
        UIApplication.shared.isIdleTimerDisabled = true
        timer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in self?.tail() }
        nxr_run(Bundle.main.bundlePath, jf.path) { [weak self] rc, err in
            guard let self else { return }
            self.tail(); self.timer?.invalidate(); self.timer = nil
            self.running = false; self.current = nil
            if let err {
                let ls = err.split(separator: "\n").map(String.init)
                self.result = "Python 出错：\(ls.first ?? err)（完整错误在打包日志.txt）"
                for l in ls { self.add(l, red: true) }
                if let h = try? FileHandle(forWritingTo: log) { h.seekToEndOfFile(); h.write(("\n" + err + "\n").data(using: .utf8)!); try? h.close() }
            }
            else if self.result.isEmpty {
                if rc == 0 { self.result = "转换脚本已结束" }
                else if let e = try? String(contentsOfFile: jf.path + ".err", encoding: .utf8), !e.isEmpty {
                    let last = e.split(separator: "\n").last.map(String.init) ?? e
                    self.result = "转换脚本出错：\(last)（完整错误在打包日志.txt）"
                    for l in e.split(separator: "\n") { self.add(String(l)) }
                } else { self.result = "转换脚本出错（\(rc)），详见日志" }
            }
            if err == nil && rc == 0 && self.fm.fileExists(atPath: out.path) { self.finish(game: game, ipa: out, log: log, resultFile: rf) }
            else if !self.saveLog && err == nil && rc == 0 { try? self.fm.removeItem(at: log) }
            let ok = err == nil && rc == 0
            self.history.append("\(ok ? "✓" : "✗") \(game.lastPathComponent)：\(self.result.isEmpty ? (ok ? "完成" : "失败") : self.result)")
            self.scan()
            if self.queue.isEmpty { UIApplication.shared.isIdleTimerDisabled = false } else { self.next() }
        }
    }

    // 收尾：放游戏图标、文件夹改成游戏名、日志、打开分享（同电脑端的「收尾」）
    private func finish(game: URL, ipa: URL, log: URL, resultFile: URL) {
        var name = "", icon = "", romfsImg = ""
        if let d = try? Data(contentsOf: resultFile), let o = try? JSONSerialization.jsonObject(with: d) as? [String: String] { name = o["name"] ?? ""; icon = o["icon"] ?? ""; romfsImg = o["romfs"] ?? "" }
        let gamePath = game.standardizedFileURL.path
        var folder = game, ipa = ipa
        if copyIcon, !icon.isEmpty {
            let dst = folder.appendingPathComponent("icon.jpg"); try? fm.removeItem(at: dst); try? fm.copyItem(atPath: icon, toPath: dst.path)
        }
        if !saveLog { try? fm.removeItem(at: log) }
        let clean = cleanName(name)
        if renameFolder, let clean, clean != folder.lastPathComponent {
            let nd = docs.appendingPathComponent(clean)
            if !fm.fileExists(atPath: nd.path), (try? fm.moveItem(at: folder, to: nd)) != nil {
                add("文件夹改成游戏名：\(clean)")
                if ipa.deletingLastPathComponent().standardizedFileURL == folder.standardizedFileURL { ipa = nd.appendingPathComponent(ipa.lastPathComponent) }
                folder = nd
            } else { add("没有改文件夹名：已经有一个叫「\(clean)」的文件夹") }
        }
        if renameFolder, let clean {
            let ni = ipa.deletingLastPathComponent().appendingPathComponent(clean + ".ipa")
            if ni != ipa, !fm.fileExists(atPath: ni.path), (try? fm.moveItem(at: ipa, to: ni)) != nil { ipa = ni }
        }
        // 外置游戏数据：和电脑端一样，在 IPA 旁边建「<名字>-romfs」，里面硬链接 romfs.img（不占空间）
        if romfs == "separate", !romfsImg.isEmpty {
            var src = romfsImg
            if src.hasPrefix(gamePath + "/") { src = folder.path + String(src.dropFirst(gamePath.count)) }   // 文件夹改过名
            let rd = ipa.deletingLastPathComponent().appendingPathComponent(ipa.deletingPathExtension().lastPathComponent + "-romfs")
            let dst = rd.appendingPathComponent("romfs.img")
            try? fm.createDirectory(at: rd, withIntermediateDirectories: true); try? fm.removeItem(at: dst)
            if (try? fm.linkItem(atPath: src, toPath: dst.path)) != nil || (try? fm.copyItem(atPath: src, toPath: dst.path)) != nil {
                add("外置数据：\(rd.lastPathComponent)/romfs.img —— 装好游戏后，用“文件”把它拷进该游戏 App 的文件夹（和 env.txt 同一层）")
            } else { add("没能放出 romfs.img：\(src)", red: true) }
        }
        result = "完成：\(ipa.lastPathComponent)"
        if openShare && queue.isEmpty { shareIPA = ipa }   // 排队时不一个个弹分享：做好的 IPA 都在下面的列表里
    }

    func add(_ s: String, red: Bool = false) {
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
                if rc == 0 { result = "完成" }
                else if let why = o["why"] as? String, !why.isEmpty { result = "失败：\(why)" + (why == "缺游戏本体" ? "" : "（不是缺本体）") + "，详细见日志最后一行" }
                else { result = "失败（\(rc)），原因见日志" + (lines.contains { $0.text.contains("Hash") || $0.text.contains("damaged") } ? "；文件有损坏时可打开「允许损坏文件」" : "") }
            default:
                if let s = o["msg"] as? String { add(s) } else if let s = o["step"] as? String { step = s }
            }
        }
    }

    func openInFiles() {   // “文件”App 直接打开本 App 的文件夹
        ensureDocs()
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

    // ---- 游戏信息（同电脑端选好游戏后显示的：位置、游戏、游戏 ID、平台、文件、空间、配置）
    struct Info { var tid: String?; var name: String?; var files: [String]; var size: Int64; var profile: Bool }
    func describe(_ game: URL) -> Info {
        let fs = list(game).filter { gameExts.contains($0.pathExtension.lowercased()) }
        let size = fs.reduce(Int64(0)) { $0 + Int64((try? $1.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0) }
        var tid: String? = list(game).map(\.lastPathComponent).first { $0.hasSuffix("_build") && titleIDs(in: String($0.prefix(16))).first?.count == 16 }.map { String($0.prefix(16)).uppercased() }
        if tid == nil {
            let ids = Set(fs.flatMap { titleIDs(in: $0.lastPathComponent) }).sorted()
            tid = ids.first { $0.hasSuffix("000") } ?? ids.first
        }
        var name: String?, profile = false
        if let tid {
            let g = Bundle.main.bundleURL.appendingPathComponent("rt/s2/nxnative/dm/games/\(tid)/game.tsv")
            if let t = try? String(contentsOf: g, encoding: .utf8) {
                profile = true
                name = t.split(separator: "\n").first { $0.hasPrefix("name\t") }.map { String($0.dropFirst(5)).trimmingCharacters(in: .whitespaces) }
            }
        }
        return Info(tid: tid, name: name, files: fs.map(\.lastPathComponent).sorted(), size: size, profile: profile)
    }
}

let gameExts: Set<String> = ["nsp", "nsz", "xci", "xcz", "nup"]   // NX2Apple 引擎认的游戏文件（NUP：Switch 2 的整合包）

struct QueuedJob: Equatable { let game: URL; let name: String; let bundleID: String; let package: String }

func titleIDs(in s: String) -> [String] {
    let re = try! NSRegularExpression(pattern: "(?<![0-9A-Fa-f])(0[14][0-9A-Fa-f]{14})(?![0-9A-Fa-f])")
    return re.matches(in: s, range: NSRange(s.startIndex..., in: s)).compactMap { Range($0.range(at: 1), in: s).map { s[$0].uppercased() } }
}

func cleanName(_ s: String) -> String? {   // 同电脑端 clean_name：去掉不能做文件名的字符和末尾的 _v1.2.3
    var t = String(s.map { "<>:\"/\\|?*".contains($0) || $0.asciiValue.map { $0 < 32 } == true ? "_" : $0 }).trimmingCharacters(in: CharacterSet(charactersIn: " ."))
    if let r = t.range(of: #"_v\d+(\.\d+)*$"#, options: .regularExpression) { t.removeSubrange(r) }
    return t.isEmpty ? nil : t
}

// 电脑端的语言列表（core.LANGS）
// 游戏内菜单语言（电脑端 MENU_LANGS，NX2Apple 的 10 种）
let menuLanguages = [("auto", "跟随游戏语言"), ("zh", "简体中文"), ("en", "English"), ("ja", "日本語"), ("ko", "한국어"), ("de", "Deutsch"),
                     ("fr", "Français"), ("es", "Español"), ("it", "Italiano"), ("sv", "Svenska"), ("pt-br", "Português (Brasil)"), ("off", "不设置（引擎默认英文）")]
let gameLanguages = [("zh-Hans", "简体中文"), ("zh-Hant", "繁體中文"), ("ja", "日本語"), ("en-US", "English (US)"), ("en-GB", "English (UK)"),
                     ("ko", "한국어"), ("fr", "Français"), ("de", "Deutsch"), ("es", "Español"), ("it", "Italiano")]

struct ContentView: View {
    @EnvironmentObject var m: Model
    @Environment(\.scenePhase) private var phase
    @State private var confirmClean = false
    @State private var picked: URL?

    var body: some View {
        NavigationStack {
            List {
                Section {
                    if !m.keysOK {
                        Label("缺少 prod.keys：点下面的按钮打开本 App 的文件夹，放在最上层（和“使用说明.txt”同一层）",
                              systemImage: "exclamationmark.triangle").foregroundStyle(Color.red)
                        if !m.keysNote.isEmpty { Text(m.keysNote).font(.caption).foregroundStyle(.secondary) }
                    }
                    Button { m.openInFiles() } label: { Label("打开本 App 的文件夹", systemImage: "folder") }
                    if m.games.isEmpty { Text("还没有游戏。把游戏文件（nsp / nsz / xci / xcz / nup）放进本 App 的文件夹（每个游戏一个文件夹，更新和 DLC 放在一起），再下拉刷新。").font(.footnote) }
                    ForEach(m.games, id: \.self) { g in
                        let pan = m.panKind(g)
                        Button {
                            if pan == "home" || m.quickStart { m.startRemembered(g) } else { picked = g }   // 「网盘」入口：点一下就刷新，不用选项
                        } label: {
                            HStack {
                                Label(pan == "home" ? "网盘（点一下刷新游戏列表）" : g.lastPathComponent,
                                      systemImage: pan == "home" ? "icloud" : pan == "game" ? "icloud.and.arrow.down" : "gamecontroller")
                                Spacer()
                                if m.current == g { Text("转换中").font(.caption).foregroundStyle(.orange) }
                                else if let i = m.queue.firstIndex(where: { $0.game == g }) { Text("排队第 \(i + 1) 个").font(.caption).foregroundStyle(.secondary) }
                            }
                        }
                            .disabled(m.current == g || m.isQueued(g) || (!m.keysOK && pan != "home"))
                            .contextMenu { if pan != "home" { Button { picked = g } label: { Label("选项…", systemImage: "slider.horizontal.3") } } }
                            .swipeActions { if pan != "home" { Button("选项") { picked = g }.tint(.blue) } }
                    }
                    if m.running { Text("转换中可以接着点别的游戏：会排进队列，做完一个自动做下一个。").font(.caption2).foregroundStyle(.secondary) }
                } header: { Text("游戏") } footer: {
                    if let f = m.freeSpace(), f < 20 << 30 { Text("剩余空间只有 \(m.free)，一个游戏大约要 NSP 大小的 3 倍").foregroundStyle(.red) }
                }
                Section {
                    NavigationLink { SettingsView().environmentObject(m) } label: {
                        HStack {
                            Label("移植设置", systemImage: "gearshape")
                            Spacer()
                            Text(m.ipaDirect ? "直接进游戏" : "先进启动器").font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                }
                if !m.queue.isEmpty || m.history.count > 1 {
                    Section("排队") {
                        ForEach(Array(m.history.enumerated()), id: \.offset) { _, h in Text(h).font(.caption).foregroundStyle(h.hasPrefix("✗") ? Color.red : Color.secondary) }
                        ForEach(Array(m.queue.enumerated()), id: \.element.game) { i, j in
                            Label("\(i + 1). \(j.game.lastPathComponent)", systemImage: "clock")
                                .swipeActions { Button("移出队列", role: .destructive) { m.dequeue(j.game) } }
                        }
                        if !m.queue.isEmpty { Button("清空队列", role: .destructive) { m.queue.removeAll() } }
                    }
                }
                if m.running || !m.lines.isEmpty || !m.result.isEmpty {
                    Section("进度") {
                        if m.running, let g = m.current { Text(g.lastPathComponent).font(.footnote).foregroundStyle(.secondary) }
                        if m.running { HStack { ProgressView(); Text(m.stage).bold() } } else if !m.result.isEmpty { Text(m.result).bold() }
                        if !m.step.isEmpty && m.running { Text(m.step).font(.caption).foregroundStyle(.secondary) }
                        if m.running { Text("转换期间请留在本 App（屏幕不会自动锁），切到后台 iOS 会暂停转换。").font(.caption2).foregroundStyle(.secondary) }
                        ForEach(m.lines.suffix(80)) { l in
                            Text(l.text).font(.system(.caption2, design: .monospaced)).foregroundStyle(l.red ? Color.red : Color.primary)
                        }
                    }
                }
                if !m.ipas.isEmpty { Section("做好的 IPA（分享给签名工具安装）") {
                    ForEach(m.ipas, id: \.self) { u in
                        ShareLink(item: u) { Label(u.lastPathComponent, systemImage: "square.and.arrow.up") }
                            .swipeActions { Button("删除", role: .destructive) { try? FileManager.default.removeItem(at: u); m.scan() } }
                    }
                } }
                Section {
                    Button("删除工作文件（解包和中间产物）", role: .destructive) { confirmClean = true }.disabled(m.running || !m.queue.isEmpty)
                }
            }
            .navigationTitle("Switch 移植工具")
            .refreshable { m.scan() }
            .confirmationDialog("删除各游戏文件夹里的 _build 工作文件夹？NSP 和已生成的 IPA 不受影响；再次转换同一个游戏会从头解包。", isPresented: $confirmClean, titleVisibility: .visible) {
                Button("删除", role: .destructive) { m.cleanup() }
            }
        }
        .onAppear { m.scan() }
        .onChange(of: phase) { _, p in if p == .active && !m.running { m.scan() } }   // 从“文件”App 放好文件回来，自动刷新
        .sheet(item: $picked) { g in StartView(game: g).environmentObject(m) }
        .sheet(item: $m.shareIPA) { u in ShareSheet(items: [u]) }
    }
}

struct ShareSheet: UIViewControllerRepresentable {
    let items: [Any]
    func makeUIViewController(context: Context) -> UIActivityViewController { UIActivityViewController(activityItems: items, applicationActivities: nil) }
    func updateUIViewController(_ vc: UIActivityViewController, context: Context) {}
}

extension URL: @retroactive Identifiable { public var id: String { absoluteString } }

// 电脑端有、手机上做不了的选项：灰着显示，右边写原因
struct Pending: View {
    let title: String; let value: String?
    init(_ title: String, _ value: String? = nil) { self.title = title; self.value = value }
    var body: some View {
        HStack {
            Text(title)
            Spacer()
            Text(value ?? "需要 NX2Apple 引擎").font(.footnote)
        }.foregroundStyle(.secondary)
    }
}

struct SettingsView: View {
    @EnvironmentObject var m: Model
    var body: some View {
        Form {
            Section {
                Toggle("打开 App 直接进游戏（不显示启动器设置页面）", isOn: $m.ipaDirect)
                Picker("游戏数据", selection: $m.romfs) {
                    Text("外置（romfs.img 单独放，IPA 小）").tag("separate")
                    Text("打进 IPA（一个文件，很大）").tag("bundle")
                }
                Toggle("开启游戏内菜单按钮", isOn: $m.menuOn)
                Picker("菜单按钮", selection: $m.menuButton) {
                    Text("一直显示").tag("normal"); Text("半透明（不碰时 25%）").tag("dim"); Text("触摸屏幕时才显示").tag("fade")
                }.disabled(!m.menuOn)
                Picker("菜单语言", selection: $m.menuLang) { ForEach(menuLanguages, id: \.0) { Text($0.1).tag($0.0) } }
                Toggle("BC 贴图用 CPU 解码（A14 等老设备）", isOn: $m.bcCPU)
                Toggle("显示帧率", isOn: $m.showFPS)
                Toggle("体感（陀螺仪）", isOn: $m.motion)
                Toggle("着色器库拆成小文件（AltServer 用）", isOn: $m.shaderFiles)
                Toggle("下载公开金手指并打进去", isOn: $m.cheats)
                Toggle("做完打开分享（交给签名工具，例如万能签）", isOn: $m.openShare)
            } header: { Text("iOS · IPA") } footer: {
                Text((m.ipaDirect ? "点开 App 就开始游戏，用上次的选择或游戏默认设置（DM_LAUNCHER=0）。以后想要设置页：在该游戏 App 的文件夹放 env.txt，写一行 DM_LAUNCHER=1。"
                                  : "先显示启动器设置页面，可以调帧率、主机模式、渲染倍率、震动等，再点开始。")
                     + (m.romfs == "separate" ? "\n外置：IPA 里没有游戏数据，做完在 IPA 旁边的「<名字>-romfs」里有 romfs.img，装好游戏后用“文件”拷进该游戏 App 的文件夹。" : "\n打进 IPA：一个文件装好就能玩，但大游戏的 IPA 可能大到装不上。")
                     + "\n应用名和 Bundle ID 在点游戏后填写。")
            }
            Section {
                Picker("屏幕方向", selection: $m.rotation) {
                    Text("自动（跟着设备转）").tag("auto")
                    Text("锁定横屏").tag("landscape")
                    Text("锁定竖屏").tag("portrait")
                }
                Toggle("竖屏时画面顶到最上面", isOn: $m.portraitFull)
                Picker("网络", selection: $m.lanPlay) {
                    Text("离线").tag(false)
                    Text("局域网联机（同一 Wi-Fi）").tag(true)
                }
            } header: { Text("游戏默认设定") } footer: {
                Text("竖屏时上半是游戏画面，下半是手柄按键。这些是做出来的游戏的默认值，进游戏后在启动器和游戏内菜单里还能改。\n局域网联机：同一个 Wi-Fi 下的几台设备一起玩（模拟 Switch 的本地通信），第一次会询问“本地网络”权限；连任天堂官方服务器的在线联网不支持。")
            }
            Section {
                Toggle("左摇杆", isOn: $m.touchLStick)
                Toggle("十字键（上下左右）", isOn: $m.touchDpad)
                Toggle("右摇杆（屏幕右边，不画出来）", isOn: $m.touchRStick)
                Toggle("L3 / R3", isOn: $m.touchL3R3)
            } header: { Text("屏幕按键") } footer: {
                Text("做出来的游戏默认显示哪些触控按键（关掉的不显示）。进游戏后在 菜单 → 触控按键 里还能改；关了菜单按钮也照样生效。连上实体手柄时屏幕按键会全部隐藏。")
            }
            Section {
                Picker("游戏语言", selection: $m.lang) { ForEach(gameLanguages, id: \.0) { Text("\($0.1)  (\($0.0))").tag($0.0) } }
                Toggle("不支持时自动换繁体中文，再不行用默认", isOn: $m.langFallback)
                Toggle("允许损坏文件（强行打包，可能闪退）", isOn: $m.allowDamaged)
                HStack { Text("A14 补丁"); Spacer(); Text("已打进引擎 ✓").font(.footnote).foregroundStyle(.green) }
                Toggle("单个游戏文件：新建文件夹并移进去", isOn: $m.makeFolder)
                Toggle("放游戏图标（icon.jpg）", isOn: $m.copyIcon)
                Toggle("文件夹改成游戏名", isOn: $m.renameFolder)
                Toggle("把日志存进游戏文件夹（打包日志.txt）", isOn: $m.saveLog)
                Picker("保存位置", selection: $m.outInGame) {
                    Text("App 文件夹最上层").tag(false)
                    Text("游戏文件夹里（游戏本体旁边）").tag(true)
                }
            } header: { Text("通用与步骤") } footer: {
                Text("文件夹改成游戏名：读游戏自带的名字，简体 → 繁体 → 英文 → 日文；做好的 IPA 也用这个名字。")
            }
            Section {
                Toggle("点游戏直接开始（不再弹出确认页）", isOn: $m.quickStart)
            } header: { Text("记住选择") } footer: {
                Text("这里所有选项都会自动记住，下次打开还是上次的选择。每个游戏的应用名、Bundle ID、打包的版本也按游戏分别记住。"
                     + "打开「点游戏直接开始」后，点游戏就用记住的选项马上开始；想改某个游戏的选项：在游戏上左滑点「选项」，或长按。")
            }
            Section {
                Toggle("保留解包文件（下次转换同一游戏更快）", isOn: $m.keepExtracted)
                TextEditor(text: $m.extraEnv).font(.system(.footnote, design: .monospaced)).frame(minHeight: 70)
                    .autocorrectionDisabled().textInputAutocapitalization(.never)
            } header: { Text("高级") } footer: {
                Text("文本框：额外的环境开关，一行一个 KEY=VALUE，写进游戏的 dm/env.txt（同电脑端的 --env-file）。不清楚用途请留空。")
            }
        }
        .navigationTitle("移植设置")
    }
}

// 点游戏后：游戏信息、应用名、Bundle ID（同电脑端），再开始
struct StartView: View {
    @EnvironmentObject var m: Model
    @Environment(\.dismiss) private var dismiss
    let game: URL
    @State private var name = ""
    @State private var bundleID = ""
    @State private var package = ""
    @State private var info: Model.Info?
    var body: some View {
        NavigationStack {
            Form {
                if let i = info {
                    Section("游戏") {
                        row("位置", game.lastPathComponent)
                        row("游戏", i.name ?? "—")
                        row("游戏 ID", i.tid ?? "没认出来（文件名里没有游戏 ID，转换时会从 NSP 里读）")
                        row("平台", i.tid?.hasPrefix("04") == true ? "Switch 2" : "Switch")
                        row("文件", i.files.joined(separator: "\n"))
                        row("空间", "游戏 \(ByteCountFormatter.string(fromByteCount: i.size, countStyle: .file))，剩余 \(m.free)" +
                            ((m.freeSpace() ?? .max) < i.size * 3 ? "（可能不够，建议至少剩游戏大小的 3 倍）" : ""))
                        row("配置", i.profile ? "有" : "没有（会先自动生成临时配置，可能进不了游戏）")
                    }
                }
                Section {
                    TextField("默认：游戏名", text: $name)
                    TextField("默认：org.nxnative.<游戏 ID>", text: $bundleID).autocorrectionDisabled().textInputAutocapitalization(.never)
                } header: { Text("应用名 / Bundle ID") } footer: { Text("同一个游戏用同一个 Bundle ID 才能覆盖安装、保留存档。") }
                Section {
                    TextField("默认：文件夹里最新的版本，例如 v327680、v0", text: $package).autocorrectionDisabled().textInputAutocapitalization(.never)
                } header: { Text("打包的版本") }
                Section {
                    Toggle("记住，下次点游戏直接开始", isOn: $m.quickStart)
                } footer: { Text("这个游戏的应用名、Bundle ID、打包的版本会记住。以后要改：在游戏上左滑点「选项」，或到「移植设置」里关掉。") }
                Section("将这样做") {
                    Text("打开 App 时：\(m.ipaDirect ? "直接进游戏" : "先显示启动器设置")；显示帧率：\(m.showFPS ? "开" : "关")")
                    Text("方向：\(["auto": "自动", "landscape": "锁定横屏", "portrait": "锁定竖屏"][m.rotation] ?? m.rotation)；网络：\(m.lanPlay ? "局域网联机" : "离线")")
                    Text("游戏数据：\(m.romfs == "separate" ? "外置（另给 romfs.img）" : "打进 IPA")；体感：\(m.motion ? "开" : "关")\(m.cheats ? "；带金手指" : "")")
                    Text("菜单按钮：\(m.menuOn ? "显示" : "隐藏")；屏幕按键：\(m.touchSummary)")
                    Text("游戏语言：\(gameLanguages.first { $0.0 == m.lang }?.1 ?? m.lang)\(m.langFallback ? "（不支持时换繁体中文 / 默认）" : "")")
                    Text("IPA 放在：\(m.outInGame ? "游戏文件夹里" : "App 文件夹最上层")\(m.openShare ? "；做完打开分享" : "")")
                }.font(.footnote)
            }
            .navigationTitle(game.lastPathComponent)
            .navigationBarTitleDisplayMode(.inline)
            .onAppear {
                info = m.describe(game)
                let o = m.gameOpts(game); name = o.name; bundleID = o.bundleID; package = o.package
            }
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("取消") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button(m.running ? "加入排队" : "开始") {
                        m.saveGameOpts(game, .init(name: name, bundleID: bundleID, package: package))
                        m.start(game, name: name, bundleID: bundleID, package: package); dismiss()
                    }.disabled(m.current == game || m.isQueued(game) || !m.keysOK)
                }
            }
        }
    }
    func row(_ k: String, _ v: String) -> some View {
        HStack(alignment: .top) { Text(k).foregroundStyle(.secondary).frame(width: 64, alignment: .leading); Text(v).textSelection(.enabled) }.font(.footnote)
    }
}
