// In-game Cheats submenu and compact Memory Value Scanner overlay (UIKit only: linked in both DmIOS and DmShellGame).
import UIKit

enum ScanValueType: Int32, CaseIterable, Equatable {
    case u8 = 1
    case u16 = 2
    case u32 = 3
    case u64 = 4
    case f32 = 5

    var shortLabel: String {
        switch self {
        case .u8: return "u8"
        case .u16: return "u16"
        case .u32: return "u32"
        case .u64: return "u64"
        case .f32: return "f32"
        }
    }

    var byteWidth: Int {
        switch self {
        case .u8: return 1
        case .u16: return 2
        case .u32, .f32: return 4
        case .u64: return 8
        }
    }
}

enum ScanCompareMode: Int32, Equatable {
    case eq = 0
    case ne = 1
    case gt = 2
    case lt = 3
    case increased = 4
    case decreased = 5
    case unchanged = 6
    case changed = 7
}

struct CheatsMenuTextPayload: Decodable {
    let cheatsTitle: String?
    let memoryScannerMenu: String?
    let masterSwitch: String?
    let masterSubtitle: String?
    let needsBuilderBake: String?
    let unavailable: String?
    let scannerTitle: String?
    let hideButton: String?
    let resetButton: String?
    let valuePlaceholder: String?
    let firstScanButton: String?
    let equalsButton: String?
    let increasedButton: String?
    let decreasedButton: String?
    let changedButton: String?
    let unchangedButton: String?
    let modifyAction: String?
    let saveAction: String?
    let cancelAction: String?
    let confirmAction: String?
    let saveConfirmAction: String?
    let modifyTitle: String?
    let modifyMessage: String?
    let saveTitle: String?
    let saveMessage: String?
    let cheatNamePlaceholder: String?
    let defaultCheatName: String?
    let hitsSummary: String?
    let hitsCappedNotice: String?
    let emptyPrompt: String?
    let noMatches: String?
    let scanningStatus: String?
    let invalidValueError: String?
    let writeSuccess: String?
    let writeFailed: String?
    let saveSuccess: String?
    let saveFailed: String?
    let saveUnavailable: String?

    static func current() -> CheatsMenuTextPayload {
        if let raw = getenv("DM_CHEATS_MENU_TEXT").flatMap({ String(validatingCString: $0) }),
           let data = raw.data(using: .utf8),
           let decoded = try? JSONDecoder().decode(CheatsMenuTextPayload.self, from: data) {
            return decoded
        }
        return CheatsMenuTextPayload(
            cheatsTitle: nil, memoryScannerMenu: nil, masterSwitch: nil, masterSubtitle: nil,
            needsBuilderBake: nil, unavailable: nil, scannerTitle: nil, hideButton: nil,
            resetButton: nil, valuePlaceholder: nil, firstScanButton: nil, equalsButton: nil,
            increasedButton: nil, decreasedButton: nil, changedButton: nil, unchangedButton: nil,
            modifyAction: nil, saveAction: nil, cancelAction: nil, confirmAction: nil,
            saveConfirmAction: nil, modifyTitle: nil, modifyMessage: nil, saveTitle: nil,
            saveMessage: nil, cheatNamePlaceholder: nil, defaultCheatName: nil, hitsSummary: nil,
            hitsCappedNotice: nil, emptyPrompt: nil, noMatches: nil, scanningStatus: nil,
            invalidValueError: nil, writeSuccess: nil, writeFailed: nil, saveSuccess: nil,
            saveFailed: nil, saveUnavailable: nil
        )
    }

    private func pick(_ val: String?, _ fallback: String) -> String {
        guard let v = val?.trimmingCharacters(in: .whitespacesAndNewlines), !v.isEmpty else { return fallback }
        return v
    }

    var tCheatsTitle: String { pick(cheatsTitle, "Cheats") }
    var tMemoryScannerMenu: String { pick(memoryScannerMenu, "Memory Scanner…") }
    var tMasterSwitch: String { pick(masterSwitch, "Enable All Cheats") }
    var tMasterSubtitle: String { pick(masterSubtitle, "Always on") }
    var tNeedsBuilderBake: String { pick(needsBuilderBake, "Needs builder bake") }
    var tUnavailable: String { pick(unavailable, "Unavailable") }
    var tScannerTitle: String { pick(scannerTitle, "Memory Scanner") }
    var tHideButton: String { pick(hideButton, "Hide") }
    var tResetButton: String { pick(resetButton, "Reset") }
    var tValuePlaceholder: String { pick(valuePlaceholder, "Enter value") }
    var tFirstScanButton: String { pick(firstScanButton, "First Scan") }
    var tEqualsButton: String { pick(equalsButton, "Equals") }
    var tIncreasedButton: String { pick(increasedButton, "Increased") }
    var tDecreasedButton: String { pick(decreasedButton, "Decreased") }
    var tChangedButton: String { pick(changedButton, "Changed") }
    var tUnchangedButton: String { pick(unchangedButton, "Unchanged") }
    var tModifyAction: String { pick(modifyAction, "Modify") }
    var tSaveAction: String { pick(saveAction, "Save") }
    var tCancelAction: String { pick(cancelAction, "Cancel") }
    var tConfirmAction: String { pick(confirmAction, "Apply") }
    var tSaveConfirmAction: String { pick(saveConfirmAction, "Save") }
    var tModifyTitle: String { pick(modifyTitle, "Modify Value") }
    var tModifyMessage: String { pick(modifyMessage, "Address: %@") }
    var tSaveTitle: String { pick(saveTitle, "Save as Cheat") }
    var tSaveMessage: String { pick(saveMessage, "Adds this address to %@.txt and reloads cheats.") }
    var tCheatNamePlaceholder: String { pick(cheatNamePlaceholder, "Cheat name") }
    var tDefaultCheatName: String { pick(defaultCheatName, "Scan %@") }
    var tHitsSummary: String { pick(hitsSummary, "%@ hits") }
    var tHitsCappedNotice: String { pick(hitsCappedNotice, "Showing first %@ of %@ hits. Narrow down to refine.") }
    var tEmptyPrompt: String { pick(emptyPrompt, "Choose a data type and enter a starting value to scan game memory.") }
    var tNoMatches: String { pick(noMatches, "No matching addresses found. Try resetting the scan.") }
    var tScanningStatus: String { pick(scanningStatus, "Scanning memory…") }
    var tInvalidValueError: String { pick(invalidValueError, "Enter a valid value for the selected type.") }
    var tWriteSuccess: String { pick(writeSuccess, "Updated %@ to %@") }
    var tWriteFailed: String { pick(writeFailed, "Could not write to %@") }
    var tSaveSuccess: String { pick(saveSuccess, "Saved \"%@\" and refreshed cheats") }
    var tSaveFailed: String { pick(saveFailed, "Could not save cheat") }
    var tSaveUnavailable: String { pick(saveUnavailable, "Saving cheats is unavailable without a build ID.") }

    static func format(_ template: String, _ args: CVarArg...) -> String {
        String(format: template, locale: .current, arguments: args)
    }
}

enum ScanValueCodec {
    static func encode(_ rawText: String, type: ScanValueType) -> UInt64? {
        let trimmed = rawText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        if type == .f32 {
            let normalized = trimmed.replacingOccurrences(of: ",", with: ".")
            guard let f = Float(normalized), f.isFinite else { return nil }
            return UInt64(f.bitPattern)
        }
        let lower = trimmed.lowercased()
        let parsed: UInt64?
        if lower.hasPrefix("0x") {
            let digits = String(lower.dropFirst(2))
            guard !digits.isEmpty, let v = UInt64(digits, radix: 16) else { return nil }
            parsed = v
        } else if lower.hasPrefix("-0x") {
            return nil
        } else if lower.hasPrefix("-") {
            guard let signed = Int64(trimmed) else { return nil }
            switch type {
            case .u8:
                guard signed >= Int64(Int8.min) else { return nil }
                parsed = UInt64(UInt8(bitPattern: Int8(signed)))
            case .u16:
                guard signed >= Int64(Int16.min) else { return nil }
                parsed = UInt64(UInt16(bitPattern: Int16(signed)))
            case .u32:
                guard signed >= Int64(Int32.min) else { return nil }
                parsed = UInt64(UInt32(bitPattern: Int32(signed)))
            case .u64:
                parsed = UInt64(bitPattern: signed)
            case .f32:
                return nil
            }
            return parsed
        } else {
            parsed = UInt64(trimmed)
        }
        guard let value = parsed else { return nil }
        switch type {
        case .u8: return value <= UInt64(UInt8.max) ? value : nil
        case .u16: return value <= UInt64(UInt16.max) ? value : nil
        case .u32: return value <= UInt64(UInt32.max) ? value : nil
        case .u64: return value
        case .f32: return nil
        }
    }

    static func decode(_ rawBits: UInt64, type: ScanValueType) -> String {
        switch type {
        case .u8: return String(UInt8(truncatingIfNeeded: rawBits))
        case .u16: return String(UInt16(truncatingIfNeeded: rawBits))
        case .u32: return String(UInt32(truncatingIfNeeded: rawBits))
        case .u64: return String(rawBits)
        case .f32:
            let f = Float(bitPattern: UInt32(truncatingIfNeeded: rawBits))
            guard f.isFinite else { return "0" }
            if f.rounded() == f, abs(f) < 1e7 {
                return String(format: "%.1f", f)
            }
            return String(format: "%.4g", f)
        }
    }

    static func formatAddress(region: UInt8, offset: UInt64) -> String {
        let prefix: String
        switch region {
        case 0: prefix = "main"
        case 1: prefix = "heap"
        default: prefix = "mem"
        }
        return String(format: "%@+0x%llX", prefix, offset)
    }
}

struct CheatMenuEntrySnapshot: Equatable {
    let index: Int
    let name: String
    let section: String
    let isOn: Bool
    let isMaster: Bool
    let isDisabled: Bool
    let isLabel: Bool
    let isSectionMarker: Bool
    let subtitle: String?
}

enum CheatMenuClassifier {
    static let flagSectionStart: Int32 = 2
    static let flagSectionEnd: Int32 = 4

    static func compactReason(_ raw: String, bakedKind: Int32, kind: Int32, text: CheatsMenuTextPayload) -> String? {
        var s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.hasPrefix("("), s.hasSuffix(")"), s.count >= 2 {
            s = String(s.dropFirst().dropLast()).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        if s.count > 48 {
            let cut = s.index(s.startIndex, offsetBy: 47)
            s = String(s[..<cut]) + "…"
        }
        if bakedKind == 3 {
            return s.isEmpty ? text.tNeedsBuilderBake : s
        }
        if kind == 2 {
            return s.isEmpty ? text.tUnavailable : s
        }
        return s.isEmpty ? nil : s
    }

    static func classifyAll(text: CheatsMenuTextPayload) -> [CheatMenuEntrySnapshot] {
        let count = Int(dm_menu_cheats_count())
        guard count > 0 else { return [] }
        var result: [CheatMenuEntrySnapshot] = []
        result.reserveCapacity(count)
        for i in 0..<count {
            let idx = Int32(i)
            let kind = dm_menu_cheat_kind(idx)
            let flags = dm_menu_cheat_flags(idx)
            let bakedKind = dm_menu_cheat_baked_kind(idx)
            let name = dm_menu_cheat_name(idx).map { String(cString: $0) } ?? ""
            let section = dm_menu_cheat_section(idx).map { String(cString: $0) } ?? ""
            let rawWhy = dm_menu_cheat_why(idx).map { String(cString: $0) } ?? ""
            let on = dm_menu_cheat_on(idx)
            let isLabel = kind == 3
            let isSectionMarker = (flags & (flagSectionStart | flagSectionEnd)) != 0
            if isLabel && (isSectionMarker || name.isEmpty) { continue }
            let isMaster = kind == 1
            let isDisabled = isLabel || isMaster || kind == 2 || bakedKind == 3
            let displayOn: Bool
            if isMaster {
                displayOn = true
            } else if kind == 2 || bakedKind == 3 || isLabel {
                displayOn = false
            } else {
                displayOn = on
            }
            let subtitle: String?
            if isMaster {
                subtitle = text.tMasterSubtitle
            } else if !isLabel {
                subtitle = compactReason(rawWhy, bakedKind: bakedKind, kind: kind, text: text)
            } else {
                subtitle = nil
            }
            result.append(CheatMenuEntrySnapshot(
                index: i,
                name: name,
                section: section,
                isOn: displayOn,
                isMaster: isMaster,
                isDisabled: isDisabled,
                isLabel: isLabel,
                isSectionMarker: isSectionMarker,
                subtitle: subtitle
            ))
        }
        return result
    }
}

func cheatsSubmenu() -> UIMenuElement {
    let text = CheatsMenuTextPayload.current()
    return UIMenu(
        title: text.tCheatsTitle,
        image: nil,
        children: [UIDeferredMenuElement.uncached { done in
            done(buildCheatsMenuElements())
        }]
    )
}

func buildCheatsMenuElements() -> [UIMenuElement] {
    let text = CheatsMenuTextPayload.current()
    let scanAction = UIAction(title: text.tMemoryScannerMenu, image: UIImage(systemName: "magnifyingglass")) { _ in
        CheatScannerSession.shared.openPanel()
    }
    var topChildren: [UIMenuElement] = [scanAction]
    let loaded = dm_menu_cheats_loaded()
    let entries = loaded ? CheatMenuClassifier.classifyAll(text: text) : []
    if loaded && dm_menu_cheats_count() > 0 {
        let masterOn = dm_menu_cheats_master()
        let masterAction = UIAction(title: text.tMasterSwitch, state: masterOn ? .on : .off) { _ in
            dm_menu_cheats_set_master(!dm_menu_cheats_master())
        }
        topChildren.append(masterAction)
    }
    var groups: [UIMenuElement] = [UIMenu(options: .displayInline, children: topChildren)]
    guard !entries.isEmpty else { return groups }

    var currentSection: String? = nil
    var currentItems: [UIMenuElement] = []
    func flushGroup() {
        guard !currentItems.isEmpty else { return }
        let title = currentSection ?? ""
        groups.append(UIMenu(title: title, options: .displayInline, children: currentItems))
        currentItems.removeAll(keepingCapacity: true)
    }

    for entry in entries {
        let sec = entry.section
        if currentSection != sec {
            flushGroup()
            currentSection = sec
        }
        let attrs: UIMenuElement.Attributes = entry.isDisabled ? .disabled : []
        let state: UIMenuElement.State = entry.isLabel ? .off : (entry.isOn ? .on : .off)
        let idx = Int32(entry.index)
        let action = UIAction(title: entry.name, attributes: attrs, state: state) { _ in
            guard !entry.isDisabled else { return }
            dm_menu_cheat_toggle(idx)
        }
        if let sub = entry.subtitle {
            action.subtitle = sub
        }
        currentItems.append(action)
    }
    flushGroup()
    return groups
}

// MARK: - Memory Scanner Session & Backend

struct ScanHitItem: Equatable {
    let region: UInt8
    let type: ScanValueType
    let offset: UInt64
    var valueRaw: UInt64

    var addressText: String {
        ScanValueCodec.formatAddress(region: region, offset: offset)
    }

    var valueText: String {
        ScanValueCodec.decode(valueRaw, type: type)
    }
}

protocol CheatScannerBackend {
    func startScan(type: ScanValueType, targetRaw: UInt64) -> (stored: Int, total: UInt64)
    func refineScan(cmp: ScanCompareMode, targetRaw: UInt64) -> (stored: Int, total: UInt64)
    func fetchHits(limit: Int, type: ScanValueType) -> [ScanHitItem]
    func writeValue(region: UInt8, offset: UInt64, type: ScanValueType, valueRaw: UInt64) -> Bool
    func appendCheat(name: String, region: UInt8, offset: UInt64, type: ScanValueType, valueRaw: UInt64) -> Bool
    func canSaveCheat() -> Bool
    func buildID() -> String
    func resetScan()
}

struct EngineCheatScannerBackend: CheatScannerBackend {
    func startScan(type: ScanValueType, targetRaw: UInt64) -> (stored: Int, total: UInt64) {
        var total: UInt64 = 0
        let stored = Int(dm_menu_scan_start(type.rawValue, targetRaw, &total))
        return (max(0, stored), total)
    }

    func refineScan(cmp: ScanCompareMode, targetRaw: UInt64) -> (stored: Int, total: UInt64) {
        var total: UInt64 = 0
        let stored = Int(dm_menu_scan_refine(cmp.rawValue, targetRaw, &total))
        return (max(0, stored), total)
    }

    func fetchHits(limit: Int, type: ScanValueType) -> [ScanHitItem] {
        let count = min(limit, max(0, Int(dm_menu_scan_count())))
        var items: [ScanHitItem] = []
        items.reserveCapacity(count)
        var hit = DmMenuScanHit()
        for i in 0..<count {
            if dm_menu_scan_get(Int32(i), &hit) {
                let resolvedType = ScanValueType(rawValue: Int32(hit.type)) ?? type
                items.append(ScanHitItem(region: hit.region, type: resolvedType, offset: hit.offset, valueRaw: hit.value))
            }
        }
        return items
    }

    func writeValue(region: UInt8, offset: UInt64, type: ScanValueType, valueRaw: UInt64) -> Bool {
        dm_menu_scan_write(region, offset, type.rawValue, valueRaw)
    }

    func appendCheat(name: String, region: UInt8, offset: UInt64, type: ScanValueType, valueRaw: UInt64) -> Bool {
        dm_menu_scan_append_cheat(name, region, offset, type.rawValue, valueRaw)
    }

    func canSaveCheat() -> Bool {
        dm_menu_cheats_can_save()
    }

    func buildID() -> String {
        dm_menu_cheats_build_id().map { String(cString: $0) } ?? ""
    }

    func resetScan() {
        dm_menu_scan_reset()
    }
}

final class CheatScannerSession {
    static let shared = CheatScannerSession(backend: EngineCheatScannerBackend())
    static let maxDisplayedHits = 100

    private let backend: CheatScannerBackend
    private let workQueue = DispatchQueue(label: "org.nxnative.cheat-scanner", qos: .userInitiated)
    private var observers: [NSObjectProtocol] = []

    private(set) var generation: UInt64 = 0
    private(set) var isSearching = false
    private(set) var hasActiveScan = false
    private(set) var selectedType: ScanValueType = .u32
    var valueInput: String = ""
    private(set) var totalHits: UInt64 = 0
    private(set) var storedCount: Int = 0
    private(set) var hits: [ScanHitItem] = []
    private(set) var statusMessage: String?
    private(set) var statusIsError = false

    weak var activeController: CheatScannerViewController?
    var onStateChanged: (() -> Void)?

    init(backend: CheatScannerBackend, installNotifications: Bool = true) {
        self.backend = backend
        if installNotifications {
            let nc = NotificationCenter.default
            observers.append(nc.addObserver(forName: Notification.Name("DMShellDidReturnToLibrary"), object: nil, queue: .main) { [weak self] _ in
                self?.teardown()
            })
            observers.append(nc.addObserver(forName: UIApplication.willTerminateNotification, object: nil, queue: .main) { [weak self] _ in
                self?.teardown()
            })
        }
    }

    deinit {
        for token in observers {
            NotificationCenter.default.removeObserver(token)
        }
    }

    func openPanel() {
        let vc: CheatScannerViewController
        if let existing = activeController {
            vc = existing
        } else {
            vc = CheatScannerViewController(session: self)
            activeController = vc
        }
        if vc.presentingViewController == nil {
            dm_menu_present_view_controller(Unmanaged.passUnretained(vc).toOpaque())
        }
        vc.syncUI()
    }

    func hidePanel() {
        guard let vc = activeController else { return }
        if vc.presentingViewController != nil {
            vc.dismiss(animated: true)
        }
    }

    func setType(_ type: ScanValueType) {
        guard !hasActiveScan && !isSearching else { return }
        selectedType = type
        statusMessage = nil
        statusIsError = false
        notifyChange()
    }

    func startInitialScan(rawText: String, text: CheatsMenuTextPayload = .current(), completion: (() -> Void)? = nil) {
        valueInput = rawText
        guard !isSearching else { completion?(); return }
        guard let target = ScanValueCodec.encode(rawText, type: selectedType) else {
            statusMessage = text.tInvalidValueError
            statusIsError = true
            notifyChange()
            completion?()
            return
        }
        generation &+= 1
        let opGen = generation
        let scanType = selectedType
        isSearching = true
        statusMessage = text.tScanningStatus
        statusIsError = false
        notifyChange()

        workQueue.async { [weak self] in
            guard let self else { return }
            let result = self.backend.startScan(type: scanType, targetRaw: target)
            let fetched = result.stored > 0 ? self.backend.fetchHits(limit: Self.maxDisplayedHits, type: scanType) : []
            DispatchQueue.main.async {
                guard self.generation == opGen else {
                    completion?()
                    return
                }
                self.isSearching = false
                self.hasActiveScan = true
                self.storedCount = result.stored
                self.totalHits = result.total
                self.hits = fetched
                self.statusMessage = result.total == 0 ? text.tNoMatches : nil
                self.statusIsError = false
                self.notifyChange()
                completion?()
            }
        }
    }

    func refineScan(mode: ScanCompareMode, rawText: String, text: CheatsMenuTextPayload = .current(), completion: (() -> Void)? = nil) {
        valueInput = rawText
        guard hasActiveScan && !isSearching else { completion?(); return }
        let needsTarget = mode == .eq || mode == .ne || mode == .gt || mode == .lt
        var target: UInt64 = 0
        if needsTarget {
            guard let encoded = ScanValueCodec.encode(rawText, type: selectedType) else {
                statusMessage = text.tInvalidValueError
                statusIsError = true
                notifyChange()
                completion?()
                return
            }
            target = encoded
        }

        generation &+= 1
        let opGen = generation
        let scanType = selectedType
        isSearching = true
        statusMessage = text.tScanningStatus
        statusIsError = false
        notifyChange()

        workQueue.async { [weak self] in
            guard let self else { return }
            let result = self.backend.refineScan(cmp: mode, targetRaw: target)
            let fetched = result.stored > 0 ? self.backend.fetchHits(limit: Self.maxDisplayedHits, type: scanType) : []
            DispatchQueue.main.async {
                guard self.generation == opGen else {
                    completion?()
                    return
                }
                self.isSearching = false
                self.storedCount = result.stored
                self.totalHits = result.total
                self.hits = fetched
                self.statusMessage = result.total == 0 ? text.tNoMatches : nil
                self.statusIsError = false
                self.notifyChange()
                completion?()
            }
        }
    }

    func writeHit(at row: Int, rawText: String, text: CheatsMenuTextPayload = .current()) -> Bool {
        guard row >= 0 && row < hits.count else { return false }
        let hit = hits[row]
        guard let rawValue = ScanValueCodec.encode(rawText, type: hit.type) else {
            statusMessage = text.tInvalidValueError
            statusIsError = true
            notifyChange()
            return false
        }
        let ok = backend.writeValue(region: hit.region, offset: hit.offset, type: hit.type, valueRaw: rawValue)
        if ok {
            hits[row].valueRaw = rawValue
            let decoded = ScanValueCodec.decode(rawValue, type: hit.type)
            statusMessage = CheatsMenuTextPayload.format(text.tWriteSuccess, hit.addressText, decoded)
            statusIsError = false
        } else {
            statusMessage = CheatsMenuTextPayload.format(text.tWriteFailed, hit.addressText)
            statusIsError = true
        }
        notifyChange()
        return ok
    }

    func saveHitAsCheat(at row: Int, name: String, rawText: String?, text: CheatsMenuTextPayload = .current()) -> Bool {
        guard row >= 0 && row < hits.count else { return false }
        guard backend.canSaveCheat() else {
            statusMessage = text.tSaveUnavailable
            statusIsError = true
            notifyChange()
            return false
        }
        let hit = hits[row]
        let cleanName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanName.isEmpty else {
            statusMessage = text.tSaveFailed
            statusIsError = true
            notifyChange()
            return false
        }
        let valueRaw: UInt64
        if let rawText {
            guard let encoded = ScanValueCodec.encode(rawText, type: hit.type) else {
                statusMessage = text.tInvalidValueError
                statusIsError = true
                notifyChange()
                return false
            }
            valueRaw = encoded
        } else {
            valueRaw = hit.valueRaw
        }
        let ok = backend.appendCheat(name: cleanName, region: hit.region, offset: hit.offset, type: hit.type, valueRaw: valueRaw)
        if ok {
            statusMessage = CheatsMenuTextPayload.format(text.tSaveSuccess, cleanName)
            statusIsError = false
        } else {
            statusMessage = text.tSaveFailed
            statusIsError = true
        }
        notifyChange()
        return ok
    }

    func canSaveCheat() -> Bool {
        backend.canSaveCheat()
    }

    func buildID() -> String {
        backend.buildID()
    }

    func reset() {
        generation &+= 1
        isSearching = false
        hasActiveScan = false
        totalHits = 0
        storedCount = 0
        hits.removeAll()
        statusMessage = nil
        statusIsError = false
        backend.resetScan()
        notifyChange()
    }

    func teardown() {
        generation &+= 1
        isSearching = false
        hasActiveScan = false
        selectedType = .u32
        valueInput = ""
        totalHits = 0
        storedCount = 0
        hits.removeAll()
        statusMessage = nil
        statusIsError = false
        backend.resetScan()
        if let vc = activeController {
            activeController = nil
            if vc.presentingViewController != nil {
                vc.dismiss(animated: false)
            }
        }
        notifyChange()
    }

    private func notifyChange() {
        activeController?.syncUI()
        onStateChanged?()
    }
}

// MARK: - UIKit Compact Scanner Overlay

final class CheatScannerViewController: UIViewController, UITableViewDataSource, UITableViewDelegate, UITextFieldDelegate {
    private let session: CheatScannerSession
    private var text = CheatsMenuTextPayload.current()

    private let backdropView = UIView()
    private let cardView = UIVisualEffectView(effect: UIBlurEffect(style: .systemChromeMaterialDark))
    private let titleLabel = UILabel()
    private let badgeLabel = UILabel()
    private let resetButton = UIButton(type: .system)
    private let hideButton = UIButton(type: .system)
    private let typeSegment = UISegmentedControl(items: ScanValueType.allCases.map(\.shortLabel))
    private let valueField = UITextField()
    private let primaryScanButton = UIButton(type: .system)
    private let spinner = UIActivityIndicatorView(style: .medium)
    private let refineRow = UIStackView()
    private var refineButtons: [(ScanCompareMode, UIButton)] = []
    private let statusLabel = UILabel()
    private let tableView = UITableView(frame: .zero, style: .plain)
    private let emptyLabel = UILabel()
    private let footerLabel = UILabel()

    init(session: CheatScannerSession) {
        self.session = session
        super.init(nibName: nil, bundle: nil)
        modalPresentationStyle = .overFullScreen
        modalTransitionStyle = .crossDissolve
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        setupViews()
        syncUI()
    }

    private func setupViews() {
        view.backgroundColor = .clear
        backdropView.backgroundColor = UIColor(white: 0, alpha: 0.48)
        backdropView.translatesAutoresizingMaskIntoConstraints = false
        let tap = UITapGestureRecognizer(target: self, action: #selector(handleBackdropTap))
        backdropView.addGestureRecognizer(tap)
        view.addSubview(backdropView)

        cardView.translatesAutoresizingMaskIntoConstraints = false
        cardView.layer.cornerRadius = 18
        cardView.layer.masksToBounds = true
        cardView.layer.borderWidth = 1
        cardView.layer.borderColor = UIColor(white: 1, alpha: 0.14).cgColor
        view.addSubview(cardView)

        let content = cardView.contentView
        titleLabel.font = .systemFont(ofSize: 16, weight: .bold)
        titleLabel.textColor = .white
        titleLabel.setContentCompressionResistancePriority(.required, for: .horizontal)

        badgeLabel.font = .monospacedDigitSystemFont(ofSize: 11, weight: .semibold)
        badgeLabel.textColor = UIColor(red: 0.96, green: 0.93, blue: 0.86, alpha: 0.92)
        badgeLabel.backgroundColor = UIColor(white: 1, alpha: 0.1)
        badgeLabel.layer.cornerRadius = 8
        badgeLabel.layer.masksToBounds = true
        badgeLabel.textAlignment = .center

        configureCompactPill(resetButton, title: text.tResetButton, filled: false)
        resetButton.addTarget(self, action: #selector(onReset), for: .touchUpInside)
        resetButton.accessibilityIdentifier = "scanner.reset"

        configureCompactPill(hideButton, title: text.tHideButton, filled: false)
        hideButton.addTarget(self, action: #selector(onHide), for: .touchUpInside)
        hideButton.accessibilityIdentifier = "scanner.hide"

        let headerSpacer = UIView()
        let headerRow = UIStackView(arrangedSubviews: [titleLabel, badgeLabel, headerSpacer, resetButton, hideButton])
        headerRow.axis = .horizontal
        headerRow.alignment = .center
        headerRow.spacing = 8

        typeSegment.selectedSegmentTintColor = UIColor(red: 0.96, green: 0.93, blue: 0.86, alpha: 1)
        typeSegment.setTitleTextAttributes([.foregroundColor: UIColor(white: 0.86, alpha: 1), .font: UIFont.monospacedSystemFont(ofSize: 12, weight: .semibold)], for: .normal)
        typeSegment.setTitleTextAttributes([.foregroundColor: UIColor(white: 0.08, alpha: 1), .font: UIFont.monospacedSystemFont(ofSize: 12, weight: .bold)], for: .selected)
        typeSegment.addTarget(self, action: #selector(onTypeChanged), for: .valueChanged)
        typeSegment.accessibilityIdentifier = "scanner.type"

        valueField.backgroundColor = UIColor(white: 1, alpha: 0.1)
        valueField.textColor = .white
        valueField.tintColor = UIColor(red: 0.96, green: 0.93, blue: 0.86, alpha: 1)
        valueField.font = .monospacedDigitSystemFont(ofSize: 14, weight: .medium)
        valueField.layer.cornerRadius = 10
        valueField.layer.borderWidth = 1
        valueField.layer.borderColor = UIColor(white: 1, alpha: 0.14).cgColor
        valueField.autocorrectionType = .no
        valueField.autocapitalizationType = .none
        valueField.keyboardType = .numbersAndPunctuation
        valueField.returnKeyType = .search
        valueField.clearButtonMode = .whileEditing
        valueField.leftView = UIView(frame: CGRect(x: 0, y: 0, width: 10, height: 1))
        valueField.leftViewMode = .always
        valueField.delegate = self
        valueField.attributedPlaceholder = NSAttributedString(
            string: text.tValuePlaceholder,
            attributes: [.foregroundColor: UIColor(white: 1, alpha: 0.4)]
        )
        valueField.addTarget(self, action: #selector(onValueChanged), for: .editingChanged)
        valueField.accessibilityIdentifier = "scanner.input"

        configureCompactPill(primaryScanButton, title: text.tFirstScanButton, filled: true)
        primaryScanButton.addTarget(self, action: #selector(onPrimaryScan), for: .touchUpInside)
        primaryScanButton.setContentCompressionResistancePriority(.required, for: .horizontal)
        primaryScanButton.accessibilityIdentifier = "scanner.primary"

        spinner.color = UIColor(red: 0.96, green: 0.93, blue: 0.86, alpha: 1)
        spinner.hidesWhenStopped = true

        let inputRow = UIStackView(arrangedSubviews: [valueField, primaryScanButton, spinner])
        inputRow.axis = .horizontal
        inputRow.alignment = .center
        inputRow.spacing = 8

        refineRow.axis = .horizontal
        refineRow.distribution = .fillEqually
        refineRow.spacing = 6
        let modes: [(ScanCompareMode, String)] = [
            (.increased, text.tIncreasedButton),
            (.decreased, text.tDecreasedButton),
            (.changed, text.tChangedButton),
            (.unchanged, text.tUnchangedButton),
        ]
        for (mode, title) in modes {
            let btn = UIButton(type: .system)
            configureCompactPill(btn, title: title, filled: false)
            btn.tag = Int(mode.rawValue)
            btn.addTarget(self, action: #selector(onRefineMode(_:)), for: .touchUpInside)
            refineRow.addArrangedSubview(btn)
            refineButtons.append((mode, btn))
        }

        statusLabel.font = .systemFont(ofSize: 12, weight: .medium)
        statusLabel.numberOfLines = 2
        statusLabel.textColor = UIColor(white: 1, alpha: 0.78)

        tableView.backgroundColor = .clear
        tableView.separatorColor = UIColor(white: 1, alpha: 0.08)
        tableView.separatorInset = UIEdgeInsets(top: 0, left: 10, bottom: 0, right: 10)
        tableView.dataSource = self
        tableView.delegate = self
        tableView.keyboardDismissMode = .onDrag
        tableView.rowHeight = 46
        tableView.register(UITableViewCell.self, forCellReuseIdentifier: "HitCell")

        emptyLabel.font = .systemFont(ofSize: 13, weight: .regular)
        emptyLabel.textColor = UIColor(white: 1, alpha: 0.58)
        emptyLabel.textAlignment = .center
        emptyLabel.numberOfLines = 0
        emptyLabel.translatesAutoresizingMaskIntoConstraints = false
        tableView.addSubview(emptyLabel)

        footerLabel.font = .systemFont(ofSize: 11, weight: .medium)
        footerLabel.textColor = UIColor(white: 1, alpha: 0.55)
        footerLabel.textAlignment = .center
        footerLabel.numberOfLines = 2

        let topStack = UIStackView(arrangedSubviews: [headerRow, typeSegment, inputRow, refineRow, statusLabel])
        topStack.axis = .vertical
        topStack.spacing = 8
        topStack.translatesAutoresizingMaskIntoConstraints = false

        tableView.translatesAutoresizingMaskIntoConstraints = false
        content.addSubview(topStack)
        content.addSubview(tableView)

        let preferredHeight = cardView.heightAnchor.constraint(equalToConstant: 460)
        preferredHeight.priority = .defaultHigh
        let preferredWidth = cardView.widthAnchor.constraint(equalToConstant: 520)
        preferredWidth.priority = .defaultHigh

        NSLayoutConstraint.activate([
            backdropView.topAnchor.constraint(equalTo: view.topAnchor),
            backdropView.bottomAnchor.constraint(equalTo: view.bottomAnchor),
            backdropView.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            backdropView.trailingAnchor.constraint(equalTo: view.trailingAnchor),

            cardView.centerXAnchor.constraint(equalTo: view.safeAreaLayoutGuide.centerXAnchor),
            cardView.topAnchor.constraint(greaterThanOrEqualTo: view.safeAreaLayoutGuide.topAnchor, constant: 10),
            cardView.bottomAnchor.constraint(lessThanOrEqualTo: view.keyboardLayoutGuide.topAnchor, constant: -10),
            cardView.leadingAnchor.constraint(greaterThanOrEqualTo: view.safeAreaLayoutGuide.leadingAnchor, constant: 14),
            cardView.trailingAnchor.constraint(lessThanOrEqualTo: view.safeAreaLayoutGuide.trailingAnchor, constant: -14),
            preferredWidth,
            preferredHeight,

            valueField.heightAnchor.constraint(equalToConstant: 36),
            primaryScanButton.heightAnchor.constraint(equalToConstant: 36),
            typeSegment.heightAnchor.constraint(equalToConstant: 30),

            topStack.topAnchor.constraint(equalTo: content.topAnchor, constant: 14),
            topStack.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 14),
            topStack.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -14),

            tableView.topAnchor.constraint(equalTo: topStack.bottomAnchor, constant: 8),
            tableView.leadingAnchor.constraint(equalTo: content.leadingAnchor, constant: 8),
            tableView.trailingAnchor.constraint(equalTo: content.trailingAnchor, constant: -8),
            tableView.bottomAnchor.constraint(equalTo: content.bottomAnchor, constant: -10),

            emptyLabel.centerXAnchor.constraint(equalTo: tableView.frameLayoutGuide.centerXAnchor),
            emptyLabel.centerYAnchor.constraint(equalTo: tableView.frameLayoutGuide.centerYAnchor),
            emptyLabel.widthAnchor.constraint(lessThanOrEqualTo: tableView.frameLayoutGuide.widthAnchor, constant: -24),
        ])

        let centerY = cardView.centerYAnchor.constraint(equalTo: view.safeAreaLayoutGuide.centerYAnchor)
        centerY.priority = .defaultLow
        centerY.isActive = true
    }

    private func configureCompactPill(_ button: UIButton, title: String, filled: Bool) {
        var cfg = filled ? UIButton.Configuration.filled() : UIButton.Configuration.tinted()
        cfg.title = title
        cfg.cornerStyle = .capsule
        cfg.contentInsets = NSDirectionalEdgeInsets(top: 6, leading: 12, bottom: 6, trailing: 12)
        if filled {
            cfg.baseBackgroundColor = UIColor(red: 0.96, green: 0.93, blue: 0.86, alpha: 1)
            cfg.baseForegroundColor = UIColor(white: 0.08, alpha: 1)
        } else {
            cfg.baseBackgroundColor = UIColor(white: 1, alpha: 0.14)
            cfg.baseForegroundColor = .white
        }
        cfg.titleTextAttributesTransformer = UIConfigurationTextAttributesTransformer { incoming in
            var out = incoming
            out.font = UIFont.systemFont(ofSize: 12, weight: .semibold)
            return out
        }
        button.configuration = cfg
    }

    func syncUI() {
        guard isViewLoaded else { return }
        text = CheatsMenuTextPayload.current()
        titleLabel.text = text.tScannerTitle
        if session.hasActiveScan {
            let hitsText = CheatsMenuTextPayload.format(text.tHitsSummary, String(session.totalHits))
            badgeLabel.text = "  \(session.selectedType.shortLabel) · \(hitsText)  "
            badgeLabel.isHidden = false
        } else {
            badgeLabel.text = "  \(session.selectedType.shortLabel)  "
            badgeLabel.isHidden = false
        }

        if let idx = ScanValueType.allCases.firstIndex(of: session.selectedType) {
            typeSegment.selectedSegmentIndex = idx
        }
        typeSegment.isEnabled = !session.hasActiveScan && !session.isSearching
        if valueField.text != session.valueInput {
            valueField.text = session.valueInput
        }
        valueField.isEnabled = !session.isSearching
        primaryScanButton.isEnabled = !session.isSearching
        var pCfg = primaryScanButton.configuration
        pCfg?.title = session.hasActiveScan ? text.tEqualsButton : text.tFirstScanButton
        primaryScanButton.configuration = pCfg

        refineRow.isHidden = !session.hasActiveScan
        for (_, btn) in refineButtons {
            btn.isEnabled = session.hasActiveScan && !session.isSearching
        }
        resetButton.isHidden = !session.hasActiveScan
        resetButton.isEnabled = !session.isSearching

        if session.isSearching {
            spinner.startAnimating()
        } else {
            spinner.stopAnimating()
        }

        if let msg = session.statusMessage, !msg.isEmpty {
            statusLabel.text = msg
            statusLabel.textColor = session.statusIsError
                ? UIColor(red: 1.0, green: 0.45, blue: 0.42, alpha: 1)
                : UIColor(red: 0.62, green: 0.92, blue: 0.68, alpha: 1)
            statusLabel.isHidden = false
        } else {
            statusLabel.text = nil
            statusLabel.isHidden = true
        }

        if session.hits.isEmpty {
            emptyLabel.isHidden = false
            emptyLabel.text = session.hasActiveScan ? text.tNoMatches : text.tEmptyPrompt
        } else {
            emptyLabel.isHidden = true
        }

        if session.totalHits > UInt64(session.hits.count), !session.hits.isEmpty {
            footerLabel.text = CheatsMenuTextPayload.format(text.tHitsCappedNotice, String(session.hits.count), String(session.totalHits))
            footerLabel.frame = CGRect(x: 0, y: 0, width: tableView.bounds.width, height: 34)
            tableView.tableFooterView = footerLabel
        } else {
            tableView.tableFooterView = nil
        }

        tableView.reloadData()
    }

    @objc private func handleBackdropTap() {
        view.endEditing(true)
        session.hidePanel()
    }

    @objc private func onHide() {
        view.endEditing(true)
        session.hidePanel()
    }

    @objc private func onReset() {
        view.endEditing(true)
        session.reset()
    }

    @objc private func onTypeChanged() {
        let idx = typeSegment.selectedSegmentIndex
        guard idx >= 0 && idx < ScanValueType.allCases.count else { return }
        session.setType(ScanValueType.allCases[idx])
    }

    @objc private func onValueChanged() {
        session.valueInput = valueField.text ?? ""
    }

    @objc private func onPrimaryScan() {
        view.endEditing(true)
        let input = valueField.text ?? ""
        if session.hasActiveScan {
            session.refineScan(mode: .eq, rawText: input, text: text)
        } else {
            session.startInitialScan(rawText: input, text: text)
        }
    }

    @objc private func onRefineMode(_ sender: UIButton) {
        view.endEditing(true)
        guard let mode = ScanCompareMode(rawValue: Int32(sender.tag)) else { return }
        session.refineScan(mode: mode, rawText: valueField.text ?? "", text: text)
    }

    func textFieldShouldReturn(_ textField: UITextField) -> Bool {
        onPrimaryScan()
        return true
    }

    // MARK: - UITableViewDataSource & Delegate

    func tableView(_ tableView: UITableView, numberOfRowsInSection section: Int) -> Int {
        session.hits.count
    }

    func tableView(_ tableView: UITableView, cellForRowAt indexPath: IndexPath) -> UITableViewCell {
        let cell = tableView.dequeueReusableCell(withIdentifier: "HitCell", for: indexPath)
        cell.backgroundColor = .clear
        cell.selectionStyle = .none
        let hit = session.hits[indexPath.row]

        var content = UIListContentConfiguration.subtitleCell()
        content.text = hit.addressText
        content.textProperties.font = .monospacedSystemFont(ofSize: 13, weight: .semibold)
        content.textProperties.color = .white
        content.secondaryText = hit.valueText
        content.secondaryTextProperties.font = .monospacedDigitSystemFont(ofSize: 12, weight: .medium)
        content.secondaryTextProperties.color = UIColor(red: 0.96, green: 0.93, blue: 0.86, alpha: 0.85)
        cell.contentConfiguration = content

        let modBtn = UIButton(type: .system)
        configureCompactPill(modBtn, title: text.tModifyAction, filled: false)
        modBtn.tag = indexPath.row
        modBtn.addTarget(self, action: #selector(onModifyHit(_:)), for: .touchUpInside)

        let saveBtn = UIButton(type: .system)
        configureCompactPill(saveBtn, title: text.tSaveAction, filled: true)
        saveBtn.tag = indexPath.row
        saveBtn.isEnabled = session.canSaveCheat()
        saveBtn.addTarget(self, action: #selector(onSaveHit(_:)), for: .touchUpInside)

        let accessory = UIStackView(arrangedSubviews: [modBtn, saveBtn])
        accessory.axis = .horizontal
        accessory.spacing = 6
        let size = accessory.systemLayoutSizeFitting(UIView.layoutFittingCompressedSize)
        accessory.frame = CGRect(origin: .zero, size: size)
        cell.accessoryView = accessory
        return cell
    }

    @objc private func onModifyHit(_ sender: UIButton) {
        let row = sender.tag
        guard row >= 0 && row < session.hits.count else { return }
        let hit = session.hits[row]
        let alert = UIAlertController(
            title: text.tModifyTitle,
            message: CheatsMenuTextPayload.format(text.tModifyMessage, hit.addressText),
            preferredStyle: .alert
        )
        alert.addTextField { tf in
            tf.text = hit.valueText
            tf.keyboardType = .numbersAndPunctuation
            tf.clearButtonMode = .whileEditing
        }
        alert.addAction(UIAlertAction(title: text.tCancelAction, style: .cancel))
        alert.addAction(UIAlertAction(title: text.tConfirmAction, style: .default) { [weak self, weak alert] _ in
            guard let self, let val = alert?.textFields?.first?.text else { return }
            _ = self.session.writeHit(at: row, rawText: val, text: self.text)
        })
        present(alert, animated: true)
    }

    @objc private func onSaveHit(_ sender: UIButton) {
        let row = sender.tag
        guard row >= 0 && row < session.hits.count else { return }
        let hit = session.hits[row]
        let bid = session.buildID()
        let msg = bid.isEmpty ? hit.addressText : CheatsMenuTextPayload.format(text.tSaveMessage, bid)
        let alert = UIAlertController(title: text.tSaveTitle, message: msg, preferredStyle: .alert)
        alert.addTextField { [weak self] tf in
            guard let self else { return }
            tf.placeholder = self.text.tCheatNamePlaceholder
            tf.text = CheatsMenuTextPayload.format(self.text.tDefaultCheatName, hit.addressText)
            tf.clearButtonMode = .whileEditing
        }
        alert.addTextField { tf in
            tf.text = hit.valueText
            tf.keyboardType = .numbersAndPunctuation
            tf.clearButtonMode = .whileEditing
        }
        alert.addAction(UIAlertAction(title: text.tCancelAction, style: .cancel))
        alert.addAction(UIAlertAction(title: text.tSaveConfirmAction, style: .default) { [weak self, weak alert] _ in
            guard let self else { return }
            let name = alert?.textFields?.first?.text ?? ""
            let val = alert?.textFields?.dropFirst().first?.text
            _ = self.session.saveHitAsCheat(at: row, name: name, rawText: val, text: self.text)
        })
        present(alert, animated: true)
    }
}

@_cdecl("dm_cheat_scanner_teardown")
public func dmCheatScannerTeardown() {
    if Thread.isMainThread {
        CheatScannerSession.shared.teardown()
    } else {
        DispatchQueue.main.async {
            CheatScannerSession.shared.teardown()
        }
    }
}
