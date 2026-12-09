// The in-game menu, opened by the gamepad's menu button (DmGamepad.m): the controller layout, then the settings-screen settings the running game takes at once
// (front_ios.m dm_setting_live), grouped as on the settings screen but without its headings, one row each, so the menu stays short over the game (its text size is fixed: front_ios.m
// startGame). A pick is saved as Play saves it (LauncherModel.choose), so the settings screen shows it at the next start; a setting an env file fixes is shown, not changed. Settings
// that need the next start (language, pipelines, the frame rate and so on), and ranges without live support, stay on the settings screen, which the menu's title points to.
import UIKit

var gameMenuModel: LauncherModel?   // the settings screen's model (Launcher.swift); nil in an app without one: the menu has the layout only

// Front ends supply DM_GAME_MENU_TEXT in this order. Keep each position stable for older front ends.
// The seventh line (currentSetInEnvFile) is an optional fork extension for formatted "value, set in env.txt" subtitles.
enum GameMenuText: Int, CaseIterable {
    case moreSettings, controllerLayout, tap, fixedSetting, screenshot, touchControls, currentSetInEnvFile

    var english: String {
        switch self {
        case .moreSettings: return "More settings on the start screen"
        case .controllerLayout: return "Controller layout"
        case .tap: return "Tap"
        case .fixedSetting: return "Set in env.txt"
        case .screenshot: return "Take Screenshot"
        case .touchControls: return "Touch controls"
        case .currentSetInEnvFile: return "%@, set in env.txt"
        }
    }

    static func line(_ label: GameMenuText, in payload: String?) -> String {
        let lines = (payload ?? "").replacingOccurrences(of: "\\n", with: "\n").components(separatedBy: "\n")
        guard label.rawValue < lines.count else { return label.english }
        let text = lines[label.rawValue].trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? label.english : text
    }

    var text: String { Self.line(self, in: getenv("DM_GAME_MENU_TEXT").flatMap { String(validatingCString: $0) }) }

    func formatted(_ argument: String) -> String {
        let template = text
        return template.contains("%@") ? template.replacingOccurrences(of: "%@", with: argument) : "\(argument), \(template)"
    }
}

// Front ends supply DM_TOUCH_MENU_TEXT in this order for the Touch controls submenu. Keep each position stable for older front ends.
enum TouchMenuText: Int, CaseIterable {
    case size, opacity, swapFace, leftStick, dpad, rightStick, l3r3, reset

    var english: String {
        switch self {
        case .size: return "Size"
        case .opacity: return "Opacity"
        case .swapFace: return "Swap A/B and X/Y"
        case .leftStick: return "Left stick"
        case .dpad: return "D-pad"
        case .rightStick: return "Right stick"
        case .l3r3: return "L3 / R3"
        case .reset: return "Reset"
        }
    }

    static func line(_ label: TouchMenuText, in payload: String?) -> String {
        let lines = (payload ?? "").replacingOccurrences(of: "\\n", with: "\n").components(separatedBy: "\n")
        guard label.rawValue < lines.count else { return label.english }
        let text = lines[label.rawValue].trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? label.english : text
    }

    var text: String { Self.line(self, in: getenv("DM_TOUCH_MENU_TEXT").flatMap { String(validatingCString: $0) }) }
}

private let shellMenuAllowlist: Set<String> = [
    "DM_OPMODE",
    "DM_VIEWPORT_CUSTOM",
    "DM_VIEWPORT_SCALE",
    "DM_VIEWPORT_X",
    "DM_VIEWPORT_Y",
    "DM_ROTATION",
    "DM_SHOW_FPS",
    "DM_AUDIO_MIX",
    "DM_METAL_HUD",
]

private struct ShellMenuPayload: Decodable {
    let suiteName: String
    let items: [ShellMenuItem]
}

private struct ShellMenuItem: Decodable {
    let env, kind, label, effectiveDefault: String
    let onValue, offValue: String?
    let options: [[String]]?
    let min, max, step: Double?
    let needs: String?

    var resolvedOnValue: String { onValue ?? "1" }
    var resolvedOffValue: String { offValue ?? "0" }

    var rangeSpec: (bounds: ClosedRange<Double>, step: Double)? {
        guard kind == "range", let lo = min, let hi = max, let st = step,
              lo.isFinite, hi.isFinite, st.isFinite, hi > lo, st > 0 else { return nil }
        return (lo...hi, st)
    }

    func validRangeValue(_ v: String) -> Double? {
        guard let spec = rangeSpec, let n = Double(v), n.isFinite, spec.bounds.contains(n) else { return nil }
        return n
    }

    func accepts(_ v: String) -> Bool {
        switch kind {
        case "choice": return options?.contains { $0.count >= 2 && $0[0] == v } ?? false
        case "toggle": return v == resolvedOnValue || v == resolvedOffValue
        case "range": return validRangeValue(v) != nil
        default: return false
        }
    }
}

private func currentShellMenu() -> ShellMenuPayload? {
    guard let raw = getenv("DM_SHELL_MENU").map({ String(cString: $0) }),
          let data = raw.data(using: .utf8) else { return nil }
    return try? JSONDecoder().decode(ShellMenuPayload.self, from: data)
}

@_cdecl("dm_game_menu")
public func dmGameMenu() -> UnsafeMutableRawPointer {
    let title = (gameMenuModel != nil || currentShellMenu() != nil) ? GameMenuText.moreSettings.text : ""
    let menu = UIMenu(title: title, children: [UIDeferredMenuElement.uncached { done in done(gameMenuItems()) }])   // built each time it opens, so it shows the current choices
    return Unmanaged.passRetained(menu).toOpaque()
}

func gameMenuItems() -> [UIMenuElement] {
    var controls: [UIMenuElement] = []
    if dm_pad_tap_offered() {
        let tapOn = dm_pad_tap()
        controls.append(UIAction(title: GameMenuText.tap.text, state: tapOn ? .on : .off) { _ in dm_pad_tap_set(!tapOn) })
    }
    if dm_pad_custom_offered() { controls.append(touchControlsMenu()) }
    var items: [UIMenuElement] = []
    var placed = false
    if let m = gameMenuModel {
        for section in m.sections {
            var rows: [UIMenuElement] = section == "Controls" ? controls : []
            if section == "Controls" { placed = true }
            for s in m.rows(in: section) where dm_setting_live(s.env, nil) {
                if s.kind == "choice" || s.kind == "toggle" {
                    rows.append(gameMenuRow(m, s))
                } else if let range = gameMenuRange(m, s) {
                    rows.append(range)
                }
            }
            if !rows.isEmpty { items.append(UIMenu(options: .displayInline, children: rows)) }
        }
    } else if let shell = currentShellMenu() {
        let fixed = Set((getenv("DM_ENV_FILE_KEYS").map { String(cString: $0) } ?? "").split(separator: " ").map(String.init))
        var resolvedValues: [String: String] = [:]
        for item in shell.items {
            let envValue = getenv(item.env).map { String(cString: $0) }
            let initialNow = envValue.flatMap { item.accepts($0) ? $0 : nil } ?? item.effectiveDefault
            resolvedValues[item.env] = (item.env == "DM_OPMODE" && dm_tv_connected()) ? "1" : initialNow
        }
        func shellVisible(_ item: ShellMenuItem) -> Bool {
            guard let n = item.needs, let eq = n.firstIndex(of: "=") else { return true }
            let key = String(n[n.startIndex..<eq]), want = String(n[n.index(after: eq)...])
            guard let v = resolvedValues[key] else { return true }
            return v == want
        }
        var rows: [UIMenuElement] = []
        for item in shell.items where shellMenuAllowlist.contains(item.env) && shellVisible(item) && dm_setting_live(item.env, nil) {
            if item.kind == "choice" || item.kind == "toggle" {
                rows.append(shellMenuRow(shell, item, fixed: fixed))
            } else if let range = shellMenuRange(shell, item, fixed: fixed) {
                rows.append(range)
            }
        }
        if !controls.isEmpty { items.append(UIMenu(options: .displayInline, children: controls)) }
        placed = true
        if !rows.isEmpty { items.append(UIMenu(options: .displayInline, children: rows)) }
    }
    if !placed && !controls.isEmpty { items.insert(UIMenu(options: .displayInline, children: controls), at: 0) }
    if dm_menu_has_nfp() {
        let amiiboSection = UIMenu(options: .displayInline, children: [amiiboSubmenu()])
        let insertAt = min(1, items.count)
        items.insert(amiiboSection, at: insertAt)
    }
    if PrewarmUpload.available {
        let upload = UIAction(title: PrewarmUpload.label, state: PrewarmUpload.enabled ? .on : .off) { _ in
            PrewarmUpload.setEnabled(!PrewarmUpload.enabled)
        }
        upload.subtitle = PrewarmUpload.detail
        items.append(UIMenu(options: .displayInline, children: [upload]))
    }
    // First, above the layout and the settings: it is the one mid-game action a player reaches for often
    let shot = UIAction(title: GameMenuText.screenshot.text, image: UIImage(systemName: "camera")) { _ in front_screenshot_take() }
    items.insert(UIMenu(options: .displayInline, children: [shot]), at: 0)
    items.append(UIMenu(options: .displayInline, children: [cheatsSubmenu()]))
    items.append(Unmanaged<UIMenu>.fromOpaque(dm_quit_menu()).takeRetainedValue())   // Quit <game>, last and on its own: it opens the quit prompt (front_ios.m)
    return items
}

private func touchControlsMenu() -> UIMenu {
    let curScale = dm_pad_scale()
    let scales = [80, 100, 120].map { pct in
        UIAction(title: "\(pct)%", state: curScale == pct ? .on : .off) { _ in dm_pad_scale_set(Int32(pct)) }
    }
    let size = UIMenu(title: TouchMenuText.size.text, options: .singleSelection, children: scales)
    let curOpacity = dm_pad_opacity()
    let opacities = [25, 50, 75, 100].map { pct in
        UIAction(title: "\(pct)%", state: curOpacity == pct ? .on : .off) { _ in dm_pad_opacity_set(Int32(pct)) }
    }
    let opacity = UIMenu(title: TouchMenuText.opacity.text, options: .singleSelection, children: opacities)
    let swapOn = dm_pad_swap_face()
    let swap = UIAction(title: TouchMenuText.swapFace.text, state: swapOn ? .on : .off) { _ in dm_pad_swap_face_set(!swapOn) }
    let toggles = [
        (Int32(0), TouchMenuText.leftStick.text),
        (Int32(1), TouchMenuText.dpad.text),
        (Int32(2), TouchMenuText.rightStick.text),
        (Int32(3), TouchMenuText.l3r3.text),
    ].map { id, title in
        let on = dm_pad_control_shown(id)
        return UIAction(title: title, state: on ? .on : .off) { _ in dm_pad_control_set(id, !on) }
    }
    var groups: [UIMenuElement] = [
        UIMenu(options: .displayInline, children: [size, opacity]),
        UIMenu(options: .displayInline, children: [swap] + toggles)
    ]
    if dm_pad_custom_changed() {
        groups.append(UIMenu(options: .displayInline, children: [
            UIAction(title: TouchMenuText.reset.text, attributes: .destructive) { _ in dm_pad_custom_reset() }
        ]))
    }
    return UIMenu(title: GameMenuText.touchControls.text, children: groups)
}

struct AmiiboMenuTextPayload: Decodable {
    let menuTitle: String?
    let scanAction: String?
    let removeAction: String?
    let noneOnReader: String?
    let alreadyActiveTitle: String?
    let alreadyActiveMessage: String?
    let invalidFileTitle: String?
    let invalidFileMessage: String?
    let unreadableTitle: String?
    let unreadableMessage: String?
    let ok: String?

    static func current() -> AmiiboMenuTextPayload {
        if let raw = getenv("DM_AMIIBO_MENU_TEXT").flatMap({ String(validatingCString: $0) }),
           let data = raw.data(using: .utf8),
           let decoded = try? JSONDecoder().decode(AmiiboMenuTextPayload.self, from: data) {
            return decoded
        }
        return AmiiboMenuTextPayload(
            menuTitle: nil, scanAction: nil, removeAction: nil, noneOnReader: nil,
            alreadyActiveTitle: nil, alreadyActiveMessage: nil,
            invalidFileTitle: nil, invalidFileMessage: nil,
            unreadableTitle: nil, unreadableMessage: nil, ok: nil
        )
    }

    private func pick(_ val: String?, _ fallback: String) -> String {
        guard let v = val?.trimmingCharacters(in: .whitespacesAndNewlines), !v.isEmpty else { return fallback }
        return v
    }

    var tMenuTitle: String { pick(menuTitle, "Amiibo") }
    var tScanAction: String { pick(scanAction, "Scan Amiibo…") }
    var tRemoveAction: String { pick(removeAction, "Remove %@") }
    var tNoneOnReader: String { pick(noneOnReader, "No amiibo on the reader") }
    var tAlreadyActiveTitle: String { pick(alreadyActiveTitle, "Amiibo already on the reader") }
    var tAlreadyActiveMessage: String { pick(alreadyActiveMessage, "Remove the current amiibo or wait for the game to finish reading it before scanning another.") }
    var tInvalidFileTitle: String { pick(invalidFileTitle, "Not an amiibo dump") }
    var tInvalidFileMessage: String { pick(invalidFileMessage, "The file is not a raw amiibo image (a .bin of 520 to 572 bytes).") }
    var tUnreadableTitle: String { pick(unreadableTitle, "Could not open file") }
    var tUnreadableMessage: String { pick(unreadableMessage, "The selected file could not be read from Files.") }
    var tOK: String { pick(ok, "OK") }

    static func format(_ template: String, _ argument: String) -> String {
        template.contains("%@") ? template.replacingOccurrences(of: "%@", with: argument) : "\(template) \(argument)"
    }
}

private func withAmiiboAlertText(_ text: AmiiboMenuTextPayload, _ body: (UnsafePointer<DmAmiiboAlertText>) -> Void) {
    text.tAlreadyActiveTitle.withCString { activeTitle in
        text.tAlreadyActiveMessage.withCString { activeMsg in
            text.tInvalidFileTitle.withCString { invalidTitle in
                text.tInvalidFileMessage.withCString { invalidMsg in
                    text.tUnreadableTitle.withCString { unreadTitle in
                        text.tUnreadableMessage.withCString { unreadMsg in
                            text.tOK.withCString { okTitle in
                                var payload = DmAmiiboAlertText(
                                    already_active_title: activeTitle,
                                    already_active_message: activeMsg,
                                    invalid_file_title: invalidTitle,
                                    invalid_file_message: invalidMsg,
                                    unreadable_title: unreadTitle,
                                    unreadable_message: unreadMsg,
                                    ok_title: okTitle
                                )
                                body(&payload)
                            }
                        }
                    }
                }
            }
        }
    }
}

private func presentAmiiboPicker(text: AmiiboMenuTextPayload) {
    withAmiiboAlertText(text) { dm_menu_amiibo_pick($0) }
}

private func scanAmiiboFile(_ url: URL, text: AmiiboMenuTextPayload) {
    url.path.withCString { cPath in
        withAmiiboAlertText(text) { dm_menu_amiibo_scan_path(cPath, $0) }
    }
}

private func discoverLocalAmiiboFiles() -> [URL] {
    var searchDirs: [URL] = []
    var dirBuf = [CChar](repeating: 0, count: 1024)
    if dm_menu_amiibo_dir(&dirBuf, Int32(dirBuf.count)) {
        let primary = String(cString: dirBuf)
        if !primary.isEmpty {
            searchDirs.append(URL(fileURLWithPath: primary, isDirectory: true))
        }
    }
    if let docs = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first {
        let fallback = docs.appendingPathComponent("amiibo", isDirectory: true)
        if !searchDirs.contains(where: { $0.standardizedFileURL.path == fallback.standardizedFileURL.path }) {
            searchDirs.append(fallback)
        }
    }
    var seenNames = Set<String>()
    var found: [URL] = []
    let fm = FileManager.default
    for dir in searchDirs {
        guard let entries = try? fm.contentsOfDirectory(
            at: dir,
            includingPropertiesForKeys: [.isRegularFileKey],
            options: [.skipsHiddenFiles]
        ) else { continue }
        for url in entries where url.pathExtension.lowercased() == "bin" {
            let vals = try? url.resourceValues(forKeys: [.isRegularFileKey])
            if vals?.isRegularFile == false { continue }
            let key = url.lastPathComponent.lowercased()
            if seenNames.insert(key).inserted {
                found.append(url)
            }
        }
    }
    return found.sorted { $0.lastPathComponent.localizedCaseInsensitiveCompare($1.lastPathComponent) == .orderedAscending }
}

private func amiiboBucketLabel(for name: String) -> String {
    guard let first = name.trimmingCharacters(in: .whitespacesAndNewlines).uppercased().unicodeScalars.first else {
        return "#"
    }
    let v = first.value
    if v >= 65 && v <= 70 { return "A-F" }
    if v >= 71 && v <= 77 { return "G-M" }
    if v >= 78 && v <= 83 { return "N-S" }
    if v >= 84 && v <= 90 { return "T-Z" }
    return "#"
}

func buildAmiiboMenuElements() -> [UIMenuElement] {
    let text = AmiiboMenuTextPayload.current()
    let scan = UIAction(title: text.tScanAction) { _ in
        presentAmiiboPicker(text: text)
    }
    var buf = [CChar](repeating: 0, count: 128)
    let haveTag = dm_menu_amiibo_name(&buf, Int32(buf.count))
    let tagName = haveTag ? String(cString: buf) : ""
    let removeItem: UIAction
    if haveTag && !tagName.isEmpty {
        removeItem = UIAction(title: AmiiboMenuTextPayload.format(text.tRemoveAction, tagName)) { _ in
            dm_menu_amiibo_remove()
        }
    } else {
        removeItem = UIAction(title: text.tNoneOnReader, attributes: .disabled) { _ in }
    }

    var result: [UIMenuElement] = [scan, removeItem]
    let localFiles = discoverLocalAmiiboFiles()
    guard !localFiles.isEmpty else { return result }

    let byLowerName = Dictionary(uniqueKeysWithValues: localFiles.map { ($0.lastPathComponent.lowercased(), $0) })
    let recentNames = UserDefaults.standard.stringArray(forKey: "dm.amiibo.recent") ?? []
    var recentURLs: [URL] = []
    var recentSeen = Set<String>()
    for name in recentNames {
        let key = name.lowercased()
        if let url = byLowerName[key], recentSeen.insert(key).inserted {
            recentURLs.append(url)
            if recentURLs.count >= 5 { break }
        }
    }

    func makeAction(_ url: URL) -> UIAction {
        let label = url.deletingPathExtension().lastPathComponent
        return UIAction(title: label) { _ in
            scanAmiiboFile(url, text: text)
        }
    }

    if localFiles.count <= 20 {
        var ordered = recentURLs
        ordered.append(contentsOf: localFiles.filter { !recentSeen.contains($0.lastPathComponent.lowercased()) })
        result.append(UIMenu(options: .displayInline, children: ordered.map(makeAction)))
    } else {
        if !recentURLs.isEmpty {
            result.append(UIMenu(options: .displayInline, children: recentURLs.map(makeAction)))
        }
        let bucketOrder = ["A-F", "G-M", "N-S", "T-Z", "#"]
        var grouped: [String: [URL]] = [:]
        for url in localFiles {
            let bucket = amiiboBucketLabel(for: url.deletingPathExtension().lastPathComponent)
            grouped[bucket, default: []].append(url)
        }
        var groupMenus: [UIMenuElement] = []
        for bucket in bucketOrder {
            if let urls = grouped[bucket], !urls.isEmpty {
                groupMenus.append(UIMenu(title: "\(bucket) (\(urls.count))", children: urls.map(makeAction)))
            }
        }
        if !groupMenus.isEmpty {
            result.append(UIMenu(options: .displayInline, children: groupMenus))
        }
    }
    return result
}

func amiiboSubmenu() -> UIMenuElement {
    let text = AmiiboMenuTextPayload.current()
    let deferred = UIDeferredMenuElement.uncached { completion in
        completion(buildAmiiboMenuElements())
    }
    return UIMenu(title: text.tMenuTitle, children: [deferred])
}

private func gameMenuRow(_ m: LauncherModel, _ s: Setting) -> UIMenuElement {
    let now = m.values[s.env] ?? s.def, fixed = m.fixed.contains(s.env)
    let attributes: UIMenuElement.Attributes = fixed ? .disabled : []
    func pick(_ v: String) { m.choose(s, v); _ = dm_setting_live(s.env, v) }
    if s.kind == "toggle" {
        let a = UIAction(title: s.label, attributes: attributes, state: now == s.onValue ? .on : .off) { _ in pick(now == s.onValue ? s.offValue : s.onValue) }
        if fixed { a.subtitle = GameMenuText.fixedSetting.text }
        return a
    }
    let options = offeredOptions(s, current: now)
    let current = options.first { $0[0] == now }?[1] ?? now
    let actions = options.map { o in UIAction(title: o[1], attributes: attributes, state: o[0] == now ? .on : .off) { _ in pick(o[0]) } }
    return UIMenu(title: s.label, subtitle: fixed ? GameMenuText.currentSetInEnvFile.formatted(current) : nil, options: .singleSelection, children: actions)
}

private func gameMenuRange(_ m: LauncherModel, _ s: Setting) -> UIMenuElement? {
    guard let spec = s.rangeSpec else { return nil }
    let now = m.values[s.env] ?? s.def
    if m.fixed.contains(s.env) {
        let label = s.validRangeValue(now).map { m.rangeLabel(s, $0) } ?? now
        let action = UIAction(title: s.label, attributes: .disabled) { _ in }
        action.subtitle = GameMenuText.currentSetInEnvFile.formatted(label)
        return action
    }
    let span = (spec.bounds.upperBound - spec.bounds.lowerBound) / spec.step
    guard span.isFinite, let steps = Int(exactly: span.rounded()), (1...100).contains(steps) else { return nil }
    let actions = (0...steps).map { i in
        let raw = min(spec.bounds.upperBound, spec.bounds.lowerBound + Double(i) * spec.step)
        let n = abs(raw) < 1e-9 ? 0.0 : raw
        let value = String(format: "%.2f", locale: Locale(identifier: "en_US_POSIX"), n)
        let selected = abs((Double(now) ?? .nan) - n) < 1e-6
        return UIAction(title: m.rangeLabel(s, n), state: selected ? .on : .off) { _ in
            m.choose(s, value)
            _ = dm_setting_live(s.env, value)
        }
    }
    return UIMenu(title: s.label, options: .singleSelection, children: actions)
}

private func shellMenuPick(_ shell: ShellMenuPayload, _ item: ShellMenuItem, _ v: String) {
    setenv(item.env, v, 1)
    _ = dm_setting_live(item.env, v)
    if !shell.suiteName.isEmpty, let defaults = UserDefaults(suiteName: shell.suiteName) {
        let key = "launcher." + item.env
        if v == item.effectiveDefault { defaults.removeObject(forKey: key) } else { defaults.set(v, forKey: key) }
    }
    fputs("launcher: \(item.env)=\(v) (in-game menu)\n", stderr)
}

private func shellMenuRow(_ shell: ShellMenuPayload, _ item: ShellMenuItem, fixed: Set<String>) -> UIMenuElement {
    let envValue = getenv(item.env).map { String(cString: $0) }
    let initialNow = envValue.flatMap { item.accepts($0) ? $0 : nil } ?? item.effectiveDefault
    let tvLocked = item.env == "DM_OPMODE" && dm_tv_connected()
    let now = tvLocked ? "1" : initialNow
    let isFixed = fixed.contains(item.env)
    let attributes: UIMenuElement.Attributes = (isFixed || tvLocked) ? .disabled : []
    if item.kind == "toggle" {
        let on = item.resolvedOnValue, off = item.resolvedOffValue
        let a = UIAction(title: item.label, attributes: attributes, state: now == on ? .on : .off) { _ in shellMenuPick(shell, item, now == on ? off : on) }
        if isFixed { a.subtitle = GameMenuText.fixedSetting.text }
        return a
    }
    let options = (item.options ?? []).filter { $0.count >= 2 }
    let current = options.first { $0[0] == now }?[1] ?? now
    let actions = options.map { o in UIAction(title: o[1], attributes: attributes, state: o[0] == now ? .on : .off) { _ in shellMenuPick(shell, item, o[0]) } }
    return UIMenu(title: item.label, subtitle: isFixed ? GameMenuText.currentSetInEnvFile.formatted(current) : nil, options: .singleSelection, children: actions)
}

private func shellMenuRange(_ shell: ShellMenuPayload, _ item: ShellMenuItem, fixed: Set<String>) -> UIMenuElement? {
    guard let spec = item.rangeSpec else { return nil }
    let envValue = getenv(item.env).map { String(cString: $0) }
    let now = envValue.flatMap { item.accepts($0) ? $0 : nil } ?? item.effectiveDefault
    func rangeLabel(_ v: Double) -> String {
        guard v.isFinite, let pct = Int(exactly: (v * 100).rounded()) else { return String(v) }
        return "\(pct) %"
    }
    if fixed.contains(item.env) {
        let label = item.validRangeValue(now).map(rangeLabel) ?? now
        let action = UIAction(title: item.label, attributes: .disabled) { _ in }
        action.subtitle = GameMenuText.currentSetInEnvFile.formatted(label)
        return action
    }
    let span = (spec.bounds.upperBound - spec.bounds.lowerBound) / spec.step
    guard span.isFinite, let steps = Int(exactly: span.rounded()), (1...100).contains(steps) else { return nil }
    let actions = (0...steps).map { i in
        let raw = min(spec.bounds.upperBound, spec.bounds.lowerBound + Double(i) * spec.step)
        let n = abs(raw) < 1e-9 ? 0.0 : raw
        let value = String(format: "%.2f", locale: Locale(identifier: "en_US_POSIX"), n)
        let selected = abs((Double(now) ?? .nan) - n) < 1e-6
        return UIAction(title: rangeLabel(n), state: selected ? .on : .off) { _ in
            shellMenuPick(shell, item, value)
        }
    }
    return UIMenu(title: item.label, options: .singleSelection, children: actions)
}
