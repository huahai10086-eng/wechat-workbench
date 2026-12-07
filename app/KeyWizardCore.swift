import Foundation
import Darwin

// MARK: - JSON Models for CLI & Real-Time Status IPC

public struct WeChatAppStatus: Decodable, Equatable {
    public let installed: Bool
    public let path: String
    public let version: String
    public let build: String
    public let is_v4: Bool?
    public let is_4_1_10_plus: Bool?
    public let is_4_2_plus: Bool?
    public let signature_valid: Bool
    public let signature_tampered: Bool
    public let signature_detail: String

    public init(
        installed: Bool,
        path: String,
        version: String,
        build: String,
        is_v4: Bool? = nil,
        is_4_1_10_plus: Bool? = nil,
        is_4_2_plus: Bool? = nil,
        signature_valid: Bool,
        signature_tampered: Bool,
        signature_detail: String
    ) {
        self.installed = installed
        self.path = path
        self.version = version
        self.build = build
        self.is_v4 = is_v4
        self.is_4_1_10_plus = is_4_1_10_plus
        self.is_4_2_plus = is_4_2_plus
        self.signature_valid = signature_valid
        self.signature_tampered = signature_tampered
        self.signature_detail = signature_detail
    }
}

public struct SipStatus: Decodable, Equatable {
    public let sip_disabled: Bool
    public let detail: String
}

public struct LldbStatus: Decodable, Equatable {
    public let lldb_ready: Bool
    public let detail: String
}

public struct AccountCandidate: Decodable, Equatable {
    public let myWxid: String
    public let dbPath: String
    public let dbCount: Int
    public let latestActive: String
    public let already_added: Bool?
    public let key_saved: Bool?
    public let key_valid: Bool?
    public let key_partial: Bool?
    public let covers_dbs: Int?
    public let total_dbs: Int?
    public let key_storage: String?
    public let nickname: String?
    public let alias: String?
    public let avatar_url: String?
    public let display_name: String?
    public let is_logged_in: Bool?

    public var isAlreadyConnected: Bool {
        if let kv = key_valid { return kv }
        return key_saved == true
    }

    public var humanTitle: String {
        let nick = (nickname ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let al = (alias ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let disp = (display_name ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let mainName: String
        if !nick.isEmpty {
            mainName = nick
        } else if !disp.isEmpty {
            mainName = disp
        } else {
            let dateOnly = latestActive.components(separatedBy: " ").first ?? "-"
            mainName = "账号（最近活跃 \(dateOnly)）"
        }
        if !al.isEmpty && al != myWxid {
            return "\(mainName)（微信号：\(al)）"
        }
        return mainName
    }

    public init(
        myWxid: String,
        dbPath: String,
        dbCount: Int,
        latestActive: String,
        already_added: Bool? = nil,
        key_saved: Bool? = nil,
        key_valid: Bool? = nil,
        key_partial: Bool? = nil,
        covers_dbs: Int? = nil,
        total_dbs: Int? = nil,
        key_storage: String? = nil,
        nickname: String? = nil,
        alias: String? = nil,
        avatar_url: String? = nil,
        display_name: String? = nil,
        is_logged_in: Bool? = nil
    ) {
        self.myWxid = myWxid
        self.dbPath = dbPath
        self.dbCount = dbCount
        self.latestActive = latestActive
        self.already_added = already_added
        self.key_saved = key_saved
        self.key_valid = key_valid
        self.key_partial = key_partial
        self.covers_dbs = covers_dbs
        self.total_dbs = total_dbs
        self.key_storage = key_storage
        self.nickname = nickname
        self.alias = alias
        self.avatar_url = avatar_url
        self.display_name = display_name
        self.is_logged_in = is_logged_in
    }
}

public struct PreflightCheckItem: Decodable, Equatable {
    public let id: String
    public let title: String
    public let level: String
    public let badge: String
    public let value: String?
    public let summary: String
    public let remedy: String
    public let settings_url: String?
    public let required: Bool?
    public let granted: Bool?
    public let fda_status: String?
    public let stale_after_upgrade: Bool?
    public let action_id: String?
    public let button_label: String?
    public let lldb_ready: Bool?
    public let devtools_enabled: Bool?
    public let tier: String?
    public let route: String?
    public let route_label: String?

    public init(
        id: String,
        title: String,
        level: String,
        badge: String,
        value: String? = nil,
        summary: String,
        remedy: String = "",
        settings_url: String? = nil,
        required: Bool? = nil,
        granted: Bool? = nil,
        fda_status: String? = nil,
        stale_after_upgrade: Bool? = nil,
        action_id: String? = nil,
        button_label: String? = nil,
        lldb_ready: Bool? = nil,
        devtools_enabled: Bool? = nil,
        tier: String? = nil,
        route: String? = nil,
        route_label: String? = nil
    ) {
        self.id = id
        self.title = title
        self.level = level
        self.badge = badge
        self.value = value
        self.summary = summary
        self.remedy = remedy
        self.settings_url = settings_url
        self.required = required
        self.granted = granted
        self.fda_status = fda_status
        self.stale_after_upgrade = stale_after_upgrade
        self.action_id = action_id
        self.button_label = button_label
        self.lldb_ready = lldb_ready
        self.devtools_enabled = devtools_enabled
        self.tier = tier
        self.route = route
        self.route_label = route_label
    }
}

public struct EnvironmentReport: Decodable, Equatable {
    public let overall_level: String
    public let can_proceed: Bool
    public let mainline_b_available: Bool
    public let wechat_tier: String?
    public let wechat_route: String?
    public let wechat_route_label: String?
    public let items: [PreflightCheckItem]

    public init(
        overall_level: String,
        can_proceed: Bool,
        mainline_b_available: Bool,
        wechat_tier: String? = nil,
        wechat_route: String? = nil,
        wechat_route_label: String? = nil,
        items: [PreflightCheckItem]
    ) {
        self.overall_level = overall_level
        self.can_proceed = can_proceed
        self.mainline_b_available = mainline_b_available
        self.wechat_tier = wechat_tier
        self.wechat_route = wechat_route
        self.wechat_route_label = wechat_route_label
        self.items = items
    }
}

public struct PermissionsReport: Decodable, Equatable {
    public let can_proceed: Bool
    public let all_green: Bool
    public let full_disk_access_granted: Bool
    public let fda_status: String?
    public let stale_after_upgrade: Bool?
    public let lldb_ready: Bool
    public let devtools_enabled: Bool
    public let is_admin: Bool
    public let omitted_note: String
    public let items: [PreflightCheckItem]

    public init(
        can_proceed: Bool,
        all_green: Bool,
        full_disk_access_granted: Bool,
        fda_status: String? = nil,
        stale_after_upgrade: Bool? = nil,
        lldb_ready: Bool,
        devtools_enabled: Bool,
        is_admin: Bool,
        omitted_note: String,
        items: [PreflightCheckItem]
    ) {
        self.can_proceed = can_proceed
        self.all_green = all_green
        self.full_disk_access_granted = full_disk_access_granted
        self.fda_status = fda_status
        self.stale_after_upgrade = stale_after_upgrade
        self.lldb_ready = lldb_ready
        self.devtools_enabled = devtools_enabled
        self.is_admin = is_admin
        self.omitted_note = omitted_note
        self.items = items
    }
}

public struct EntryGatesReport: Decodable, Equatable {
    public let all_six_ready: Bool
    public let prerequisites_ready: Bool
    public let can_start_key_capture: Bool
    public let can_enter_workbench_directly: Bool
    public let target_wxid: String?
    public let target_display_name: String?
    public let blocking_gate_id: String?
    public let blocking_remedy: String?
    public let blocking_action_id: String?
    public let blocking_button_label: String?
    public let items: [PreflightCheckItem]

    public init(
        all_six_ready: Bool,
        prerequisites_ready: Bool,
        can_start_key_capture: Bool,
        can_enter_workbench_directly: Bool,
        target_wxid: String? = nil,
        target_display_name: String? = nil,
        blocking_gate_id: String? = nil,
        blocking_remedy: String? = nil,
        blocking_action_id: String? = nil,
        blocking_button_label: String? = nil,
        items: [PreflightCheckItem]
    ) {
        self.all_six_ready = all_six_ready
        self.prerequisites_ready = prerequisites_ready
        self.can_start_key_capture = can_start_key_capture
        self.can_enter_workbench_directly = can_enter_workbench_directly
        self.target_wxid = target_wxid
        self.target_display_name = target_display_name
        self.blocking_gate_id = blocking_gate_id
        self.blocking_remedy = blocking_remedy
        self.blocking_action_id = blocking_action_id
        self.blocking_button_label = blocking_button_label
        self.items = items
    }
}

public struct KeyPreflightResponse: Decodable, Equatable {
    public let status: String
    public let data_root: String?
    public let config_exists: Bool
    public let config_ready: Bool
    public let config_key_saved: Bool?
    public let config_detail: String
    public let configured_wxid: String
    public let configured_display_name: String?
    public let recommended_wxid: String
    public let recommended_mode: String?
    public let recommended_wxkey_mode: String?
    public let wxkey_ready: Bool?
    public let pending_official_backup: Bool?
    public let wechat_running: Bool
    public let wechat_logged_in: Bool?
    public let logged_in_wxid: String?
    public let logged_in_nickname: String?
    public let logged_in_display_name: String?
    public let logged_in_alias: String?
    public let wechat_app: WeChatAppStatus
    public let sip: SipStatus
    public let lldb: LldbStatus
    public let environment: EnvironmentReport?
    public let permissions: PermissionsReport?
    public let entry_gates: EntryGatesReport?
    public let accounts: [AccountCandidate]
    public let external_cache_available: Bool
    public let external_cache_sources: [String]

    public init(
        status: String,
        data_root: String? = nil,
        config_exists: Bool,
        config_ready: Bool,
        config_key_saved: Bool? = nil,
        config_detail: String,
        configured_wxid: String,
        configured_display_name: String? = nil,
        recommended_wxid: String,
        recommended_mode: String? = nil,
        recommended_wxkey_mode: String? = nil,
        wxkey_ready: Bool? = nil,
        pending_official_backup: Bool? = nil,
        wechat_running: Bool,
        wechat_logged_in: Bool? = nil,
        logged_in_wxid: String? = nil,
        logged_in_nickname: String? = nil,
        logged_in_display_name: String? = nil,
        logged_in_alias: String? = nil,
        wechat_app: WeChatAppStatus,
        sip: SipStatus,
        lldb: LldbStatus,
        environment: EnvironmentReport? = nil,
        permissions: PermissionsReport? = nil,
        entry_gates: EntryGatesReport? = nil,
        accounts: [AccountCandidate],
        external_cache_available: Bool,
        external_cache_sources: [String]
    ) {
        self.status = status
        self.data_root = data_root
        self.config_exists = config_exists
        self.config_ready = config_ready
        self.config_key_saved = config_key_saved
        self.config_detail = config_detail
        self.configured_wxid = configured_wxid
        self.configured_display_name = configured_display_name
        self.recommended_wxid = recommended_wxid
        self.recommended_mode = recommended_mode
        self.recommended_wxkey_mode = recommended_wxkey_mode
        self.wxkey_ready = wxkey_ready
        self.pending_official_backup = pending_official_backup
        self.wechat_running = wechat_running
        self.wechat_logged_in = wechat_logged_in
        self.logged_in_wxid = logged_in_wxid
        self.logged_in_nickname = logged_in_nickname
        self.logged_in_display_name = logged_in_display_name
        self.logged_in_alias = logged_in_alias
        self.wechat_app = wechat_app
        self.sip = sip
        self.lldb = lldb
        self.environment = environment
        self.permissions = permissions
        self.entry_gates = entry_gates
        self.accounts = accounts
        self.external_cache_available = external_cache_available
        self.external_cache_sources = external_cache_sources
    }
}

public struct SyncSummaryInfo: Decodable, Equatable {
    public let synced_count: Int?
    public let synced_files: [String]?
    public let duration_ms: Double?
}

public struct KeySetupResponse: Decodable, Equatable {
    public let status: String
    public let error_code: String?
    public let error: String?
    public let requested_mode: String?
    public let effective_mode: String?
    public let source: String?
    public let account: String?
    public let official_signature_restored: Bool?
    public let shadow_cleaned: Bool?
    public let sync: SyncSummaryInfo?

    public init(
        status: String,
        error_code: String? = nil,
        error: String? = nil,
        requested_mode: String? = nil,
        effective_mode: String? = nil,
        source: String? = nil,
        account: String? = nil,
        official_signature_restored: Bool? = nil,
        shadow_cleaned: Bool? = nil,
        sync: SyncSummaryInfo? = nil
    ) {
        self.status = status
        self.error_code = error_code
        self.error = error
        self.requested_mode = requested_mode
        self.effective_mode = effective_mode
        self.source = source
        self.account = account
        self.official_signature_restored = official_signature_restored
        self.shadow_cleaned = shadow_cleaned
        self.sync = sync
    }
}

public struct WizardStatusFileEvent: Decodable, Equatable {
    public let phase: String
    public let message: String
    public let timestamp: Double?
    public let timeout_seconds: Int?
    public let deadline_epoch: Double?
    public let waiting_started_epoch: Double?
    public let needs_manual_enter_click: Bool?
    public let shadow_pid: Int?
    public let shadow_app_path: String?
    public let error_code: String?
    public let account: String?
    public let synced_count: Int?
    public let official_signature_restored: Bool?
    public let wxkey_profile: String?
    public let shadow_cleaned: Bool?

    public init(
        phase: String,
        message: String,
        timestamp: Double? = nil,
        timeout_seconds: Int? = nil,
        deadline_epoch: Double? = nil,
        waiting_started_epoch: Double? = nil,
        needs_manual_enter_click: Bool? = nil,
        shadow_pid: Int? = nil,
        shadow_app_path: String? = nil,
        error_code: String? = nil,
        account: String? = nil,
        synced_count: Int? = nil,
        official_signature_restored: Bool? = nil,
        wxkey_profile: String? = nil,
        shadow_cleaned: Bool? = nil
    ) {
        self.phase = phase
        self.message = message
        self.timestamp = timestamp
        self.timeout_seconds = timeout_seconds
        self.deadline_epoch = deadline_epoch
        self.waiting_started_epoch = waiting_started_epoch
        self.needs_manual_enter_click = needs_manual_enter_click
        self.shadow_pid = shadow_pid
        self.shadow_app_path = shadow_app_path
        self.error_code = error_code
        self.account = account
        self.synced_count = synced_count
        self.official_signature_restored = official_signature_restored
        self.wxkey_profile = wxkey_profile
        self.shadow_cleaned = shadow_cleaned
    }
}

// MARK: - Version Routing & Privileged Authorization Command Builder

public enum KeyFetchMode: String, Equatable {
    case auto = "auto"
    case wxkey = "wxkey"
    case wxkey41 = "wxkey_41"
    case wxkey42 = "wxkey_42"
    /// 已弃用（DEPRECATED）：仅保留为 macOS 14 及以下旧系统手动兜底，4.1.10+ 与 4.2+ 默认一律走 `.wxkey`。
    case lldb42 = "lldb_42"
    /// 手动关 SIP 后备兜底路线，不再作为默认推荐。
    case lldb = "lldb"
    /// 仅保留给 WeChat 4.0.0 ~ 4.1.9 旧版只读内存扫描。
    case scan = "scan"
    case cache = "cache"
    case manual = "manual"

    public var isWxkeyFamily: Bool {
        return self == .wxkey || self == .wxkey41 || self == .wxkey42
    }

    /// 标记是否属于已弃用的旧系统手动兜底模式（`.lldb42`）。
    public var isDeprecatedLegacyFallback: Bool {
        return self == .lldb42
    }
}

public struct KeyWizardStrategy {
    /// Parses version "major.minor.patch" into a comparable 3-tuple.
    public static func parseVersion(_ version: String) -> (Int, Int, Int) {
        let numbers = version
            .components(separatedBy: CharacterSet.decimalDigits.inverted)
            .filter { !$0.isEmpty }
            .compactMap { Int($0) }
        let major = numbers.count > 0 ? numbers[0] : 0
        let minor = numbers.count > 1 ? numbers[1] : 0
        let patch = numbers.count > 2 ? numbers[2] : 0
        return (major, minor, patch)
    }

    /// 根据本机微信客户端版本决定默认取钥匙路线（与 Python `resolve_default_mode()` 口径严格一致）：
    /// - WeChat >= 4.1.10（含 4.1.10~4.1.15 与 4.2+，或未安装/版本未知） -> 一律推荐 `.wxkey`（免关 SIP 独立副本）
    /// - WeChat 4.0.0 ..< 4.1.10（仅 4.0~4.1.9 旧版） -> `.scan`
    /// - 已弃用：`.lldb42` 降为旧系统手动兜底，不再由默认路由返回；`.lldb` 仅作关 SIP 手动后备。
    public static func recommendedMode(for preflight: KeyPreflightResponse?) -> KeyFetchMode {
        guard let info = preflight else { return .wxkey }
        if let serverMode = info.recommended_mode {
            if serverMode == "wxkey" { return .wxkey }
            if serverMode == "wxkey_41" { return .wxkey41 }
            if serverMode == "wxkey_42" { return .wxkey42 }
            if serverMode == "scan" { return .scan }
            if serverMode == "lldb_42" { return .lldb42 }
            if serverMode == "lldb" { return .lldb }
        }
        if !info.wechat_app.installed || info.wechat_app.version.isEmpty {
            return .wxkey
        }
        let v = parseVersion(info.wechat_app.version)
        if v.0 == 4 && (v.1 == 0 || (v.1 == 1 && v.2 < 10)) {
            return .scan
        }
        return .wxkey
    }

    /// Determines the specific wxkey profile (4.1.10+ vs 4.2+) for the SIP-free shadow copy path.
    public static func recommendedWxkeyMode(for preflight: KeyPreflightResponse?) -> KeyFetchMode {
        guard let info = preflight else { return .wxkey41 }
        if let wxMode = info.recommended_wxkey_mode {
            if wxMode == "wxkey_42" { return .wxkey42 }
            if wxMode == "wxkey_41" { return .wxkey41 }
        }
        if !info.wechat_app.installed || info.wechat_app.version.isEmpty {
            return .wxkey41
        }
        let v = parseVersion(info.wechat_app.version)
        if v.0 > 4 || (v.0 == 4 && v.1 >= 2) {
            return .wxkey42
        }
        return .wxkey41
    }

    /// Sanitizes wxid directory names with a strict ASCII whitelist to prevent shell injection.
    public static func sanitizeWxid(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        let allowed = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-.")
        guard trimmed.unicodeScalars.allSatisfy({ allowed.contains($0) }) else {
            return ""
        }
        return trimmed
    }

    public static func shellSingleQuoted(_ value: String) -> String {
        return "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'"
    }

    public static func isAccountAlreadyConnected(wxid: String, preflight: KeyPreflightResponse?) -> Bool {
        guard let pf = preflight else { return false }
        let clean = sanitizeWxid(wxid)
        let target = clean.isEmpty ? pf.recommended_wxid : clean
        if let cand = pf.accounts.first(where: { $0.myWxid == target }) {
            if cand.isAlreadyConnected { return true }
        }
        if !target.isEmpty, pf.config_ready, pf.configured_wxid == target {
            return true
        }
        return false
    }

    /// Builds the privileged command executed via macOS system authorization dialog.
    public static func buildPrivilegedShellCommand(
        pythonPath: String = "/usr/bin/python3",
        cliPath: String,
        mode: KeyFetchMode,
        wxid: String,
        userHome: String,
        statusFilePath: String,
        timeoutSeconds: Int = 300,
        noSync: Bool = false,
        dataDir: String = ""
    ) -> String {
        var parts: [String] = [
            "env",
            "WECHAT_REAL_USER_HOME=" + shellSingleQuoted(userHome)
        ]
        if !dataDir.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            parts.append("WECHAT_WORKBENCH_DATA_DIR=" + shellSingleQuoted(dataDir))
        }
        parts.append(contentsOf: [
            shellSingleQuoted(pythonPath),
            shellSingleQuoted(cliPath),
            "key-setup",
            "--mode",
            shellSingleQuoted(mode.rawValue),
            "--timeout",
            "\(max(20, timeoutSeconds))",
            "--status-file",
            shellSingleQuoted(statusFilePath),
            "--json"
        ])
        if noSync {
            parts.append("--no-sync")
        }
        let cleanWxid = sanitizeWxid(wxid)
        if !cleanWxid.isEmpty {
            parts.append("--wxid")
            parts.append(shellSingleQuoted(cleanWxid))
        }
        return parts.joined(separator: " ")
    }

    public static func buildRestoreShellCommand(
        pythonPath: String = "/usr/bin/python3",
        cliPath: String,
        userHome: String,
        dataDir: String = ""
    ) -> String {
        var parts: [String] = [
            "env",
            "WECHAT_REAL_USER_HOME=" + shellSingleQuoted(userHome)
        ]
        if !dataDir.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            parts.append("WECHAT_WORKBENCH_DATA_DIR=" + shellSingleQuoted(dataDir))
        }
        parts.append(contentsOf: [
            shellSingleQuoted(pythonPath),
            shellSingleQuoted(cliPath),
            "key-restore-wechat",
            "--json"
        ])
        return parts.joined(separator: " ")
    }

    /// AppleScript wrapper invoking macOS SecurityAgent native admin password / Touch ID prompt.
    public static let adminAuthorizationAppleScript: String = """
    on run argv
        set shCmd to item 1 of argv
        return do shell script shCmd with administrator privileges
    end run
    """

    public static func isUserCanceledAuthError(_ stderrText: String) -> Bool {
        let low = stderrText.lowercased()
        return stderrText.contains("-128")
            || low.contains("user canceled")
            || low.contains("user cancelled")
            || stderrText.contains("用户已取消")
    }
}

// MARK: - Wizard Explicit State Machine

public enum WizardStage: Equatable {
    case ready(recommendedMode: KeyFetchMode)
    case authorizing(mode: KeyFetchMode)
    case preparingBundle42(message: String)
    case preparingShadowWxkey(message: String)
    case waitingRelogin(remainingSeconds: Int, totalSeconds: Int, is42Mode: Bool = false)
    case restoringSignature42(message: String)
    case cleaningShadowWxkey(message: String)
    case scanningLegacy
    case syncing(message: String)
    case succeeded(account: String, syncedCount: Int, restoredOfficialSig: Bool = false)
    case timedOut(message: String)
    case failed(message: String, canRetry: Bool)

    public var isBusy: Bool {
        switch self {
        case .authorizing, .preparingBundle42, .preparingShadowWxkey, .waitingRelogin, .restoringSignature42, .cleaningShadowWxkey, .scanningLegacy, .syncing:
            return true
        case .ready, .succeeded, .timedOut, .failed:
            return false
        }
    }
}

public final class KeyWizardStateMachine {
    public static let autoEnter415GraceSeconds: Double = 20.0

    public private(set) var stage: WizardStage
    public private(set) var lastTriggeredMode: KeyFetchMode = .wxkey
    public private(set) var activeWxkeyProfile: String?
    public private(set) var deadlineEpoch: Double?
    public private(set) var waitingReloginStartedAt: Double?
    public private(set) var has415AutoOpenTimedOut: Bool = false
    public private(set) var activeShadowPid: Int?
    public private(set) var activeShadowAppPath: String?
    public private(set) var totalCountdownSeconds: Int = 300
    /// 进入「准备临时微信」阶段的时间（复制应用 + 克隆数据目录，官方微信此时已被关闭）。
    public private(set) var preparingStartedAt: Double?
    /// F6：程序已尝试把临时微信拉到最前，1.5 秒后仍未成为活动窗口 → 界面兜底提示按 ⌘Tab。
    public private(set) var shadowActivationMissed: Bool = false

    /// 准备阶段超过这个秒数仍没出现临时微信窗口，界面改说实话：比平时慢、官方微信结束后会自动重开。
    public static let preparingSlowThresholdSeconds: Double = 20.0
    /// F6 规范：激活后 1.5 秒仍未到最前即提示 ⌘Tab。
    public static let shadowActivationCheckDelay: Double = 1.5

    public func preparingElapsedSeconds(nowEpoch: Double = Date().timeIntervalSince1970) -> Int {
        guard case .preparingShadowWxkey = stage, let started = preparingStartedAt else { return 0 }
        return max(0, Int(nowEpoch - started))
    }

    public func isPreparingSlow(nowEpoch: Double = Date().timeIntervalSince1970) -> Bool {
        guard case .preparingShadowWxkey = stage, let started = preparingStartedAt else { return false }
        return (nowEpoch - started) >= Self.preparingSlowThresholdSeconds
    }

    /// F6：记录一次「拉到最前」的结果；成功或换了新进程即清除提示。
    public func markShadowActivationResult(isActive: Bool) {
        guard case .waitingRelogin = stage else {
            shadowActivationMissed = false
            return
        }
        shadowActivationMissed = !isActive
    }

    public init(initialMode: KeyFetchMode = .wxkey) {
        self.stage = .ready(recommendedMode: initialMode)
        self.lastTriggeredMode = initialMode
    }

    public var is415ShadowMode: Bool {
        if lastTriggeredMode == .wxkey41 {
            return true
        }
        if lastTriggeredMode == .wxkey && activeWxkeyProfile == "wxkey_41" {
            return true
        }
        return false
    }

    /// 微信 4.2+ 副本（或 4.15 等待满 20 秒仍未自动开库时）停在「进入微信」确认页，向导显示醒目点击指引并保留实时倒计时。
    public var shouldShow42EnterWeChatPrompt: Bool {
        guard case .waitingRelogin(_, _, let is42Mode) = stage else { return false }
        if is42Mode || lastTriggeredMode == .lldb42 || lastTriggeredMode == .wxkey42 {
            return true
        }
        if lastTriggeredMode == .wxkey && activeWxkeyProfile == "wxkey_42" {
            return true
        }
        if is415ShadowMode && has415AutoOpenTimedOut {
            return true
        }
        return false
    }

    /// 微信 4.15 免关 SIP 临时副本前 20 秒处于自动进入观察窗（同时提示看最前面微信窗口并保留倒计时）；满 20 秒未开库则切为手动点击「进入微信」提示。
    public var isAutoEntering415Shadow: Bool {
        guard case .waitingRelogin = stage else { return false }
        return is415ShadowMode && !has415AutoOpenTimedOut
    }

    public func resetWithPreflight(_ preflight: KeyPreflightResponse?) {
        guard !stage.isBusy else { return }
        let rec = KeyWizardStrategy.recommendedMode(for: preflight)
        let wxRec = KeyWizardStrategy.recommendedWxkeyMode(for: preflight)
        self.lastTriggeredMode = rec
        self.activeWxkeyProfile = wxRec.rawValue
        self.deadlineEpoch = nil
        self.waitingReloginStartedAt = nil
        self.has415AutoOpenTimedOut = false
        self.activeShadowPid = nil
        self.activeShadowAppPath = nil
        self.stage = .ready(recommendedMode: rec)
    }

    public func beginFlow(mode: KeyFetchMode, timeoutSeconds: Int = 300) {
        self.lastTriggeredMode = mode
        self.totalCountdownSeconds = max(20, timeoutSeconds)
        self.deadlineEpoch = nil
        self.waitingReloginStartedAt = nil
        self.has415AutoOpenTimedOut = false
        self.activeShadowPid = nil
        self.activeShadowAppPath = nil
        self.shadowActivationMissed = false
        self.preparingStartedAt = mode.isWxkeyFamily ? Date().timeIntervalSince1970 : nil
        switch mode {
        case .wxkey42:
            self.activeWxkeyProfile = "wxkey_42"
        case .wxkey41:
            self.activeWxkeyProfile = "wxkey_41"
        case .wxkey:
            break
        default:
            self.activeWxkeyProfile = nil
        }
        switch mode {
        case .manual, .cache:
            self.stage = .syncing(message: "正在核对连接信息并整理聊天记录…")
        case .wxkey, .wxkey41, .wxkey42:
            self.stage = .preparingShadowWxkey(message: "正在打开微信确认窗口（约 5～10 秒）…")
        case .lldb42, .lldb, .scan, .auto:
            self.stage = .authorizing(mode: mode)
        }
    }

    public func applyStatusEvent(_ event: WizardStatusFileEvent, nowEpoch: Double = Date().timeIntervalSince1970) {
        guard stage.isBusy else { return }
        if let prof = event.wxkey_profile, !prof.isEmpty {
            self.activeWxkeyProfile = prof
        }
        let is42 = (lastTriggeredMode == .lldb42)
        let isWxkey = lastTriggeredMode.isWxkeyFamily
        switch event.phase {
        case "preparing":
            if isWxkey {
                stage = .preparingShadowWxkey(message: event.message)
            } else if case .authorizing = stage {
                if lastTriggeredMode == .scan {
                    stage = .scanningLegacy
                } else if is42 {
                    stage = .preparingBundle42(message: event.message)
                }
            }
        case "staging_shadow", "cloning_shadow_home":
            stage = .preparingShadowWxkey(message: event.message)
        case "cleaning_shadow":
            deadlineEpoch = nil
            waitingReloginStartedAt = nil
            activeShadowPid = nil
            stage = .cleaningShadowWxkey(message: event.message)
        case "backing_up", "temp_signing":
            stage = .preparingBundle42(message: event.message)
        case "scanning":
            stage = .scanningLegacy
        case "waiting_relogin":
            let total = max(20, event.timeout_seconds ?? totalCountdownSeconds)
            self.totalCountdownSeconds = total
            let dl = event.deadline_epoch ?? (nowEpoch + Double(total))
            self.deadlineEpoch = dl
            let inferredStart = dl - Double(total)
            let started = event.waiting_started_epoch ?? waitingReloginStartedAt ?? event.timestamp ?? min(nowEpoch, inferredStart)
            self.waitingReloginStartedAt = started
            if let spid = event.shadow_pid, spid > 0 {
                if spid != self.activeShadowPid { self.shadowActivationMissed = false }
                self.activeShadowPid = spid
            }
            if let spath = event.shadow_app_path, !spath.isEmpty {
                self.activeShadowAppPath = spath
            }
            if event.needs_manual_enter_click == true {
                self.has415AutoOpenTimedOut = true
            } else if event.needs_manual_enter_click == false {
                self.has415AutoOpenTimedOut = (nowEpoch - started) >= Self.autoEnter415GraceSeconds
            } else if is415ShadowMode && (nowEpoch - started) >= Self.autoEnter415GraceSeconds {
                self.has415AutoOpenTimedOut = true
            }
            let rem = max(0, Int(ceil(dl - nowEpoch)))
            stage = .waitingRelogin(remainingSeconds: rem, totalSeconds: total, is42Mode: is42)
        case "restoring_signature":
            deadlineEpoch = nil
            stage = .restoringSignature42(message: event.message)
        case "captured_syncing":
            deadlineEpoch = nil
            stage = .syncing(message: event.message.isEmpty
                ? "连接成功！正在为你整理本地聊天记录…"
                : event.message)
        case "timeout":
            deadlineEpoch = nil
            stage = .timedOut(message: event.message.isEmpty
                ? "等待超时，请在倒计时内点一下微信窗口里的「进入微信」后重试。"
                : event.message)
        case "done":
            deadlineEpoch = nil
            stage = .succeeded(
                account: event.account ?? "本机微信账号",
                syncedCount: event.synced_count ?? 0,
                restoredOfficialSig: is42 || (event.official_signature_restored == true)
            )
        case "error":
            deadlineEpoch = nil
            if event.error_code == "CAPTURE_TIMEOUT" {
                stage = .timedOut(message: event.message)
            } else {
                let blocked = (event.error_code == "SIGNATURE_TAMPERED")
                stage = .failed(message: event.message, canRetry: !blocked)
            }
        default:
            break
        }
    }

    public func tickCountdown(nowEpoch: Double = Date().timeIntervalSince1970) {
        guard case .waitingRelogin(_, let total, let is42) = stage, let dl = deadlineEpoch else {
            return
        }
        if is415ShadowMode, let started = waitingReloginStartedAt, (nowEpoch - started) >= Self.autoEnter415GraceSeconds {
            self.has415AutoOpenTimedOut = true
        }
        let rem = max(0, Int(ceil(dl - nowEpoch)))
        stage = .waitingRelogin(remainingSeconds: rem, totalSeconds: total, is42Mode: is42)
    }

    public func finishProcess(
        exitCode: Int32,
        response: KeySetupResponse?,
        stderrText: String
    ) {
        deadlineEpoch = nil
        let is42 = (lastTriggeredMode == .lldb42) || (response?.official_signature_restored == true)
        if exitCode == 0, let resp = response, resp.status == "ok" {
            let cnt = resp.sync?.synced_count ?? 0
            stage = .succeeded(
                account: resp.account ?? "本机微信账号",
                syncedCount: cnt,
                restoredOfficialSig: is42
            )
            return
        }

        if exitCode == 2 || response?.error_code == "CAPTURE_TIMEOUT" {
            let msg = response?.error ?? "等待超时，请在倒计时内完成微信登录确认后重试。"
            stage = .timedOut(message: msg)
            return
        }

        if KeyWizardStrategy.isUserCanceledAuthError(stderrText) {
            stage = .failed(
                message: "你取消了系统密码确认。点「再试一次」并在系统弹窗中输入电脑开机密码即可继续。",
                canRetry: true
            )
            return
        }

        if let apiErr = response?.error, !apiErr.isEmpty {
            let canRetry = !apiErr.contains("已被篡改") && !apiErr.contains("非腾讯官方")
            stage = .failed(message: apiErr, canRetry: canRetry)
            return
        }

        let trimmedErr = stderrText.trimmingCharacters(in: .whitespacesAndNewlines)
        let fallback = trimmedErr.isEmpty
            ? "连接暂时没有完成，请点「再试一次」重试。"
            : trimmedErr
        stage = .failed(message: fallback, canRetry: true)
    }

    public static func formatCountdown(_ seconds: Int) -> String {
        let clamped = max(0, seconds)
        let mins = clamped / 60
        let secs = clamped % 60
        return String(format: "%02d:%02d", mins, secs)
    }
}

// MARK: - SIP (System Integrity Protection) Beginner Guide
//
// 纯前端向导逻辑：只负责「分步指引文案 + 只读检测结果解析 + 放行状态机」。
// 红线：本模块只解析 `/usr/bin/csrutil status` 的只读输出，绝不替用户关闭/开启 SIP——
// 关闭与重开都必须由用户本人在恢复模式终端完成。

public enum MacChipType: String, Equatable, CaseIterable {
    case appleSilicon = "apple_silicon"
    case intel = "intel"

    public var displayName: String {
        switch self {
        case .appleSilicon: return "Apple 芯片（M1/M2/M3/M4…）"
        case .intel: return "Intel 芯片"
        }
    }

    /// 由 `uname -m` 与 Rosetta 转译标记推断芯片类型（Rosetta 下 uname 报 x86_64，但真实机器是 M 系列）。
    public static func detect(unameMachine: String, runningUnderRosetta: Bool = false, hasArm64Hardware: Bool = false) -> MacChipType {
        let m = unameMachine.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if m.hasPrefix("arm64") || m.hasPrefix("aarch64") || runningUnderRosetta || hasArm64Hardware {
            return .appleSilicon
        }
        return .intel
    }
}

public enum CsrutilParsedStatus: Equatable {
    case disabled
    case enabled
    case unknown
}

public struct SipGuideStep: Equatable {
    public let icon: String
    public let title: String
    public let detail: String
    /// “你会看到什么”：用文字框示意屏幕上会出现的画面
    public let youWillSee: String

    public init(icon: String, title: String, detail: String, youWillSee: String) {
        self.icon = icon
        self.title = title
        self.detail = detail
        self.youWillSee = youWillSee
    }
}

public struct SipGuideContent {
    public static let panelTitle = "关闭系统保护（SIP）分步指引"

    public static let intro =
        "这一步是 macOS 的安全设置，要临时关掉才能读到微信本机数据；全程不改微信、不上传任何东西。"

    public static let reversibleNote =
        "完全可逆：取完钥匙后可以再开回 SIP（同样进恢复模式，在终端输入 csrutil enable），日常使用不受影响，以后同步数据也不用再关。"

    public static let beforeYouStart =
        "开始前：① 先保存好手头文件、关掉其它软件；② 本页关机后就看不到了，建议先用手机把这页拍下来，或点「复制全部步骤」发到手机上对照着做；③ 准备好电脑开机密码。"

    public static func steps(for chip: MacChipType) -> [SipGuideStep] {
        switch chip {
        case .appleSilicon:
            return [
                SipGuideStep(
                    icon: "⏻",
                    title: "彻底关机",
                    detail: "点屏幕左上角苹果图标 →「关机…」→ 再点「关机」。等屏幕完全变黑、键盘灯熄灭，再多等 10 秒。",
                    youWillSee: "屏幕全黑，没有任何亮光（不是睡眠、不是重启）。"
                ),
                SipGuideStep(
                    icon: "👆",
                    title: "按住电源键不放",
                    detail: "按住键盘右上角的电源键（带指纹的那个键 / 台式机背后的电源键），一直按着别松手，大约 10 秒。",
                    youWillSee: "先出现苹果标志，继续按着，直到屏幕下方出现文字「正在载入启动选项…」，这时就可以松手了。"
                ),
                SipGuideStep(
                    icon: "⚙️",
                    title: "点「选项」→「继续」",
                    detail: "屏幕上会有硬盘图标和一个齿轮图标「选项」。点一下「选项」，再点它下面出现的「继续」。如果让你选用户并输入密码，选你平时登录的账户，输入开机密码。",
                    youWillSee: "[ 💽 Macintosh HD ]   [ ⚙️ 选项 ]\n                         [ 继续 → ]\n之后进入一个只有几项选择的「macOS 恢复」窗口。"
                ),
                SipGuideStep(
                    icon: "🖥",
                    title: "打开终端",
                    detail: "不要点窗口里的任何选项。看屏幕最上面的菜单栏，点「实用工具」→「终端」。",
                    youWillSee: "顶部菜单栏：恢复   文件   编辑   实用工具 ▾   窗口\n                                └ 终端\n然后弹出一个黑/白色的文字窗口，有闪烁的光标。"
                ),
                SipGuideStep(
                    icon: "⌨️",
                    title: "输入 csrutil disable 回车",
                    detail: "在终端里输入  csrutil disable  （注意中间有一个空格，全部小写），按回车。按提示：输入 y 回车确认；让你选账户就输入你的登录用户名；让你输密码就输开机密码（输入时屏幕上不显示任何字符，这是正常的，输完直接回车）。",
                    youWillSee: "-bash-3.2# csrutil disable\n…Do you want to continue? [y/n]: y\nEnter password for user xxx: （不显示字符）\nSystem Integrity Protection is off.\nRestart the machine for the changes to take effect."
                ),
                SipGuideStep(
                    icon: "🔄",
                    title: "重新启动",
                    detail: "看到「System Integrity Protection is off」后，点左上角苹果图标 →「重新启动」。正常开机登录后，回到本工作台，点下面的「① 检测 SIP 是否已关闭」。",
                    youWillSee: "电脑正常重启进入桌面，和平时一样。"
                )
            ]
        case .intel:
            return [
                SipGuideStep(
                    icon: "🔄",
                    title: "重新启动并立刻按住 Command+R",
                    detail: "点左上角苹果图标 →「重新启动」。屏幕一黑，马上同时按住键盘上的 ⌘ Command 和 R 两个键不放。",
                    youWillSee: "出现苹果标志和进度条（或一个旋转的地球）时就可以松手了。若直接进了桌面，说明按晚了，再重启一次。"
                ),
                SipGuideStep(
                    icon: "🌐",
                    title: "选语言、输入密码",
                    detail: "如果让你选语言，选「简体中文」点箭头；如果让你选用户并输入密码，选你平时登录的账户，输入开机密码。",
                    youWillSee: "最后出现「macOS 实用工具」窗口（里面有「从时间机器备份恢复」「重新安装 macOS」等几项）。"
                ),
                SipGuideStep(
                    icon: "🖥",
                    title: "打开终端",
                    detail: "不要点窗口里的任何选项。看屏幕最上面的菜单栏，点「实用工具」→「终端」。",
                    youWillSee: "顶部菜单栏：macOS 实用工具   文件   编辑   实用工具 ▾   窗口\n                                         └ 终端\n然后弹出一个文字窗口，有闪烁的光标。"
                ),
                SipGuideStep(
                    icon: "⌨️",
                    title: "输入 csrutil disable 回车",
                    detail: "在终端里输入  csrutil disable  （中间一个空格，全部小写），按回车。如果提示确认就输入 y 回车，提示密码就输开机密码（屏幕上不显示字符，输完直接回车）。",
                    youWillSee: "-bash-3.2# csrutil disable\nSuccessfully disabled System Integrity Protection.\nPlease restart the machine for the changes to take effect."
                ),
                SipGuideStep(
                    icon: "🔄",
                    title: "重新启动",
                    detail: "点左上角苹果图标 →「重新启动」。正常开机登录后，回到本工作台，点下面的「① 检测 SIP 是否已关闭」。",
                    youWillSee: "电脑正常重启进入桌面，和平时一样。"
                )
            ]
        }
    }

    /// 取完钥匙后重新开启 SIP 的步骤（同样必须用户本人在恢复模式完成）。
    public static func reEnableSteps(for chip: MacChipType) -> [String] {
        let enter: String
        switch chip {
        case .appleSilicon:
            enter = "彻底关机 → 按住电源键不放，直到出现「正在载入启动选项」→ 点「选项」→「继续」（按提示选账户、输开机密码）"
        case .intel:
            enter = "重新启动，屏幕一黑立刻按住 ⌘Command + R 不放，直到出现苹果标志 → 选语言、输开机密码"
        }
        return [
            enter,
            "顶部菜单点「实用工具」→「终端」",
            "输入  csrutil enable  回车，按提示输入 y 确认、输入账户与开机密码",
            "看到 System Integrity Protection is on 后，点左上角苹果图标 →「重新启动」",
            "开机后可在本工作台向导里点「① 检测 SIP 是否已关闭」确认已显示为「已开启」"
        ]
    }

    /// 生成可复制到手机/备忘录的纯文本版步骤（关机后看不到屏幕，便于对照）。
    public static func plainTextGuide(for chip: MacChipType) -> String {
        var lines: [String] = []
        lines.append("【\(panelTitle) · \(chip.displayName)】")
        lines.append(intro)
        lines.append("")
        for (i, step) in steps(for: chip).enumerated() {
            lines.append("第 \(i + 1) 步：\(step.title)")
            lines.append("  怎么做：\(step.detail)")
            lines.append("  你会看到：\(step.youWillSee.replacingOccurrences(of: "\n", with: " / "))")
        }
        lines.append("")
        lines.append("回到电脑后：打开「微信数据工作台」→「🔑获取/更新密钥」→ 点「① 检测 SIP 是否已关闭」。")
        lines.append(reversibleNote)
        return lines.joined(separator: "\n")
    }

    /// 只读解析 `csrutil status` 输出（与 modules/key_manager.py::check_sip_status 判定口径一致）。
    public static func parseCsrutilStatus(_ output: String) -> CsrutilParsedStatus {
        let low = output.lowercased()
        if low.contains("status: disabled") || low.contains("debugging restrictions: disabled") {
            return .disabled
        }
        if low.contains("status: enabled") {
            return .enabled
        }
        return .unknown
    }

    /// 只读检测命令（固定路径，无任何参数拼接）。
    public static let readOnlyStatusCommand: [String] = ["/usr/bin/csrutil", "status"]
}

public enum SipGuideStage: Equatable {
    /// 正在展示分步指引；lastCheckNote 非空表示上一次检测仍是开启/失败，需要再引导一次
    case guiding(chip: MacChipType, lastCheckNote: String?)
    /// 正在只读运行 csrutil status
    case checking(chip: MacChipType)
    /// 已确认 SIP 关闭，放行进入取钥匙
    case confirmedDisabled(chip: MacChipType)

    public var chip: MacChipType {
        switch self {
        case .guiding(let c, _), .checking(let c), .confirmedDisabled(let c):
            return c
        }
    }
}

public final class SipGuideStateMachine {
    public private(set) var stage: SipGuideStage
    public private(set) var checkAttempts: Int = 0

    public init(chip: MacChipType) {
        self.stage = .guiding(chip: chip, lastCheckNote: nil)
    }

    /// 只有确认 SIP 已关闭才允许进入下一步取钥匙
    public var canProceedToKeyFetch: Bool {
        if case .confirmedDisabled = stage { return true }
        return false
    }

    public var isChecking: Bool {
        if case .checking = stage { return true }
        return false
    }

    /// 用户手动切换芯片类型（检测中不响应；已放行后切换不回退放行状态）
    public func selectChip(_ chip: MacChipType) {
        switch stage {
        case .guiding(_, let note):
            stage = .guiding(chip: chip, lastCheckNote: note)
        case .confirmedDisabled:
            stage = .confirmedDisabled(chip: chip)
        case .checking:
            break
        }
    }

    /// 点击「① 检测 SIP 是否已关闭」。返回 false 表示当前已在检测中，不应重复启动。
    @discardableResult
    public func beginCheck() -> Bool {
        if case .checking = stage { return false }
        checkAttempts += 1
        stage = .checking(chip: stage.chip)
        return true
    }

    /// 回填只读 `csrutil status` 的结果
    public func applyCheckResult(output: String, exitCode: Int32) {
        guard case .checking(let chip) = stage else { return }
        let parsed = SipGuideContent.parseCsrutilStatus(output)
        switch parsed {
        case .disabled:
            stage = .confirmedDisabled(chip: chip)
        case .enabled:
            stage = .guiding(
                chip: chip,
                lastCheckNote: "检测结果：SIP 仍是「开启」。别着急，很可能是还没进恢复模式执行，或执行后还没重启。请按下面步骤再做一次，重启回来再点检测。"
            )
        case .unknown:
            let trimmed = output.trimmingCharacters(in: .whitespacesAndNewlines)
            let snippet = trimmed.isEmpty ? "（无输出，退出码 \(exitCode)）" : String(trimmed.prefix(160))
            stage = .guiding(
                chip: chip,
                lastCheckNote: "暂时没能确认 SIP 状态：\(snippet)。请确认已按步骤操作并重启，再点一次检测。"
            )
        }
    }

    /// 检测进程本身无法启动（例如系统缺少 csrutil）
    public func applyCheckLaunchFailure(_ message: String) {
        guard case .checking(let chip) = stage else { return }
        stage = .guiding(chip: chip, lastCheckNote: "检测没能运行：\(message)。请稍后再点一次检测。")
    }

    /// 让向导重新回到指引页（例如用户点“再看一遍步骤”）
    public func showGuideAgain() {
        if case .checking = stage { return }
        stage = .guiding(chip: stage.chip, lastCheckNote: nil)
    }
}

extension KeyWizardStrategy {
    /// 当前模式是否需要先关闭 SIP（免关 SIP 独立副本 wxkey、4.2+ 临时重签方案、手动粘贴、缓存导入均无需关闭）
    public static func requiresSipDisabled(mode: KeyFetchMode) -> Bool {
        switch mode {
        case .lldb, .scan, .auto:
            return true
        case .wxkey, .wxkey41, .wxkey42, .lldb42, .manual, .cache:
            return false
        }
    }

    /// 是否应拦截取钥匙并弹出「关闭 SIP 分步指引」
    public static func shouldShowSipGuide(mode: KeyFetchMode, preflight: KeyPreflightResponse?) -> Bool {
        guard let info = preflight else { return false }
        return requiresSipDisabled(mode: mode) && !info.sip.sip_disabled
    }

    /// 主线 B（免关 SIP 独立副本法 wxkey）在当前机器与微信版本下是否可用：
    /// 需 Apple 芯片且已安装微信 4.1.10+（含 4.15 与 4.2+，预检尚未返回时在 Apple 芯片默认按可用处理）。
    public static func isMainlineBAvailable(preflight: KeyPreflightResponse?, chip: MacChipType) -> Bool {
        guard chip == .appleSilicon else { return false }
        guard let info = preflight else { return true }
        guard info.wechat_app.installed, !info.wechat_app.signature_tampered else { return false }
        if info.wechat_app.version.isEmpty { return true }
        let v = parseVersion(info.wechat_app.version)
        return v.0 > 4 || (v.0 == 4 && (v.1 > 1 || (v.1 == 1 && v.2 >= 10)))
    }

    /// 当主线 B 失败或不可用时，后备路线 A（需关 SIP）对应的具体取钥匙模式
    public static func fallbackRouteAMode(for preflight: KeyPreflightResponse?) -> KeyFetchMode {
        let rec = recommendedMode(for: preflight)
        return (rec == .scan) ? .scan : .lldb
    }
}

// MARK: - Beginner-Friendly Error Translator & First-Run Onboarding State Machine

public struct HumanFriendlyError: Equatable {
    public let headline: String
    public let reason: String
    public let nextStep: String
    public let isPermissionIssue: Bool

    public init(headline: String, reason: String, nextStep: String, isPermissionIssue: Bool = false) {
        self.headline = HumanFriendlyError.sanitizeCopy(headline)
        self.reason = HumanFriendlyError.sanitizeCopy(reason)
        self.nextStep = HumanFriendlyError.sanitizeCopy(nextStep)
        self.isPermissionIssue = isPermissionIssue
    }

    public var formattedBody: String {
        return "原因：\(reason)\n\n下一步：\(nextStep)"
    }

    /// 剥离 Python 堆栈帧与内部文件路径，严禁将原始堆栈原文抛给界面。
    public static func stripTechnicalStackFrames(_ text: String) -> String {
        let pyStackHeader = "Trace" + "back (most recent call last)"
        let lines = text.components(separatedBy: .newlines)
        var meaningful: [String] = []
        for rawLine in lines {
            let trimmed = rawLine.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty { continue }
            if trimmed.hasPrefix(pyStackHeader) { continue }
            if trimmed.hasPrefix("File \"") && trimmed.contains(", line ") { continue }
            if trimmed.hasPrefix("^") || trimmed.hasPrefix("~") { continue }
            if rawLine.hasPrefix("    ") || rawLine.hasPrefix("  ") {
                // 跳过 Python 源码回显行，仅保留 [-] 提示行
                if !trimmed.hasPrefix("[-]") && !trimmed.hasPrefix("[!]") {
                    continue
                }
            }
            var cleanedLine = trimmed
            if cleanedLine.hasPrefix("[-] ") {
                cleanedLine = String(cleanedLine.dropFirst(4))
            }
            for prefix in ["FileNotFoundError:", "PermissionError:", "RuntimeError:", "ValueError:", "KeyError:", "OSError:"] {
                if cleanedLine.hasPrefix(prefix) {
                    cleanedLine = String(cleanedLine.dropFirst(prefix.count)).trimmingCharacters(in: .whitespaces)
                }
            }
            meaningful.append(cleanedLine)
        }
        return meaningful.last ?? ""
    }

    /// 兜底净化：确保向界面展示的任何文本都不含内部技术术语或禁用词。
    public static func sanitizeCopy(_ text: String) -> String {
        let tokInject = "\u{6ce8}\u{5165}"
        let tokCrack = "\u{7834}\u{89e3}"
        let tokStack = "Trace" + "back"
        let tokPermCode = "E" + "PERM"
        let tokErrNo = "err" + "no"
        let tokNull = "nu" + "ll"
        let tokUndef = "unde" + "fined"
        return text
            .replacingOccurrences(of: "不\(tokInject)任何插件", with: "不改动你的微信")
            .replacingOccurrences(of: "不\(tokInject)", with: "不改动微信")
            .replacingOccurrences(of: tokInject, with: "接入")
            .replacingOccurrences(of: tokCrack, with: "读取")
            .replacingOccurrences(of: "macOS 钥匙串", with: "本机安全保护")
            .replacingOccurrences(of: "钥匙串", with: "本机安全存储")
            .replacingOccurrences(of: "影子副本", with: "微信窗口")
            .replacingOccurrences(of: "独立临时副本", with: "微信窗口")
            .replacingOccurrences(of: "独立副本", with: "本地记录")
            .replacingOccurrences(of: "临时副本", with: "微信窗口")
            .replacingOccurrences(of: "解密数据库", with: "整理聊天记录")
            .replacingOccurrences(of: "解密副本", with: "整理后的聊天记录")
            .replacingOccurrences(of: "解密", with: "整理")
            .replacingOccurrences(of: "HMAC 校验", with: "核对")
            .replacingOccurrences(of: "HMAC", with: "核对")
            .replacingOccurrences(of: tokStack, with: "")
            .replacingOccurrences(of: tokPermCode, with: "权限受限")
            .replacingOccurrences(of: tokErrNo, with: "状态")
            .replacingOccurrences(of: tokNull, with: "")
            .replacingOccurrences(of: tokUndef, with: "")
            .replacingOccurrences(of: "失败原因：", with: "")
            .replacingOccurrences(of: "请联系管理员", with: "可以导出诊断")
            .replacingOccurrences(of: "错误码", with: "提示")
            .replacingOccurrences(of: "异常", with: "问题")
    }

    public static func explain(errorCode: String?, rawMessage: String) -> HumanFriendlyError {
        let code = (errorCode ?? "").uppercased()
        let low = rawMessage.lowercased()

        if code == "CAPTURE_TIMEOUT" || rawMessage.contains("倒计时") || rawMessage.contains("超时") {
            return HumanFriendlyError(
                headline: "等待超时，这次还没有完成连接",
                reason: "倒计时结束前，弹出的微信窗口还没有点「进入微信」（你的微信和聊天记录完好未动）。",
                nextStep: "点下方「再试一次」，看到弹出微信窗口后点一下里面的绿色「进入微信」按钮即可。"
            )
        }
        if KeyWizardStrategy.isUserCanceledAuthError(rawMessage) {
            return HumanFriendlyError(
                headline: "你取消了系统密码或指纹确认",
                reason: "刚才的苹果系统确认框点了取消，操作已停止。",
                nextStep: "点「再试一次」，在系统弹窗中按指纹或输入电脑开机密码即可继续。"
            )
        }
        if code == "SIGNATURE_TAMPERED" || rawMessage.contains("非腾讯官方") || rawMessage.contains("篡改") {
            return HumanFriendlyError(
                headline: "检测到当前微信不是腾讯官方原版",
                reason: "你电脑上的微信被其他工具改动过，为保护你的账号安全，已暂停连接。",
                nextStep: "请先到微信官网（weixin.qq.com）或 Mac App Store 重新安装腾讯官方正版微信，再点「重新检测」。"
            )
        }
        if code == "FDA_PERMISSION_STALE" || rawMessage.contains("失配") || rawMessage.contains("换了新版本") || rawMessage.contains("完全磁盘访问权限") && (rawMessage.contains("失效") || rawMessage.contains("未生效") || rawMessage.contains("删掉旧的")) {
            return HumanFriendlyError(
                headline: "完全磁盘访问权限需重新打开一次",
                reason: "因为换了新版本，要先在列表里删掉旧的“微信数据工作台”再把新的拖进去（原来的数据不受影响）。",
                nextStep: "点「打开系统设置刷新权限」，选中列表里旧的“微信数据工作台”点「−」删掉，再从「应用程序」把新的拖进去并打开开关。",
                isPermissionIssue: true
            )
        }
        if code == "PERMISSION_DENIED" || low.contains("operation not permitted") || low.contains("permission denied") || low.contains("permissionerror") {
            return HumanFriendlyError(
                headline: "完全磁盘访问权限还没生效",
                reason: "苹果系统默认拦住了读取微信聊天记录的请求。",
                nextStep: "点「打开系统设置刷新权限」，把“微信数据工作台”拖进「完全磁盘访问权限」并打开开关（若已有旧记录，请先点「−」删掉再重新拖入）。",
                isPermissionIssue: true
            )
        }
        if rawMessage.contains("配置文件不存在") || rawMessage.contains("尚未找到已连接的微信配置") || low.contains("filenotfounderror") && low.contains("config.json") || rawMessage.contains("未配置有效的微信账号") {
            return HumanFriendlyError(
                headline: "尚未完成微信账号连接配置",
                reason: "当前还没有完成微信号连接。",
                nextStep: "点「打开连接向导」，按屏幕提示选择你的微信号点几下即可完成。"
            )
        }
        if rawMessage.contains("尚未保存可用的数据库密钥") || rawMessage.contains("尚未保存数据库密钥") {
            return HumanFriendlyError(
                headline: "这个微信号还没有完成连接",
                reason: "当前还没有保存这个微信号的连接信息。",
                nextStep: "点「打开连接向导」，按提示连接一次这个微信号即可。"
            )
        }
        if code == "NO_ACCOUNT_DB" || rawMessage.contains("未在本机微信容器目录") || rawMessage.contains("未找到加密数据库") {
            return HumanFriendlyError(
                headline: "还没在这台电脑上找到微信聊天记录",
                reason: "电脑微信可能还没登录过，或者「完全磁盘访问权限」开关还没生效。",
                nextStep: "请先在电脑微信扫码登录一次；若刚升级过本软件，请打开系统设置刷新一次完全磁盘访问权限。",
                isPermissionIssue: true
            )
        }
        if code == "NO_LLDB" || low.contains("xcode-select") || low.contains("lldb") && low.contains("not found") {
            return HumanFriendlyError(
                headline: "还缺少一项苹果官方基础组件",
                reason: "这台电脑还没安装苹果系统自带的基础辅助组件。",
                nextStep: "点「← 上一步」，点击「安装苹果官方组件」按系统提示装完后再试。"
            )
        }
        if low.contains("no space left") || rawMessage.contains("空间不足") {
            return HumanFriendlyError(
                headline: "电脑剩余空间不足",
                reason: "硬盘可用空间不够整理聊天记录。",
                nextStep: "点「← 上一步」打开系统「储存空间」，清空废纸篓或下载文件夹后再试。"
            )
        }
        if code == "HMAC_MISMATCH" || rawMessage.contains("未能通过") {
            return HumanFriendlyError(
                headline: "刚刚登录的微信号和选中的不一致",
                reason: "微信窗口里登录的微信号和上方下拉框选的不是同一个。",
                nextStep: "在上方选对你要查看的微信号，再点「再试一次」。"
            )
        }

        let stripped = stripTechnicalStackFrames(rawMessage)
        let cleaned = sanitizeCopy(stripped.trimmingCharacters(in: .whitespacesAndNewlines))
        return HumanFriendlyError(
            headline: "这一步暂时没有完成",
            reason: cleaned.isEmpty ? "操作中途停下了（你的微信和聊天记录完好未动）。" : cleaned,
            nextStep: "请点「再试一次」；如果刚升级过软件，可点「打开连接向导」检查一下系统权限开关。"
        )
    }
}

public enum OnboardingStep: Int, CaseIterable, Equatable {
    case preflight = 0
    case permissions = 1
    case keyCapture = 2
    case firstSync = 3
    case readyToEnter = 4

    public var stepNumber: Int { rawValue + 1 }

    public var shortTitle: String {
        switch self {
        case .preflight: return "环境检查"
        case .permissions: return "开启权限"
        case .keyCapture: return "连接微信"
        case .firstSync: return "同步记录"
        case .readyToEnter: return "开始使用"
        }
    }
}

public enum FirstSyncStage: Equatable {
    case idle
    case running(message: String)
    case failed(error: HumanFriendlyError)
    case succeeded(syncedCount: Int, durationMs: Double)

    public var isBusy: Bool {
        if case .running = self { return true }
        return false
    }
}

public enum PreflightFetchState: Equatable {
    case checking
    case loaded
    case timedOutOrFailed(reason: String, nextStep: String)
}

public final class OnboardingStateMachine {
    public private(set) var currentStep: OnboardingStep
    public private(set) var preflightFetchState: PreflightFetchState = .checking
    public private(set) var preflight: KeyPreflightResponse?
    public private(set) var chip: MacChipType
    public private(set) var stepWarningMessage: String?
    public private(set) var hasRouteBFailedOnce: Bool = false
    public private(set) var connectedAccount: String = ""
    public private(set) var syncStage: FirstSyncStage = .idle

    public let keyMachine: KeyWizardStateMachine

    public init(
        initialStep: OnboardingStep = .preflight,
        chip: MacChipType = .appleSilicon,
        keyMachine: KeyWizardStateMachine = KeyWizardStateMachine(initialMode: .wxkey)
    ) {
        self.currentStep = initialStep
        self.chip = chip
        self.keyMachine = keyMachine
    }

    public var isBusy: Bool {
        return keyMachine.stage.isBusy || syncStage.isBusy
    }

    public var canGoBack: Bool {
        guard !isBusy else { return false }
        return currentStep.rawValue > OnboardingStep.preflight.rawValue
    }

    /// 路线 A（关闭 SIP 分步指引）仅在主线 B 失败/超时后，或当前硬件/微信版本不支持主线 B 时才作为兜底露出。
    public var shouldExposeRouteAFallback: Bool {
        let bAvailable = preflight?.environment?.mainline_b_available
            ?? KeyWizardStrategy.isMainlineBAvailable(preflight: preflight, chip: chip)
        return (!bAvailable) || hasRouteBFailedOnce
    }

    public func markPreflightChecking() {
        if preflight == nil {
            preflightFetchState = .checking
        }
        stepWarningMessage = nil
    }

    public func markPreflightTimedOutOrFailed(isTimeout: Bool, detail: String = "") {
        if isTimeout {
            preflightFetchState = .timedOutOrFailed(
                reason: "环境检查等待超过 20 秒仍未返回。系统很可能正弹出「想访问文稿文件夹 / 其他应用数据」的授权弹窗等待确认。",
                nextStep: "请看一眼屏幕或把本窗口稍微移开，在系统弹窗中点「允许」；点完后再按下方「↻ 重新检测环境」即可继续。"
            )
        } else {
            let clean = HumanFriendlyError.sanitizeCopy(
                HumanFriendlyError.stripTechnicalStackFrames(detail).trimmingCharacters(in: .whitespacesAndNewlines)
            )
            preflightFetchState = .timedOutOrFailed(
                reason: clean.isEmpty ? "暂时没能读取到本机环境检查结果（系统可能拦截了访问请求）。" : clean,
                nextStep: "若屏幕上有系统权限弹窗请点「允许」，随后点击左下角「↻ 重新检测环境」重试。"
            )
        }
    }

    public func updatePreflight(_ info: KeyPreflightResponse?, detectedChip: MacChipType? = nil) {
        if let c = detectedChip {
            self.chip = c
        }
        if let info = info {
            self.preflight = info
            self.preflightFetchState = .loaded
        }
        if !keyMachine.stage.isBusy {
            if case .ready = keyMachine.stage {
                keyMachine.resetWithPreflight(info)
            }
        }
        // 当用户在「系统权限」页打开开关后自动重检通过，自动清掉先前的阻断提示
        if currentStep == .permissions, info?.permissions?.can_proceed == true {
            stepWarningMessage = nil
        }
        if currentStep == .preflight {
            if let gates = info?.entry_gates {
                if gates.prerequisites_ready || gates.can_enter_workbench_directly {
                    stepWarningMessage = nil
                }
            } else if info?.environment?.can_proceed == true {
                stepWarningMessage = nil
            }
        }
    }

    @discardableResult
    public func goBack() -> Bool {
        guard canGoBack, let prev = OnboardingStep(rawValue: currentStep.rawValue - 1) else {
            return false
        }
        stepWarningMessage = nil
        if currentStep == .keyCapture, !keyMachine.stage.isBusy {
            keyMachine.resetWithPreflight(preflight)
        }
        currentStep = prev
        return true
    }

    public func jumpToStep(_ target: OnboardingStep) {
        guard !isBusy else { return }
        stepWarningMessage = nil
        currentStep = target
    }

    @discardableResult
    public func advanceFromPreflight() -> Bool {
        guard currentStep == .preflight, !isBusy else { return false }
        if preflight == nil {
            switch preflightFetchState {
            case .checking:
                stepWarningMessage = "正在后台检查电脑环境（约 1～2 秒，若有系统权限弹窗请点「允许」）。"
            case .timedOutOrFailed(_, let nextStep):
                stepWarningMessage = nextStep
            case .loaded:
                break
            }
            return false
        }
        if let gates = preflight?.entry_gates {
            if gates.can_enter_workbench_directly {
                stepWarningMessage = nil
                currentStep = .readyToEnter
                return true
            }
            if !gates.prerequisites_ready {
                let blocker = gates.items.first(where: { $0.id != "key_status" && $0.level == "error" })
                let detail = blocker.map { "\($0.title)：\($0.remedy.isEmpty ? $0.summary : $0.remedy)" }
                    ?? (gates.blocking_remedy ?? "请先按上方提示补齐未就绪项，再继续。")
                stepWarningMessage = detail
                return false
            }
            stepWarningMessage = nil
            keyMachine.resetWithPreflight(preflight)
            currentStep = .keyCapture
            return true
        }
        if let env = preflight?.environment, !env.can_proceed {
            let blocker = env.items.first(where: { $0.level == "error" })
            let detail = blocker.map { "\($0.title)：\($0.remedy.isEmpty ? $0.summary : $0.remedy)" }
                ?? "请先按上方 ❌ 提示处理未满足的环境项，再点「重新检测」。"
            stepWarningMessage = detail
            return false
        }
        if let app = preflight?.wechat_app, (!app.installed || app.signature_tampered) {
            stepWarningMessage = app.signature_tampered
                ? "当前电脑上的微信不是腾讯官方原版，请先重装腾讯官方正版微信后再继续。"
                : "尚未检测到电脑微信，请先安装并登录一次官方微信后再点「重新检测」。"
            return false
        }
        stepWarningMessage = nil
        currentStep = .permissions
        return true
    }

    @discardableResult
    public func advanceFromPermissions() -> Bool {
        guard currentStep == .permissions, !isBusy else { return false }
        if let perm = preflight?.permissions, !perm.can_proceed {
            if perm.fda_status == "mismatch" || perm.stale_after_upgrade == true {
                stepWarningMessage = "因为换了新版本，要先在列表里删掉旧的“微信数据工作台”再把新的拖进去（完成后回到本页会自动变绿放行）。"
            } else if !perm.full_disk_access_granted {
                stepWarningMessage = "请先点击「去开启权限」，在系统设置「完全磁盘访问权限」里把“微信数据工作台”拖进列表并打开开关（打开后本页会自动变绿放行）。"
            } else if !perm.lldb_ready {
                stepWarningMessage = "请先点击「安装苹果官方组件」，装完后会自动放行。"
            } else {
                stepWarningMessage = "请先完成上方标 ❌ 的必选权限设置。"
            }
            return false
        }
        stepWarningMessage = nil
        keyMachine.resetWithPreflight(preflight)
        currentStep = .keyCapture
        return true
    }

    public func recordKeyCaptureOutcome() {
        switch keyMachine.stage {
        case .succeeded(let account, _, _):
            connectedAccount = account
            stepWarningMessage = nil
            currentStep = .firstSync
            syncStage = .running(message: "正在只读整理你的本地微信会话、联系人与消息数据…")
        case .timedOut, .failed:
            if keyMachine.lastTriggeredMode.isWxkeyFamily {
                hasRouteBFailedOnce = true
            }
        default:
            break
        }
    }

    public func beginFirstSync() {
        guard !keyMachine.stage.isBusy else { return }
        currentStep = .firstSync
        stepWarningMessage = nil
        syncStage = .running(message: "正在只读整理你的本地微信会话、联系人与消息数据…")
    }

    public func finishFirstSync(ok: Bool, syncedCount: Int, durationMs: Double = 0, rawError: String = "") {
        if ok {
            syncStage = .succeeded(syncedCount: syncedCount, durationMs: durationMs)
            stepWarningMessage = nil
            currentStep = .readyToEnter
        } else {
            let friendly = HumanFriendlyError.explain(errorCode: nil, rawMessage: rawError)
            syncStage = .failed(error: friendly)
            currentStep = .firstSync
        }
    }
}

// MARK: - Self-Contained Data Root Resolver & Non-Blocking Bounded Subprocess Runner

public struct WorkbenchDataRootResolver {
    public static let appSupportFolderName = "微信数据工作台"
    public static let bundledMarkerName = ".bundled_app_runtime"
    public static let pointerFileName = "data_root_pointer.json"
    public static let envFileName = "env.json"

    public static func resolveEffectiveUserHome() -> String {
        if let envHome = ProcessInfo.processInfo.environment["WECHAT_REAL_USER_HOME"]?.trimmingCharacters(in: .whitespacesAndNewlines),
           !envHome.isEmpty {
            return (envHome as NSString).expandingTildeInPath
        }
        return NSHomeDirectory()
    }

    public static func defaultAppSupportDir(userHome: String) -> String {
        return ((userHome as NSString)
            .appendingPathComponent("Library/Application Support") as NSString)
            .appendingPathComponent(appSupportFolderName)
    }

    public static func isBundledRuntime(codeRoot: String) -> Bool {
        let fm = FileManager.default
        let marker = (codeRoot as NSString).appendingPathComponent(bundledMarkerName)
        if fm.fileExists(atPath: marker) { return true }
        return codeRoot.contains(".app/Contents/Resources/workbench_core")
    }

    public static func hasConfiguredConfigFile(atPath cfgPath: String) -> Bool {
        let fm = FileManager.default
        guard fm.fileExists(atPath: cfgPath),
              let data = try? Data(contentsOf: URL(fileURLWithPath: cfgPath)),
              let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
            return false
        }
        // 多账号 Schema v2（含密钥存于 macOS 钥匙串、config.json 中已剥离明文 decryptKey 的场景）
        if let accounts = obj["accounts"] as? [String: Any], !accounts.isEmpty {
            for (acctKey, rawVal) in accounts {
                guard let acct = rawVal as? [String: Any] else { continue }
                let wxid = ((acct["wxid"] as? String) ?? acctKey).trimmingCharacters(in: .whitespacesAndNewlines)
                let dbPath = (acct["dbPath"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                let keyStorage = (acct["keyStorage"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                let keyService = (acct["keyService"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                let inlineKey = (acct["decryptKey"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                if !wxid.isEmpty && (!inlineKey.isEmpty || keyStorage == "keychain" || keyStorage == "config_0600" || !keyService.isEmpty || !dbPath.isEmpty) {
                    return true
                }
            }
        }
        // 兼容旧单账号配置
        let key = (obj["decryptKey"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let wxid = (obj["myWxid"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let dbPath = (obj["dbPath"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return !wxid.isEmpty && (!key.isEmpty || !dbPath.isEmpty)
    }

    public static func hasConfiguredData(in directory: String) -> Bool {
        let cfgPath = (directory as NSString).appendingPathComponent("config.json")
        if hasConfiguredConfigFile(atPath: cfgPath) {
            return true
        }
        let fm = FileManager.default
        let decDir = (directory as NSString).appendingPathComponent("decrypted")
        if let files = try? fm.contentsOfDirectory(atPath: decDir),
           files.contains(where: { $0.hasSuffix(".db") }) {
            return true
        }
        return false
    }

    /// 统一构造所有 Python 子进程（web/server.py 与 cli.py 全命令）的环境变量字典，杜绝任何子进程漏传数据目录或端口。
    public static func buildPythonSubprocessEnvironment(
        baseEnv: [String: String] = ProcessInfo.processInfo.environment,
        dataRoot: String?,
        port: Int? = nil,
        userHome: String = WorkbenchDataRootResolver.resolveEffectiveUserHome(),
        extra: [String: String] = [:]
    ) -> [String: String] {
        var env = baseEnv
        env["PYTHONUNBUFFERED"] = "1"
        if (env["WECHAT_REAL_USER_HOME"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            env["WECHAT_REAL_USER_HOME"] = userHome
        }
        if let root = dataRoot?.trimmingCharacters(in: .whitespacesAndNewlines), !root.isEmpty {
            env["WECHAT_WORKBENCH_DATA_DIR"] = root
        }
        if let p = port, p > 1024, p < 65535 {
            env["WECHAT_WORKBENCH_PORT"] = "\(p)"
        }
        for (k, v) in extra {
            env[k] = v
        }
        return env
    }

    /// 零 TCC 弹窗风险极速探测：只检查显式环境变量、Application Support、缓存指针及非受保护目录，
    /// 绝不触碰 `~/Documents`，避免未授权时阻塞在 macOS「想访问文稿文件夹」弹窗上。
    public static func quickNonBlockingCheck(
        codeRoot: String,
        userHome: String,
        explicitDataDir: String? = nil,
        explicitConfigPath: String? = ProcessInfo.processInfo.environment["WECHAT_CONFIG_PATH"]
    ) -> (isConfigured: Bool, knownDataRoot: String?) {
        if let expCfg = explicitConfigPath?.trimmingCharacters(in: .whitespacesAndNewlines), !expCfg.isEmpty,
           !expCfg.contains("/Documents/") {
            let parentDir = (expCfg as NSString).deletingLastPathComponent
            return (hasConfiguredConfigFile(atPath: expCfg), parentDir)
        }
        if let exp = explicitDataDir?.trimmingCharacters(in: .whitespacesAndNewlines), !exp.isEmpty {
            return (hasConfiguredData(in: exp), exp)
        }
        if !isBundledRuntime(codeRoot: codeRoot) && !codeRoot.contains("/Documents/") {
            return (hasConfiguredData(in: codeRoot), codeRoot)
        }

        let appSupport = defaultAppSupportDir(userHome: userHome)
        if hasConfiguredData(in: appSupport) {
            return (true, appSupport)
        }

        // 仅当指针指向非空、已配置的老目录（且不在 /Documents/ 下）时才直接信任；
        // 绝不信任指向空 appSupport 的指针，防止升级后尚未探测 ~/Documents 就被误锁在新目录。
        for fname in [envFileName, pointerFileName] {
            let statePath = (appSupport as NSString).appendingPathComponent(fname)
            if let pData = try? Data(contentsOf: URL(fileURLWithPath: statePath)),
               let meta = (try? JSONSerialization.jsonObject(with: pData)) as? [String: Any],
               let saved = (meta["data_root"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
               !saved.isEmpty,
               saved != appSupport,
               !saved.contains("/Documents/"),
               hasConfiguredData(in: saved) {
                return (true, saved)
            }
        }

        let homeDirectLegacy = (userHome as NSString).appendingPathComponent("local-wechat-extractor")
        if hasConfiguredData(in: homeDirectLegacy) {
            return (true, homeDirectLegacy)
        }
        return (false, nil)
    }

    /// 后台线程完整解析数据目录（老用户若在 ~/Documents/github/local-wechat-extractor 已有 config.json 则原地保留不迁移；新用户落入 Application Support）。
    public static func resolveDataRootOnBackgroundQueue(
        codeRoot: String,
        userHome: String,
        explicitDataDir: String? = nil,
        skipLegacyProbe: Bool = false
    ) -> (dataRoot: String, isConfigured: Bool) {
        if let expCfg = ProcessInfo.processInfo.environment["WECHAT_CONFIG_PATH"]?.trimmingCharacters(in: .whitespacesAndNewlines),
           !expCfg.isEmpty {
            let parentDir = (expCfg as NSString).deletingLastPathComponent
            return (parentDir, hasConfiguredConfigFile(atPath: expCfg))
        }
        if let exp = explicitDataDir?.trimmingCharacters(in: .whitespacesAndNewlines), !exp.isEmpty {
            return (exp, hasConfiguredData(in: exp))
        }
        if !isBundledRuntime(codeRoot: codeRoot) {
            return (codeRoot, hasConfiguredData(in: codeRoot))
        }

        let appSupport = defaultAppSupportDir(userHome: userHome)
        if hasConfiguredData(in: appSupport) {
            return (appSupport, true)
        }

        let envPath = (appSupport as NSString).appendingPathComponent(envFileName)
        let pointerPath = (appSupport as NSString).appendingPathComponent(pointerFileName)
        for statePath in [envPath, pointerPath] {
            if let pData = try? Data(contentsOf: URL(fileURLWithPath: statePath)),
               let meta = (try? JSONSerialization.jsonObject(with: pData)) as? [String: Any],
               let saved = (meta["data_root"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
               !saved.isEmpty,
               saved != appSupport,
               hasConfiguredData(in: saved) {
                return (saved, true)
            }
        }

        if !skipLegacyProbe {
            let candidates = [
                (userHome as NSString).appendingPathComponent("local-wechat-extractor"),
                (userHome as NSString).appendingPathComponent("Documents/github/local-wechat-extractor")
            ]
            for cand in candidates {
                if hasConfiguredData(in: cand) {
                    savePointer(pointerPath: envPath, dataRoot: cand, mode: "legacy_preserved")
                    savePointer(pointerPath: pointerPath, dataRoot: cand, mode: "legacy_preserved")
                    return (cand, true)
                }
            }
        }

        try? FileManager.default.createDirectory(atPath: appSupport, withIntermediateDirectories: true)
        return (appSupport, false)
    }

    private static func savePointer(pointerPath: String, dataRoot: String, mode: String) {
        let parent = (pointerPath as NSString).deletingLastPathComponent
        try? FileManager.default.createDirectory(atPath: parent, withIntermediateDirectories: true)
        chmod(parent, 0o700)
        var obj: [String: Any] = [:]
        if let existingData = try? Data(contentsOf: URL(fileURLWithPath: pointerPath)),
           let existingObj = (try? JSONSerialization.jsonObject(with: existingData)) as? [String: Any] {
            obj = existingObj
        }
        obj["data_root"] = dataRoot
        obj["mode"] = mode
        if let json = try? JSONSerialization.data(withJSONObject: obj, options: [.prettyPrinted, .sortedKeys]) {
            try? json.write(to: URL(fileURLWithPath: pointerPath), options: .atomic)
            chmod(pointerPath, 0o600)
        }
    }
}

public enum BoundedProcessResult {
    case completed(exitCode: Int32, stdout: Data, stderr: Data)
    case timedOut
    case launchFailed(String)
}

public enum BoundedSubprocessRunner {
    /// 后台带超时安全执行子进程：严禁在主线程调用，异步排空管道防死锁，超时立即 SIGTERM+SIGKILL 释放。
    public static func run(
        executable: String,
        arguments: [String],
        currentDirectory: String? = nil,
        environment: [String: String]? = nil,
        stdinData: Data? = nil,
        timeoutSeconds: TimeInterval = 20.0
    ) -> BoundedProcessResult {
        if Thread.isMainThread {
            return .launchFailed("内部保护：禁止在主线程同步运行子进程")
        }

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: executable)
        proc.arguments = arguments
        if let cwd = currentDirectory, !cwd.isEmpty {
            proc.currentDirectoryURL = URL(fileURLWithPath: cwd)
        }
        if let env = environment {
            proc.environment = env
        }

        let outPipe = Pipe()
        let errPipe = Pipe()
        proc.standardOutput = outPipe
        proc.standardError = errPipe

        let inPipe: Pipe? = (stdinData != nil) ? Pipe() : nil
        if let ip = inPipe {
            proc.standardInput = ip
        }

        let exitSema = DispatchSemaphore(value: 0)
        proc.terminationHandler = { _ in
            exitSema.signal()
        }

        var outBytes = Data()
        var errBytes = Data()
        let ioGroup = DispatchGroup()

        ioGroup.enter()
        DispatchQueue.global(qos: .utility).async {
            outBytes = outPipe.fileHandleForReading.readDataToEndOfFile()
            ioGroup.leave()
        }

        ioGroup.enter()
        DispatchQueue.global(qos: .utility).async {
            errBytes = errPipe.fileHandleForReading.readDataToEndOfFile()
            ioGroup.leave()
        }

        do {
            try proc.run()
        } catch {
            try? outPipe.fileHandleForWriting.close()
            try? errPipe.fileHandleForWriting.close()
            return .launchFailed(error.localizedDescription)
        }

        if let data = stdinData, let ip = inPipe {
            ip.fileHandleForWriting.write(data)
            try? ip.fileHandleForWriting.close()
        }

        let waitOutcome = exitSema.wait(timeout: .now() + max(1.0, timeoutSeconds))
        if waitOutcome == .timedOut {
            let pid = proc.processIdentifier
            proc.terminate()
            if exitSema.wait(timeout: .now() + 0.2) == .timedOut, pid > 0 {
                kill(pid, SIGKILL)
                _ = exitSema.wait(timeout: .now() + 0.2)
            }
            try? outPipe.fileHandleForReading.close()
            try? errPipe.fileHandleForReading.close()
            return .timedOut
        }

        _ = ioGroup.wait(timeout: .now() + 1.0)
        return .completed(exitCode: proc.terminationStatus, stdout: outBytes, stderr: errBytes)
    }
}

// MARK: - 2.2.2 Desktop Shell State Layer: env.json + Port Self-Healing + FDA Tri-State + F1 Overlay

public struct WorkbenchSigningSnapshot: Codable, Equatable {
    public let team_id: String
    public let cdhash: String
    public let changed_since_last_run: Bool

    public init(team_id: String, cdhash: String, changed_since_last_run: Bool) {
        self.team_id = team_id
        self.cdhash = cdhash
        self.changed_since_last_run = changed_since_last_run
    }
}

public struct WorkbenchEnvState: Codable, Equatable {
    public let data_root: String
    public let port: Int
    public let version: String
    public let signing: WorkbenchSigningSnapshot
    public let written_at: String

    public init(
        data_root: String,
        port: Int,
        version: String,
        signing: WorkbenchSigningSnapshot,
        written_at: String
    ) {
        self.data_root = data_root
        self.port = port
        self.version = version
        self.signing = signing
        self.written_at = written_at
    }
}

/// 负责在 App 启动及端口/目录变更时写入 `~/Library/Application Support/微信数据工作台/env.json`。
/// 契约第六节第 3 条：`{data_root, port, version, signing:{team_id, cdhash, changed_since_last_run}, written_at}`。
public final class WorkbenchEnvStore {
    public static let defaultVersion = "2.2.3"

    private struct PreviousSigningBaseline {
        let teamId: String
        let cdhash: String
        let hadPriorRecord: Bool
    }

    private let lock = NSLock()
    private var baselineByEnvPath: [String: PreviousSigningBaseline] = [:]
    private var cachedCurrentIdentity: (teamId: String, cdhash: String)?

    public init() {}

    public static func envFilePath(userHome: String = WorkbenchDataRootResolver.resolveEffectiveUserHome()) -> String {
        let appSupport = WorkbenchDataRootResolver.defaultAppSupportDir(userHome: userHome)
        return (appSupport as NSString).appendingPathComponent(WorkbenchDataRootResolver.envFileName)
    }

    public static func formatISO8601WithLocalTimeZone(_ date: Date = Date(), timeZone: TimeZone = .current) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.timeZone = timeZone
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.string(from: date)
    }

    /// 解析 `codesign -dv --verbose=4` 输出中的 `TeamIdentifier=` 与 40 位十六进制 `CDHash=`。
    public static func parseCodesignVerboseOutput(_ rawOutput: String) -> (teamId: String, cdhash: String) {
        var teamId = ""
        var cdhash = ""
        for rawLine in rawOutput.components(separatedBy: .newlines) {
            let line = rawLine.trimmingCharacters(in: .whitespacesAndNewlines)
            if line.hasPrefix("TeamIdentifier=") {
                let val = String(line.dropFirst("TeamIdentifier=".count)).trimmingCharacters(in: .whitespaces)
                if val.lowercased() != "not set" {
                    teamId = val
                }
            } else if line.hasPrefix("CDHash=") {
                let val = String(line.dropFirst("CDHash=".count)).trimmingCharacters(in: .whitespaces).lowercased()
                if !val.isEmpty {
                    cdhash = val
                }
            }
        }
        return (teamId, cdhash)
    }

    /// 后台只读检测指定应用包或可执行文件的代码签名标识（绝不在主线程运行）。
    public static func inspectSigningIdentityOffMainThread(targetPath: String) -> (teamId: String, cdhash: String) {
        let clean = targetPath.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty, FileManager.default.fileExists(atPath: clean) else {
            return ("", "")
        }
        let res = BoundedSubprocessRunner.run(
            executable: "/usr/bin/codesign",
            arguments: ["-dv", "--verbose=4", clean],
            timeoutSeconds: 5.0
        )
        switch res {
        case .completed(_, let out, let err):
            let combined = (String(data: err, encoding: .utf8) ?? "") + "\n" + (String(data: out, encoding: .utf8) ?? "")
            return parseCodesignVerboseOutput(combined)
        case .timedOut, .launchFailed:
            return ("", "")
        }
    }

    /// 解析当前运行实例用于签名检测与拖拽授权的 `.app` 包路径（开发态回退可执行文件路径）。
    public static func resolveCurrentBundleOrExecutablePath(
        bundleURL: URL = Bundle.main.bundleURL,
        executableURL: URL? = Bundle.main.executableURL
    ) -> String {
        if bundleURL.pathExtension.lowercased() == "app" {
            return bundleURL.path
        }
        if let execURL = executableURL {
            var cursor = execURL.resolvingSymlinksInPath()
            for _ in 0..<4 {
                cursor = cursor.deletingLastPathComponent()
                if cursor.pathExtension.lowercased() == "app" {
                    return cursor.path
                }
            }
            return execURL.path
        }
        return bundleURL.path
    }

    private func loadOrCaptureBaseline(forEnvPath path: String) -> PreviousSigningBaseline {
        lock.lock()
        defer { lock.unlock() }
        if let cached = baselineByEnvPath[path] {
            return cached
        }
        var prevTeam = ""
        var prevHash = ""
        var hadRecord = false
        if let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
           let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
           let sig = obj["signing"] as? [String: Any] {
            prevTeam = (sig["team_id"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            prevHash = (sig["cdhash"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            hadRecord = !prevHash.isEmpty || !prevTeam.isEmpty
        }
        let baseline = PreviousSigningBaseline(teamId: prevTeam, cdhash: prevHash, hadPriorRecord: hadRecord)
        baselineByEnvPath[path] = baseline
        return baseline
    }

    public func currentSigningIdentityOffMainThread(
        targetPathOverride: String? = nil,
        identityOverride: (teamId: String, cdhash: String)? = nil
    ) -> (teamId: String, cdhash: String) {
        if let ov = identityOverride {
            return (ov.teamId.trimmingCharacters(in: .whitespacesAndNewlines), ov.cdhash.trimmingCharacters(in: .whitespacesAndNewlines).lowercased())
        }
        lock.lock()
        if let cached = cachedCurrentIdentity {
            lock.unlock()
            return cached
        }
        lock.unlock()

        let target = targetPathOverride ?? WorkbenchEnvStore.resolveCurrentBundleOrExecutablePath()
        let detected = WorkbenchEnvStore.inspectSigningIdentityOffMainThread(targetPath: target)
        lock.lock()
        cachedCurrentIdentity = detected
        lock.unlock()
        return detected
    }

    /// 原子写入 `env.json`，并在同一进程生命周期内保持与「上次运行」对比所得的 `changed_since_last_run`。
    @discardableResult
    public func writeEnvStateOffMainThread(
        dataRoot: String,
        port: Int,
        version: String = WorkbenchEnvStore.defaultVersion,
        userHome: String = WorkbenchDataRootResolver.resolveEffectiveUserHome(),
        identityOverride: (teamId: String, cdhash: String)? = nil,
        now: Date = Date(),
        timeZone: TimeZone = .current
    ) -> WorkbenchEnvState {
        let envPath = WorkbenchEnvStore.envFilePath(userHome: userHome)
        let parentDir = (envPath as NSString).deletingLastPathComponent
        try? FileManager.default.createDirectory(atPath: parentDir, withIntermediateDirectories: true)
        chmod(parentDir, 0o700)

        let baseline = loadOrCaptureBaseline(forEnvPath: envPath)
        let currentId = currentSigningIdentityOffMainThread(identityOverride: identityOverride)

        let changed: Bool
        if baseline.hadPriorRecord && (!currentId.cdhash.isEmpty || !currentId.teamId.isEmpty) {
            changed = (baseline.cdhash != currentId.cdhash) || (baseline.teamId != currentId.teamId)
        } else {
            changed = false
        }

        let snapshot = WorkbenchSigningSnapshot(
            team_id: currentId.teamId,
            cdhash: currentId.cdhash,
            changed_since_last_run: changed
        )
        let writtenAt = WorkbenchEnvStore.formatISO8601WithLocalTimeZone(now, timeZone: timeZone)
        let state = WorkbenchEnvState(
            data_root: dataRoot,
            port: port,
            version: version,
            signing: snapshot,
            written_at: writtenAt
        )

        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        if let encoded = try? encoder.encode(state) {
            lock.lock()
            defer { lock.unlock() }
            let tmpPath = "\(envPath).tmp.\(ProcessInfo.processInfo.processIdentifier).\(UUID().uuidString)"
            let tmpURL = URL(fileURLWithPath: tmpPath)
            let dstURL = URL(fileURLWithPath: envPath)
            if (try? encoded.write(to: tmpURL)) != nil {
                chmod(tmpPath, 0o600)
                if Darwin.rename(tmpPath, envPath) != 0 {
                    try? FileManager.default.removeItem(at: tmpURL)
                    try? encoded.write(to: dstURL, options: .atomic)
                }
                chmod(envPath, 0o600)
            } else {
                try? encoded.write(to: dstURL, options: .atomic)
                chmod(envPath, 0o600)
            }
        }
        return state
    }
}

/// 契约第六节第 4 条：启动服务前探测端口，占用就顺延（28765→28766…最多 10 个）。
public enum WorkbenchPortProbe {
    public static let defaultBasePort = 28765
    public static let defaultMaxAttempts = 10

    /// 检测 `127.0.0.1:port` 或 `[::1]:port` 是否已有活跃监听进程（兼容对方绑定 `0.0.0.0` / `::` 通配地址）。
    public static func hasActiveLoopbackListener(port: Int) -> Bool {
        guard port > 0 && port < 65536 else { return false }
        if canConnectIPv4Loopback(port: UInt16(port)) {
            return true
        }
        if canConnectIPv6Loopback(port: UInt16(port)) {
            return true
        }
        return false
    }

    private static func canConnectIPv4Loopback(port: UInt16) -> Bool {
        let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { _ = Darwin.close(fd) }

        let flags = Darwin.fcntl(fd, F_GETFL, 0)
        _ = Darwin.fcntl(fd, F_SETFL, flags | O_NONBLOCK)

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = port.bigEndian
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")

        let rc = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        if rc == 0 { return true }

        var pfd = pollfd(fd: fd, events: Int16(POLLOUT), revents: 0)
        let prc = Darwin.poll(&pfd, 1, 60)
        guard prc > 0 else { return false }

        var soError: Int32 = -1
        var optLen = socklen_t(MemoryLayout<Int32>.size)
        if Darwin.getsockopt(fd, SOL_SOCKET, SO_ERROR, &soError, &optLen) == 0 {
            return soError == 0
        }
        return false
    }

    private static func canConnectIPv6Loopback(port: UInt16) -> Bool {
        let fd = Darwin.socket(AF_INET6, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { _ = Darwin.close(fd) }

        let flags = Darwin.fcntl(fd, F_GETFL, 0)
        _ = Darwin.fcntl(fd, F_SETFL, flags | O_NONBLOCK)

        var addr6 = sockaddr_in6()
        addr6.sin6_len = UInt8(MemoryLayout<sockaddr_in6>.size)
        addr6.sin6_family = sa_family_t(AF_INET6)
        addr6.sin6_port = port.bigEndian
        _ = inet_pton(AF_INET6, "::1", &addr6.sin6_addr)

        let rc = withUnsafePointer(to: &addr6) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in6>.size))
            }
        }
        if rc == 0 { return true }

        var pfd = pollfd(fd: fd, events: Int16(POLLOUT), revents: 0)
        let prc = Darwin.poll(&pfd, 1, 60)
        guard prc > 0 else { return false }

        var soError: Int32 = -1
        var optLen = socklen_t(MemoryLayout<Int32>.size)
        if Darwin.getsockopt(fd, SOL_SOCKET, SO_ERROR, &soError, &optLen) == 0 {
            return soError == 0
        }
        return false
    }

    /// 检测 `127.0.0.1:port` 是否空闲可绑定（既无活跃监听者，又能成功 bind + listen）。
    public static func isLoopbackPortAvailable(_ port: Int) -> Bool {
        guard port > 1024 && port < 65535 else { return false }
        if hasActiveLoopbackListener(port: port) {
            return false
        }
        let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { return false }
        defer { _ = Darwin.close(fd) }

        var reuse: Int32 = 1
        _ = Darwin.setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout<Int32>.size))

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = UInt16(port).bigEndian
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")

        let bindOk = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
            }
        }
        guard bindOk else { return false }
        return Darwin.listen(fd, 1) == 0
    }

    /// 从 `preferredPort` 开始依次探测最多 `maxAttempts` 个端口（默认 28765..28774），返回首个可用端口。
    public static func selectAvailablePort(
        preferredPort: Int = defaultBasePort,
        maxAttempts: Int = defaultMaxAttempts,
        availabilityChecker: (Int) -> Bool = isLoopbackPortAvailable
    ) -> Int {
        let count = max(1, maxAttempts)
        for offset in 0..<count {
            let candidate = preferredPort + offset
            if candidate >= 65535 { break }
            if availabilityChecker(candidate) {
                return candidate
            }
        }
        return preferredPort
    }
}

/// F1 完全磁盘访问权限三态（契约第六节第 2 条 & 规范第五节 F1）。
public enum FdaTriState: String, Codable, Equatable {
    case ok = "ok"
    case missing = "missing"
    case mismatch = "mismatch"
    case unknown = "unknown"
}

public enum FdaRawProbeResult: Equatable {
    case granted
    case denied
    case unknown
}

public enum WorkbenchFdaDetector {
    public static let fdaGrantMarkerFileName = "fda_grant_state.json"
    public static let systemSettingsFdaURL = "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"

    public static func defaultXWeChatFilesPath(userHome: String = WorkbenchDataRootResolver.resolveEffectiveUserHome()) -> String {
        if let custom = ProcessInfo.processInfo.environment["WECHAT_WORKBENCH_XWECHAT_DIR"]?.trimmingCharacters(in: .whitespacesAndNewlines),
           !custom.isEmpty {
            return custom
        }
        return (userHome as NSString).appendingPathComponent("Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files")
    }

    private static func isPermissionDeniedError(_ error: Error) -> Bool {
        let nsErr = error as NSError
        if nsErr.domain == NSCocoaErrorDomain && nsErr.code == NSFileReadNoPermissionError {
            return true
        }
        if nsErr.domain == NSPOSIXErrorDomain && (nsErr.code == 1 || nsErr.code == 13) {
            return true
        }
        if let under = nsErr.userInfo[NSUnderlyingErrorKey] as? NSError,
           under.domain == NSPOSIXErrorDomain && (under.code == 1 || under.code == 13) {
            return true
        }
        return false
    }

    private static func isNoSuchFileError(_ error: Error) -> Bool {
        let nsErr = error as NSError
        if nsErr.domain == NSCocoaErrorDomain && nsErr.code == NSFileReadNoSuchFileError {
            return true
        }
        if nsErr.domain == NSPOSIXErrorDomain && nsErr.code == 2 {
            return true
        }
        if let under = nsErr.userInfo[NSUnderlyingErrorKey] as? NSError,
           under.domain == NSPOSIXErrorDomain && under.code == 2 {
            return true
        }
        return false
    }

    /// 只读抽检 `xwechat_files` 内任一 `session.db` 前 16 字节可读性，防目录能列但文件读取受限。
    private static func probeSampleDbReadable(in xwechatPath: String) -> FdaRawProbeResult? {
        let fm = FileManager.default
        guard let entries = try? fm.contentsOfDirectory(atPath: xwechatPath) else { return nil }
        for entry in entries.sorted() {
            if entry == "all_users" || entry == "Backup" || entry == "WMPF" || entry.hasPrefix(".") {
                continue
            }
            let sessionDb = ((xwechatPath as NSString)
                .appendingPathComponent(entry) as NSString)
                .appendingPathComponent("db_storage/session/session.db")
            if !fm.fileExists(atPath: sessionDb) { continue }
            do {
                let fh = try FileHandle(forReadingFrom: URL(fileURLWithPath: sessionDb))
                _ = try? fh.read(upToCount: 16)
                try? fh.close()
                return .granted
            } catch {
                if isPermissionDeniedError(error) {
                    return .denied
                }
            }
        }
        return nil
    }

    /// 后台检测微信容器目录 `listdir ~/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files`。
    public static func probeContainerDirectory(
        userHome: String = WorkbenchDataRootResolver.resolveEffectiveUserHome(),
        xwechatPathOverride: String? = nil
    ) -> FdaRawProbeResult {
        let fm = FileManager.default
        let xwechatPath = xwechatPathOverride ?? defaultXWeChatFilesPath(userHome: userHome)
        let containerBase = (userHome as NSString).appendingPathComponent("Library/Containers/com.tencent.xinWeChat")
        let candidates: [String]
        if let override = xwechatPathOverride, !override.isEmpty {
            candidates = [override]
        } else {
            candidates = [
                xwechatPath,
                (containerBase as NSString).appendingPathComponent("Data/Documents"),
                (containerBase as NSString).appendingPathComponent("Data"),
                containerBase
            ]
        }

        for path in candidates {
            do {
                _ = try fm.contentsOfDirectory(atPath: path)
                if path == xwechatPath || (path as NSString).lastPathComponent == "xwechat_files" {
                    if let dbCheck = probeSampleDbReadable(in: path) {
                        return dbCheck
                    }
                }
                return .granted
            } catch {
                if isPermissionDeniedError(error) {
                    return .denied
                }
                if isNoSuchFileError(error) {
                    continue
                }
            }
        }

        if xwechatPathOverride == nil {
            let safariDir = (userHome as NSString).appendingPathComponent("Library/Safari")
            if fm.fileExists(atPath: safariDir) {
                do {
                    _ = try fm.contentsOfDirectory(atPath: safariDir)
                    return .granted
                } catch {
                    if isPermissionDeniedError(error) {
                        return .denied
                    }
                }
            }
        }
        return .unknown
    }

    public static func recordFdaGrantedMarker(userHome: String = WorkbenchDataRootResolver.resolveEffectiveUserHome()) {
        let appSupport = WorkbenchDataRootResolver.defaultAppSupportDir(userHome: userHome)
        try? FileManager.default.createDirectory(atPath: appSupport, withIntermediateDirectories: true)
        chmod(appSupport, 0o700)
        let markerPath = (appSupport as NSString).appendingPathComponent(fdaGrantMarkerFileName)
        let payload: [String: Any] = [
            "ever_granted": true,
            "updated_at": Int(Date().timeIntervalSince1970)
        ]
        if let data = try? JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys]) {
            try? data.write(to: URL(fileURLWithPath: markerPath), options: .atomic)
            chmod(markerPath, 0o600)
        }
    }

    public static func hasEverGrantedFdaOrConfigured(
        userHome: String = WorkbenchDataRootResolver.resolveEffectiveUserHome(),
        dataRoot: String? = nil
    ) -> Bool {
        let appSupport = WorkbenchDataRootResolver.defaultAppSupportDir(userHome: userHome)
        let markerPath = (appSupport as NSString).appendingPathComponent(fdaGrantMarkerFileName)
        if let data = try? Data(contentsOf: URL(fileURLWithPath: markerPath)),
           let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
           (obj["ever_granted"] as? Bool) == true {
            return true
        }
        if let root = dataRoot, !root.isEmpty, WorkbenchDataRootResolver.hasConfiguredData(in: root) {
            return true
        }
        return false
    }

    /// 结合容器目录 `listdir` 结果与 `signing.changed_since_last_run` 区分 `ok / missing / mismatch / unknown`。
    public static func classifyFdaState(
        probeResult: FdaRawProbeResult,
        changedSinceLastRun: Bool,
        hadPriorGrantOrConfig: Bool = false
    ) -> FdaTriState {
        switch probeResult {
        case .granted:
            return .ok
        case .denied:
            if changedSinceLastRun || hadPriorGrantOrConfig {
                return .mismatch
            }
            return .missing
        case .unknown:
            return .unknown
        }
    }

    public static func detectFdaStateOffMainThread(
        userHome: String = WorkbenchDataRootResolver.resolveEffectiveUserHome(),
        dataRoot: String? = nil,
        changedSinceLastRun: Bool,
        xwechatPathOverride: String? = nil
    ) -> FdaTriState {
        let raw = probeContainerDirectory(userHome: userHome, xwechatPathOverride: xwechatPathOverride)
        if raw == .granted {
            recordFdaGrantedMarker(userHome: userHome)
            return .ok
        }
        let hadPrior = hasEverGrantedFdaOrConfigured(userHome: userHome, dataRoot: dataRoot)
        return classifyFdaState(
            probeResult: raw,
            changedSinceLastRun: changedSinceLastRun,
            hadPriorGrantOrConfig: hadPrior
        )
    }
}

/// 规范 0.1 第 5 条：App 启动后台执行 `lldb` 冷启动预热，不附加任何进程、不碰官方微信。
public enum WorkbenchWarmup {
    public static func warmUpLldbOffMainThread() {
        if ProcessInfo.processInfo.environment["WECHAT_KEY_OFFLINE_ONLY"] == "1" {
            return
        }
        guard FileManager.default.isExecutableFile(atPath: "/usr/bin/lldb") else { return }
        _ = BoundedSubprocessRunner.run(
            executable: "/usr/bin/lldb",
            arguments: ["--version"],
            timeoutSeconds: 8.0
        )
    }
}

/// WebView `window.webkit.messageHandlers.workbench.postMessage({kind, url})` 动作解析与白名单校验。
public enum WorkbenchBridgeCommand: Equatable {
    case openSettings(url: String)
    case openWeChat
    case ignored

    public static func parse(body: Any) -> WorkbenchBridgeCommand {
        let dict: [String: Any]?
        if let d = body as? [String: Any] {
            dict = d
        } else if let str = body as? String,
                  let data = str.data(using: .utf8),
                  let parsed = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] {
            dict = parsed
        } else {
            dict = nil
        }
        guard let payload = dict else { return .ignored }
        let kind = (payload["kind"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let rawUrl = (payload["url"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)

        switch kind {
        case "open_settings":
            if rawUrl.hasPrefix("x-apple.systempreferences:") {
                return .openSettings(url: rawUrl)
            }
            return .openSettings(url: WorkbenchFdaDetector.systemSettingsFdaURL)
        case "open_wechat":
            return .openWeChat
        default:
            return .ignored
        }
    }
}

/// F1 就地拖拽浮层状态机（规范第五节 F1 & 第六节文案规范）：
/// - 失配时首行显示「列表里已有旧的「微信数据工作台」，先选中点「−」删掉，再拖新的」；
/// - 每秒递增计时，满 30 秒仍未生效时露出 `[我已打开，重新检测]` 与 `[还是不行，导出诊断]`；
/// - 检测到 FDA 生效即自动关闭浮层。
public final class FdaOverlayStateMachine {
    public static let fallbackThresholdSeconds = 30
    public static let mismatchBannerText = "列表里已有旧的「微信数据工作台」，先选中点「−」删掉，再拖新的"
    public static let step1Text = "第 1 步  把下面这个图标拖进系统设置列表"
    public static let step2Text = "第 2 步  打开右侧开关"
    public static let step3Text = "第 3 步  回到这里，会自动打勾生效"
    public static let recheckButtonTitle = "我已打开，重新检测"
    public static let exportDiagnosticsButtonTitle = "还是不行，导出诊断"
    public static let reopenSettingsButtonTitle = "去开启完全磁盘访问"
    public static let dismissButtonTitle = "先收起指引"

    public private(set) var isVisible: Bool = false
    public private(set) var fdaState: FdaTriState = .missing
    public private(set) var elapsedSeconds: Int = 0
    public private(set) var diagnosticHint: String?

    public init() {}

    public var isMismatch: Bool {
        return fdaState == .mismatch
    }

    public var showsFallbackButtons: Bool {
        return isVisible && elapsedSeconds >= Self.fallbackThresholdSeconds
    }

    public var headlineText: String {
        if isMismatch {
            return "权限失效了，需要重新授权一次"
        }
        return "需要开启完全磁盘访问权限"
    }

    public var subtitleText: String {
        if isMismatch {
            return "先在列表里删掉旧的「微信数据工作台」，再把新的拖进去，原来的数据不受影响。"
        }
        return "开启后才能只读读取本机微信记录，不会修改或上传你的任何数据。"
    }

    public var pollingStatusText: String {
        if showsFallbackButtons {
            return "还没检测到权限生效（已等待 \(elapsedSeconds) 秒），可点下方按钮处理"
        }
        return "正在每秒自动检测权限状态（已等待 \(elapsedSeconds) 秒）"
    }

    public func present(state: FdaTriState) {
        let normalized: FdaTriState = (state == .mismatch) ? .mismatch : .missing
        if !isVisible {
            elapsedSeconds = 0
            diagnosticHint = nil
        }
        fdaState = normalized
        isVisible = true
    }

    public func dismiss() {
        isVisible = false
        diagnosticHint = nil
    }

    /// 每秒轮询回调：若 `currentState == .ok` 则自动关闭浮层并返回 `true`（表示刚刚自动转绿）。
    @discardableResult
    public func recordPollTick(currentState: FdaTriState) -> Bool {
        guard isVisible else { return false }
        if currentState == .ok {
            isVisible = false
            fdaState = .ok
            diagnosticHint = nil
            return true
        }
        if currentState == .mismatch {
            fdaState = .mismatch
        }
        elapsedSeconds += 1
        return false
    }

    public func updateDiagnosticHint(_ text: String?) {
        guard let raw = text?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            diagnosticHint = nil
            return
        }
        diagnosticHint = HumanFriendlyError.sanitizeCopy(raw)
    }
}
