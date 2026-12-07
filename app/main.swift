import Cocoa
import WebKit

private final class WeakScriptMessageProxy: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(target: WKScriptMessageHandler) {
        self.target = target
    }
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.userContentController(userContentController, didReceive: message)
    }
}

/// F1 就地浮层内可拖拽的本应用图标卡片（拖拽内容为本 `.app` bundle 的 file URL，拖入系统设置列表时显示 `+`）。
final class DraggableAppBundleCardView: NSView, NSDraggingSource {
    var appBundleURL: URL {
        didSet {
            iconView.image = DraggableAppBundleCardView.loadBundleIcon(for: appBundleURL)
        }
    }
    private let iconView = NSImageView()
    private let titleLabel = NSTextField(labelWithString: "微信数据工作台")
    private let hintLabel = NSTextField(labelWithString: "按住这个图标，拖进系统设置「完全磁盘访问权限」列表")
    private let dragPill = NSTextField(labelWithString: "⋮⋮ 按住拖出")

    init(frame frameRect: NSRect, appBundleURL: URL) {
        self.appBundleURL = appBundleURL
        super.init(frame: frameRect)
        wantsLayer = true
        layer?.cornerRadius = 10
        layer?.borderWidth = 1.5
        layer?.borderColor = OnboardingViewController.brandGreen.withAlphaComponent(0.75).cgColor
        layer?.backgroundColor = NSColor(calibratedRed: 0.945, green: 0.988, blue: 0.96, alpha: 1.0).cgColor

        iconView.image = DraggableAppBundleCardView.loadBundleIcon(for: appBundleURL)
        iconView.imageScaling = .scaleProportionallyUpOrDown
        iconView.frame = NSRect(x: 16, y: (frameRect.height - 48) / 2, width: 48, height: 48)
        addSubview(iconView)

        titleLabel.font = NSFont.systemFont(ofSize: 14, weight: .bold)
        titleLabel.textColor = NSColor(calibratedWhite: 0.10, alpha: 1.0)
        titleLabel.frame = NSRect(x: 76, y: frameRect.height - 32, width: frameRect.width - 190, height: 20)
        addSubview(titleLabel)

        hintLabel.font = NSFont.systemFont(ofSize: 12, weight: .regular)
        hintLabel.textColor = NSColor(calibratedWhite: 0.34, alpha: 1.0)
        hintLabel.frame = NSRect(x: 76, y: 12, width: frameRect.width - 190, height: 18)
        addSubview(hintLabel)

        dragPill.alignment = .center
        dragPill.font = NSFont.systemFont(ofSize: 12, weight: .semibold)
        dragPill.textColor = OnboardingViewController.deepGreen
        dragPill.wantsLayer = true
        dragPill.drawsBackground = false
        dragPill.layer?.cornerRadius = 13
        dragPill.layer?.backgroundColor = OnboardingViewController.brandGreen.withAlphaComponent(0.16).cgColor
        dragPill.frame = NSRect(x: frameRect.width - 108, y: (frameRect.height - 26) / 2, width: 92, height: 26)
        addSubview(dragPill)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    private static func loadBundleIcon(for url: URL) -> NSImage {
        let img = NSWorkspace.shared.icon(forFile: url.path)
        img.size = NSSize(width: 48, height: 48)
        return img
    }

    override func resetCursorRects() {
        super.resetCursorRects()
        addCursorRect(bounds, cursor: .openHand)
    }

    func draggingSession(_ session: NSDraggingSession, sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation {
        return .copy
    }

    override func mouseDown(with event: NSEvent) {
        let dragURL = appBundleURL.standardizedFileURL
        let dragItem = NSDraggingItem(pasteboardWriter: dragURL as NSURL)
        let dragImage = DraggableAppBundleCardView.loadBundleIcon(for: dragURL)
        dragImage.size = NSSize(width: 52, height: 52)
        let iconRect = NSRect(x: 16, y: (bounds.height - 52) / 2, width: 52, height: 52)
        dragItem.setDraggingFrame(iconRect, contents: dragImage)
        beginDraggingSession(with: [dragItem], event: event, source: self)
    }
}

/// 规范第五节 F1：App 内就地拖拽授权浮层（不跟随系统设置窗口）。
final class FdaDragOverlayView: NSView {
    let stateMachine: FdaOverlayStateMachine
    private let cardView = FlippedView()
    private let draggableCardView: DraggableAppBundleCardView

    var onReopenSettings: (() -> Void)?
    var onManualRecheck: (() -> Void)?
    var onExportDiagnostics: (() -> Void)?
    var onRevealDiagnostics: (() -> Void)?
    var onDismiss: (() -> Void)?

    private var pollingStatusLabel: NSTextField?
    private var exportButton: NSButton?
    private var isExportingDiagnostics: Bool = false
    private var hasExportedDiagnosticFile: Bool = false
    private var lastLayoutSignature: String = ""

    static let cardWidth: CGFloat = 560

    init(frame frameRect: NSRect, stateMachine: FdaOverlayStateMachine, appBundleURL: URL) {
        self.stateMachine = stateMachine
        self.draggableCardView = DraggableAppBundleCardView(
            frame: NSRect(x: 24, y: 0, width: Self.cardWidth - 48, height: 72),
            appBundleURL: appBundleURL
        )
        super.init(frame: frameRect)
        wantsLayer = true
        layer?.backgroundColor = NSColor.black.withAlphaComponent(0.34).cgColor
        autoresizingMask = [.width, .height]

        cardView.wantsLayer = true
        cardView.layer?.cornerRadius = 14
        cardView.layer?.backgroundColor = NSColor.white.cgColor
        cardView.layer?.borderWidth = 1
        cardView.layer?.borderColor = NSColor(calibratedWhite: 0.84, alpha: 1.0).cgColor
        cardView.layer?.shadowColor = NSColor.black.cgColor
        cardView.layer?.shadowOpacity = 0.16
        cardView.layer?.shadowOffset = NSSize(width: 0, height: -6)
        cardView.layer?.shadowRadius = 18
        addSubview(cardView)

        syncWithStateMachine(forceLayout: true)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    var currentDraggableBundleURL: URL {
        get { draggableCardView.appBundleURL }
        set { draggableCardView.appBundleURL = newValue }
    }

    func setExportingDiagnostics(_ exporting: Bool, hasExportedFile: Bool) {
        isExportingDiagnostics = exporting
        hasExportedDiagnosticFile = hasExportedFile
        syncWithStateMachine(forceLayout: true)
    }

    override func mouseDown(with event: NSEvent) {
        // 拦截背景点击，保持就地浮层焦点稳定
    }

    override func resizeSubviews(withOldSize oldSize: NSSize) {
        super.resizeSubviews(withOldSize: oldSize)
        centerCard()
    }

    private func centerCard() {
        let w = cardView.frame.width
        let h = cardView.frame.height
        let x = max(16, floor((bounds.width - w) / 2))
        let y = max(16, floor((bounds.height - h) / 2))
        cardView.frame.origin = NSPoint(x: x, y: y)
    }

    private func symbolImageView(_ name: String, tint: NSColor, size: CGFloat) -> NSImageView {
        let iv = NSImageView(frame: NSRect(x: 0, y: 0, width: size, height: size))
        if #available(macOS 11.0, *),
           let baseImg = NSImage(systemSymbolName: name, accessibilityDescription: nil) {
            let cfg = NSImage.SymbolConfiguration(pointSize: size * 0.86, weight: .semibold)
            iv.image = baseImg.withSymbolConfiguration(cfg) ?? baseImg
            iv.contentTintColor = tint
        }
        return iv
    }

    /// 同步状态机到界面：常规每秒跳动仅原地更新计时文案，避免打断正在进行的图标拖拽手势。
    func syncWithStateMachine(forceLayout: Bool = false) {
        let sig = "\(stateMachine.isMismatch)|\(stateMachine.showsFallbackButtons)|\(stateMachine.diagnosticHint ?? "")|\(isExportingDiagnostics)|\(hasExportedDiagnosticFile)"
        if !forceLayout && sig == lastLayoutSignature, let lbl = pollingStatusLabel {
            lbl.stringValue = stateMachine.pollingStatusText
            return
        }
        lastLayoutSignature = sig
        rebuildCardLayout()
    }

    private func rebuildCardLayout() {
        let W = Self.cardWidth
        cardView.subviews.forEach { sub in
            if sub !== draggableCardView {
                sub.removeFromSuperview()
            }
        }
        if draggableCardView.superview == nil {
            cardView.addSubview(draggableCardView)
        }

        var y: CGFloat = 20

        // 1. 失配时首行醒目提示（严格按任务书与契约第六节第 2 条）
        if stateMachine.isMismatch {
            let banner = FlippedView(frame: NSRect(x: 24, y: y, width: W - 48, height: 42))
            banner.wantsLayer = true
            banner.layer?.cornerRadius = 9
            banner.layer?.borderWidth = 1
            banner.layer?.borderColor = NSColor.systemOrange.withAlphaComponent(0.75).cgColor
            banner.layer?.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.96, blue: 0.88, alpha: 1.0).cgColor

            let warnIcon = symbolImageView("exclamationmark.triangle.fill", tint: .systemOrange, size: 18)
            warnIcon.frame.origin = NSPoint(x: 12, y: 12)
            banner.addSubview(warnIcon)

            let bannerLbl = NSTextField(wrappingLabelWithString: FdaOverlayStateMachine.mismatchBannerText)
            bannerLbl.font = NSFont.systemFont(ofSize: 12.8, weight: .bold)
            bannerLbl.textColor = NSColor(calibratedRed: 0.66, green: 0.26, blue: 0.0, alpha: 1.0)
            bannerLbl.frame = NSRect(x: 36, y: 11, width: W - 96, height: 20)
            banner.addSubview(bannerLbl)

            cardView.addSubview(banner)
            y += 54
        }

        // 2. 标题行 + 右上角收起按钮
        let headerIconName = stateMachine.isMismatch ? "exclamationmark.triangle.fill" : "xmark.octagon.fill"
        let headerTint: NSColor = stateMachine.isMismatch ? .systemOrange : .systemRed
        let headIcon = symbolImageView(headerIconName, tint: headerTint, size: 22)
        headIcon.frame.origin = NSPoint(x: 24, y: y + 2)
        cardView.addSubview(headIcon)

        let titleLbl = NSTextField(labelWithString: stateMachine.headlineText)
        titleLbl.font = NSFont.systemFont(ofSize: 17, weight: .bold)
        titleLbl.textColor = NSColor(calibratedWhite: 0.10, alpha: 1.0)
        titleLbl.frame = NSRect(x: 52, y: y, width: W - 184, height: 24)
        cardView.addSubview(titleLbl)

        let closeBtn = NSButton(title: FdaOverlayStateMachine.dismissButtonTitle, target: self, action: #selector(handleDismissClicked))
        closeBtn.bezelStyle = .rounded
        closeBtn.font = NSFont.systemFont(ofSize: 12)
        closeBtn.frame = NSRect(x: W - 124, y: y - 2, width: 100, height: 28)
        cardView.addSubview(closeBtn)
        y += 32

        let subLbl = NSTextField(wrappingLabelWithString: stateMachine.subtitleText)
        subLbl.font = NSFont.systemFont(ofSize: 12.5)
        subLbl.textColor = NSColor(calibratedWhite: 0.34, alpha: 1.0)
        subLbl.frame = NSRect(x: 24, y: y, width: W - 48, height: 20)
        cardView.addSubview(subLbl)
        y += 30

        // 3. 三步就地引导 + 可拖拽应用包图标
        let step1Lbl = NSTextField(labelWithString: FdaOverlayStateMachine.step1Text)
        step1Lbl.font = NSFont.systemFont(ofSize: 13.5, weight: .semibold)
        step1Lbl.textColor = NSColor(calibratedWhite: 0.14, alpha: 1.0)
        step1Lbl.frame = NSRect(x: 24, y: y, width: W - 48, height: 20)
        cardView.addSubview(step1Lbl)
        y += 26

        draggableCardView.frame = NSRect(x: 24, y: y, width: W - 48, height: 72)
        y += 84

        let step2Lbl = NSTextField(labelWithString: FdaOverlayStateMachine.step2Text)
        step2Lbl.font = NSFont.systemFont(ofSize: 13.5, weight: .semibold)
        step2Lbl.textColor = NSColor(calibratedWhite: 0.14, alpha: 1.0)
        step2Lbl.frame = NSRect(x: 24, y: y, width: W - 48, height: 20)
        cardView.addSubview(step2Lbl)
        y += 26

        let step3Lbl = NSTextField(labelWithString: FdaOverlayStateMachine.step3Text)
        step3Lbl.font = NSFont.systemFont(ofSize: 13.5, weight: .semibold)
        step3Lbl.textColor = NSColor(calibratedWhite: 0.14, alpha: 1.0)
        step3Lbl.frame = NSRect(x: 24, y: y, width: W - 48, height: 20)
        cardView.addSubview(step3Lbl)
        y += 30

        // 4. 每秒自动检测状态栏 + 重新打开系统设置按钮
        let statusBox = FlippedView(frame: NSRect(x: 24, y: y, width: W - 48, height: 40))
        statusBox.wantsLayer = true
        statusBox.layer?.cornerRadius = 8
        statusBox.layer?.backgroundColor = NSColor(calibratedWhite: 0.96, alpha: 1.0).cgColor

        let clockIcon = symbolImageView("clock", tint: .secondaryLabelColor, size: 16)
        clockIcon.frame.origin = NSPoint(x: 12, y: 12)
        statusBox.addSubview(clockIcon)

        let pollLbl = NSTextField(labelWithString: stateMachine.pollingStatusText)
        pollLbl.font = NSFont.monospacedDigitSystemFont(ofSize: 12, weight: .medium)
        pollLbl.textColor = NSColor(calibratedWhite: 0.28, alpha: 1.0)
        pollLbl.lineBreakMode = .byTruncatingTail
        pollLbl.frame = NSRect(x: 34, y: 11, width: W - 252, height: 18)
        statusBox.addSubview(pollLbl)
        self.pollingStatusLabel = pollLbl

        let openSetBtn = NSButton(title: FdaOverlayStateMachine.reopenSettingsButtonTitle, target: self, action: #selector(handleReopenSettingsClicked))
        openSetBtn.bezelStyle = .rounded
        openSetBtn.font = NSFont.systemFont(ofSize: 12, weight: .semibold)
        if #available(macOS 11.0, *) {
            openSetBtn.bezelColor = OnboardingViewController.brandGreen
        }
        openSetBtn.frame = NSRect(x: W - 210, y: 6, width: 152, height: 28)
        statusBox.addSubview(openSetBtn)

        cardView.addSubview(statusBox)
        y += 50

        // 5. 满 30 秒仍未生效时露出兜底双按钮：[我已打开，重新检测] [还是不行，导出诊断]
        if stateMachine.showsFallbackButtons {
            let recheckBtn = NSButton(
                title: FdaOverlayStateMachine.recheckButtonTitle,
                target: self,
                action: #selector(handleManualRecheckClicked)
            )
            recheckBtn.bezelStyle = .rounded
            recheckBtn.font = NSFont.systemFont(ofSize: 12.5, weight: .semibold)
            recheckBtn.frame = NSRect(x: 24, y: y, width: 172, height: 32)
            cardView.addSubview(recheckBtn)

            let expTitle = isExportingDiagnostics ? "正在导出诊断…" : FdaOverlayStateMachine.exportDiagnosticsButtonTitle
            let expBtn = NSButton(
                title: expTitle,
                target: self,
                action: #selector(handleExportDiagnosticsClicked)
            )
            expBtn.bezelStyle = .rounded
            expBtn.font = NSFont.systemFont(ofSize: 12.5, weight: .medium)
            expBtn.isEnabled = !isExportingDiagnostics
            expBtn.frame = NSRect(x: 204, y: y, width: 176, height: 32)
            cardView.addSubview(expBtn)
            self.exportButton = expBtn

            if hasExportedDiagnosticFile {
                let revealBtn = NSButton(
                    title: "在访达中查看诊断包",
                    target: self,
                    action: #selector(handleRevealDiagnosticsClicked)
                )
                revealBtn.bezelStyle = .rounded
                revealBtn.font = NSFont.systemFont(ofSize: 12)
                revealBtn.frame = NSRect(x: 388, y: y + 2, width: 148, height: 28)
                cardView.addSubview(revealBtn)
            }
            y += 40
        }

        // 6. 行内诊断导出提示（避免弹窗套弹窗）
        if let hint = stateMachine.diagnosticHint, !hint.isEmpty {
            let hintBox = FlippedView(frame: NSRect(x: 24, y: y, width: W - 48, height: 34))
            hintBox.wantsLayer = true
            hintBox.layer?.cornerRadius = 7
            hintBox.layer?.backgroundColor = NSColor(calibratedRed: 0.94, green: 0.975, blue: 0.955, alpha: 1.0).cgColor

            let hintLbl = NSTextField(labelWithString: hint)
            hintLbl.font = NSFont.systemFont(ofSize: 12, weight: .medium)
            hintLbl.textColor = OnboardingViewController.deepGreen
            hintLbl.lineBreakMode = .byTruncatingMiddle
            hintLbl.frame = NSRect(x: 12, y: 8, width: W - 72, height: 18)
            hintBox.addSubview(hintLbl)

            cardView.addSubview(hintBox)
            y += 42
        }

        let totalH = y + 12
        cardView.frame = NSRect(x: cardView.frame.origin.x, y: cardView.frame.origin.y, width: W, height: totalH)
        centerCard()
    }

    @objc private func handleReopenSettingsClicked() {
        onReopenSettings?()
    }

    @objc private func handleManualRecheckClicked() {
        onManualRecheck?()
    }

    @objc private func handleExportDiagnosticsClicked() {
        onExportDiagnostics?()
    }

    @objc private func handleRevealDiagnosticsClicked() {
        onRevealDiagnostics?()
    }

    @objc private func handleDismissClicked() {
        onDismiss?()
    }
}

class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKScriptMessageHandler {
    var window: NSWindow!
    var workbenchContainerView: NSView!
    var topBarView: NSView!
    var statusDotLabel: NSTextField!
    var statusTextLabel: NSTextField!
    var keyActionButton: NSButton!
    var quickSyncButton: NSButton!
    var webView: WKWebView!
    var serverProcess: Process?

    // Dedicated serial background queue for server start/stop/healthcheck (never blocks main thread)
    private let serverQueue = DispatchQueue(label: "com.local.wechat.workbench.server", qos: .userInitiated)

    // Full-window First-Run Onboarding & Re-Configuration Wizard
    lazy var onboardingState = OnboardingStateMachine(
        initialStep: .preflight,
        chip: SipGuideController.detectChip()
    )
    lazy var onboardingController = OnboardingViewController(stateMachine: onboardingState)
    var isShowingOnboarding = false
    var hasEnteredConfiguredWorkbench = false
    var userManuallyOpenedWizard = false

    // Route A Fallback: SIP beginner guide (read-only csrutil status check gate)
    var sipGuide: SipGuideController?
    var pendingModeAfterSip: KeyFetchMode?
    var sipLiveConfirmedDisabled = false

    // Polling & Auto-Recheck Timers
    var pollTimer: Timer?
    var autoRecheckTimer: Timer?
    var isPreflightCheckInFlight = false
    var activeStatusFileURL: URL?

    // 2.2.2 State Layer: env.json Store, Port Self-Healing, FDA Tri-State & F1 Drag Overlay
    let envStore = WorkbenchEnvStore()
    var latestEnvState: WorkbenchEnvState?
    var latestFdaTriState: FdaTriState = .unknown
    let fdaOverlayMachine = FdaOverlayStateMachine()
    var fdaOverlayView: FdaDragOverlayView?
    var fdaOverlayPollTimer: Timer?
    var isFdaOverlayProbeInFlight = false
    var hasAutoTriggeredStartupFdaOverlay = false
    var lastExportedDiagnosticPath: String?

    private let portLock = NSLock()
    lazy var preferredBasePort: Int = {
        if let raw = ProcessInfo.processInfo.environment["WECHAT_WORKBENCH_PORT"],
           let customPort = Int(raw), customPort > 1024, customPort < 65535 {
            return customPort
        }
        return WorkbenchPortProbe.defaultBasePort
    }()
    private var _activePort: Int?
    var port: Int {
        get {
            portLock.lock()
            defer { portLock.unlock() }
            if let current = _activePort {
                return current
            }
            let base = preferredBasePort
            _activePort = base
            return base
        }
        set {
            portLock.lock()
            _activePort = newValue
            portLock.unlock()
        }
    }

    lazy var preflightTimeoutSeconds: TimeInterval = {
        if let raw = ProcessInfo.processInfo.environment["WECHAT_PREFLIGHT_TIMEOUT"],
           let val = Double(raw), val >= 1.0, val <= 120.0 {
            return val
        }
        return 20.0
    }()

    var isNoServerPreviewMode: Bool {
        return ProcessInfo.processInfo.environment["WECHAT_WORKBENCH_NO_SERVER"] == "1"
    }

    let defaultCaptureTimeout = 300
    private var lastShadowActivateKey: String = ""
    private var topBarActionOpensPrivacyFDA: Bool = false
    private var serverConfirmedSourceReadable: Bool = false
    private var isResolvingInitialDataRoot: Bool = false
    private var hasResolvedInitialDataRoot: Bool = false
    private var pendingPreflightRerun: Bool = false
    lazy var projectRoot: String = AppDelegate.resolveProjectRoot()
    var activeDataRoot: String = WorkbenchDataRootResolver.defaultAppSupportDir(userHome: WorkbenchDataRootResolver.resolveEffectiveUserHome())

    static func isValidProjectRoot(_ path: String) -> Bool {
        let fm = FileManager.default
        let serverPy = (path as NSString).appendingPathComponent("web/server.py")
        let cliPy = (path as NSString).appendingPathComponent("cli.py")
        return fm.fileExists(atPath: serverPy) && fm.fileExists(atPath: cliPy)
    }

    /// 解析 Python 代码根目录：
    /// 1. 环境变量 WECHAT_WORKBENCH_ROOT（开发/测试指定）；
    /// 2. 应用包内置 Contents/Resources/workbench_core（独立分发给任何人的 Mac 均可开箱即用）；
    /// 3. 未打包开发二进制向上回溯仓库目录或当前工作目录（不再硬编码任何个人开发目录）。
    static func resolveProjectRoot() -> String {
        let env = ProcessInfo.processInfo.environment
        if let custom = env["WECHAT_WORKBENCH_ROOT"], !custom.isEmpty, isValidProjectRoot(custom) {
            return custom
        }

        if let resPath = Bundle.main.resourcePath {
            let embedded = (resPath as NSString).appendingPathComponent("workbench_core")
            if isValidProjectRoot(embedded) {
                return embedded
            }
        }

        if let execPath = Bundle.main.executablePath {
            var url = URL(fileURLWithPath: execPath).resolvingSymlinksInPath().deletingLastPathComponent()
            for _ in 0..<5 {
                if isValidProjectRoot(url.path) {
                    return url.path
                }
                url = url.deletingLastPathComponent()
            }
        }

        let cwd = FileManager.default.currentDirectoryPath
        if isValidProjectRoot(cwd) {
            return cwd
        }

        return Bundle.main.resourcePath ?? cwd
    }

    /// 统一构造 Python 子进程环境变量（供 web/server.py 与全部 cli.py 子进程共用同一套规则）
    func pythonSubprocessEnvironment(dataRoot: String? = nil, extra: [String: String] = [:]) -> [String: String] {
        let effectiveRoot = dataRoot ?? (hasResolvedInitialDataRoot ? activeDataRoot : nil)
        return WorkbenchDataRootResolver.buildPythonSubprocessEnvironment(
            baseEnv: ProcessInfo.processInfo.environment,
            dataRoot: effectiveRoot,
            port: self.port,
            userHome: WorkbenchDataRootResolver.resolveEffectiveUserHome(),
            extra: extra
        )
    }

    /// 后台线程统一确保数据目录已完成老用户开发目录探测后再拉起 Python 子进程
    static func resolveEffectiveDataRootOffMainThread(
        codeRoot: String,
        knownResolvedRoot: String?
    ) -> String {
        if let known = knownResolvedRoot?.trimmingCharacters(in: .whitespacesAndNewlines), !known.isEmpty {
            return known
        }
        let explicitData = ProcessInfo.processInfo.environment["WECHAT_WORKBENCH_DATA_DIR"]
        let skipLegacy = ProcessInfo.processInfo.environment["WECHAT_SKIP_LEGACY_DEV_PROBE"] == "1"
        return WorkbenchDataRootResolver.resolveDataRootOnBackgroundQueue(
            codeRoot: codeRoot,
            userHome: WorkbenchDataRootResolver.resolveEffectiveUserHome(),
            explicitDataDir: explicitData,
            skipLegacyProbe: skipLegacy
        ).dataRoot
    }

    /// 统一执行 cli.py 子进程的唯一入口（自动传入 WECHAT_WORKBENCH_DATA_DIR、WECHAT_WORKBENCH_PORT 与 WECHAT_REAL_USER_HOME）
    static func runPythonCLIOffMainThread(
        projectRoot: String,
        dataRoot: String,
        port: Int? = nil,
        cliSubcommandArgs: [String],
        extraEnv: [String: String] = [:],
        stdinData: Data? = nil,
        timeoutSeconds: TimeInterval
    ) -> BoundedProcessResult {
        let cliPath = (projectRoot as NSString).appendingPathComponent("cli.py")
        let env = WorkbenchDataRootResolver.buildPythonSubprocessEnvironment(
            baseEnv: ProcessInfo.processInfo.environment,
            dataRoot: dataRoot,
            port: port,
            userHome: WorkbenchDataRootResolver.resolveEffectiveUserHome(),
            extra: extraEnv
        )
        return BoundedSubprocessRunner.run(
            executable: "/usr/bin/python3",
            arguments: [cliPath] + cliSubcommandArgs,
            currentDirectory: projectRoot,
            environment: env,
            stdinData: stdinData,
            timeoutSeconds: timeoutSeconds
        )
    }

    // MARK: - App Lifecycle (100% Non-Blocking Main Thread)

    func applicationDidFinishLaunching(_ notification: Notification) {
        let screenshotDir = ProcessInfo.processInfo.environment["WECHAT_EXPORT_UI_SCREENSHOTS_DIR"] ?? ""
        NSApp.setActivationPolicy(screenshotDir.isEmpty ? .regular : .accessory)

        setupMainMenu()

        let screenRect = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let width: CGFloat = screenshotDir.isEmpty ? min(1320, screenRect.width * 0.92) : 1120
        let height: CGFloat = screenshotDir.isEmpty ? min(870, screenRect.height * 0.92) : 780
        let windowRect = NSRect(
            x: screenRect.origin.x + (screenRect.width - width) / 2,
            y: screenRect.origin.y + (screenRect.height - height) / 2,
            width: width,
            height: height
        )

        window = NSWindow(
            contentRect: windowRect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        window.title = "微信数据工作台"
        window.minSize = NSSize(width: 980, height: 700)
        window.appearance = NSAppearance(named: .aqua)
        window.delegate = self

        setupWindowContent()
        wireOnboardingCallbacks()

        if !screenshotDir.isEmpty {
            exportVerificationScreenshotsAsync(to: screenshotDir)
            return
        }

        // 先做零 TCC 弹窗风险的毫秒级检查（只看 Application Support 与非文稿目录，绝不在主线程跑子进程或碰 ~/Documents）
        let explicitData = ProcessInfo.processInfo.environment["WECHAT_WORKBENCH_DATA_DIR"]
        let quick = WorkbenchDataRootResolver.quickNonBlockingCheck(
            codeRoot: projectRoot,
            userHome: WorkbenchDataRootResolver.resolveEffectiveUserHome(),
            explicitDataDir: explicitData
        )
        if let known = quick.knownDataRoot {
            activeDataRoot = known
            hasResolvedInitialDataRoot = true
        }

        if quick.isConfigured {
            enterWorkbenchImmediatelyForConfiguredUser()
        } else {
            // 新用户或老目录尚未探测完成：主线程立即显示「正在检查环境…」响应态窗口，不阻塞任何事件
            isResolvingInitialDataRoot = true
            onboardingState.markPreflightChecking()
            showOnboarding(resetToStep: .preflight, triggerImmediateRecheck: false)
        }

        window.makeKeyAndOrderFront(nil)
        window.orderFrontRegardless()
        NSApp.activate(ignoringOtherApps: true)

        startAsyncStartupPipeline(alreadyEnteredWorkbench: quick.isConfigured)
    }

    private func enterWorkbenchImmediatelyForConfiguredUser() {
        hasEnteredConfiguredWorkbench = true
        isShowingOnboarding = false
        onboardingController.rootView.isHidden = true
        workbenchContainerView.isHidden = false
        statusDotLabel.textColor = NSColor(calibratedRed: 0.027, green: 0.757, blue: 0.376, alpha: 1.0)
        statusTextLabel.stringValue = "正在启动本地工作台服务并后台核对环境状态…"
        ensureServerRunningAndLoadAsync()
    }

    private func startAsyncStartupPipeline(alreadyEnteredWorkbench: Bool) {
        let codeRoot = self.projectRoot
        let home = WorkbenchDataRootResolver.resolveEffectiveUserHome()
        let explicitData = ProcessInfo.processInfo.environment["WECHAT_WORKBENCH_DATA_DIR"]
        let skipLegacy = ProcessInfo.processInfo.environment["WECHAT_SKIP_LEGACY_DEV_PROBE"] == "1"

        // 规范 0.1 第 5 条：启动即后台执行 lldb 冷启动预热，用户点按钮时条件已热好
        DispatchQueue.global(qos: .utility).async {
            WorkbenchWarmup.warmUpLldbOffMainThread()
        }

        // 后台任务 1：解析 data_root -> 立即写 env.json（含签名对比）-> 秒级检测容器 FDA 三态 -> 发现失效自动弹设置页与拖拽浮层
        if !alreadyEnteredWorkbench {
            DispatchQueue.global(qos: .userInitiated).async { [weak self] in
                guard let self = self else { return }
                let resolved = WorkbenchDataRootResolver.resolveDataRootOnBackgroundQueue(
                    codeRoot: codeRoot,
                    userHome: home,
                    explicitDataDir: explicitData,
                    skipLegacyProbe: skipLegacy
                )
                let envState = self.envStore.writeEnvStateOffMainThread(
                    dataRoot: resolved.dataRoot,
                    port: self.port,
                    userHome: home
                )
                let fdaState = WorkbenchFdaDetector.detectFdaStateOffMainThread(
                    userHome: home,
                    dataRoot: resolved.dataRoot,
                    changedSinceLastRun: envState.signing.changed_since_last_run
                )
                DispatchQueue.main.async {
                    self.activeDataRoot = resolved.dataRoot
                    self.hasResolvedInitialDataRoot = true
                    self.isResolvingInitialDataRoot = false
                    self.latestEnvState = envState
                    self.latestFdaTriState = fdaState
                    if resolved.isConfigured && !self.hasEnteredConfiguredWorkbench && !self.userManuallyOpenedWizard {
                        self.stopAutoRecheckTimer()
                        self.enterWorkbenchImmediatelyForConfiguredUser()
                    } else if !self.isNoServerPreviewMode {
                        // 新用户也在后台预热本地空服务，但绝不阻塞界面
                        self.ensureServerRunningAsync()
                    }
                    self.autoTriggerStartupFdaFlowIfNeeded(fdaState)
                    // 数据目录确定后启动带 20 秒超时的后台环境预检
                    self.refreshPreflightAsync()
                }
            }
        } else {
            isResolvingInitialDataRoot = false
            hasResolvedInitialDataRoot = true
            let knownRoot = activeDataRoot
            // 在 serverQueue 顺序执行，确保 ensureServerRunningOffMainThread 先完成端口自愈并写入最终端口
            serverQueue.async { [weak self] in
                guard let self = self else { return }
                let envState = self.envStore.writeEnvStateOffMainThread(
                    dataRoot: knownRoot,
                    port: self.port,
                    userHome: home
                )
                let fdaState = WorkbenchFdaDetector.detectFdaStateOffMainThread(
                    userHome: home,
                    dataRoot: knownRoot,
                    changedSinceLastRun: envState.signing.changed_since_last_run
                )
                DispatchQueue.main.async {
                    self.latestEnvState = envState
                    self.latestFdaTriState = fdaState
                    self.autoTriggerStartupFdaFlowIfNeeded(fdaState)
                }
            }
            // 已配置用户：工作台已在拉起，并行在后台跑预检，回来后更新顶栏状态
            refreshPreflightAsync()
        }
    }

    func notifyWebViewRefreshHealth() {
        guard let wv = webView else { return }
        wv.evaluateJavaScript(
            "window.__workbenchRefreshHealth && window.__workbenchRefreshHealth()",
            completionHandler: nil
        )
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        // 契约第六节第 8 条 & 任务书第 5 条：App 重新激活时调用前端 __workbenchRefreshHealth
        notifyWebViewRefreshHealth()
        if fdaOverlayMachine.isVisible {
            probeFdaOverlayOnceAsync()
        }
        if isResolvingInitialDataRoot || onboardingState.isBusy { return }
        // 无论处于开箱向导还是已进入主工作台，从「系统设置」授权后切回窗口均立即自动重检，无需重启软件
        refreshPreflightAsync()
    }

    // MARK: - Window Content: Workbench + Onboarding Host

    func setupWindowContent() {
        guard let rootView = window.contentView else { return }
        let bounds = rootView.bounds
        let barHeight: CGFloat = 44

        workbenchContainerView = NSView(frame: bounds)
        workbenchContainerView.autoresizingMask = [.width, .height]

        topBarView = NSView(frame: NSRect(x: 0, y: bounds.height - barHeight, width: bounds.width, height: barHeight))
        topBarView.autoresizingMask = [.width, .minYMargin]
        topBarView.wantsLayer = true
        topBarView.layer?.backgroundColor = NSColor(calibratedRed: 0.965, green: 0.972, blue: 0.968, alpha: 1.0).cgColor

        let bottomBorder = NSBox(frame: NSRect(x: 0, y: 0, width: bounds.width, height: 1))
        bottomBorder.boxType = .separator
        bottomBorder.autoresizingMask = [.width, .maxYMargin]
        topBarView.addSubview(bottomBorder)

        statusDotLabel = NSTextField(labelWithString: "●")
        statusDotLabel.font = NSFont.systemFont(ofSize: 13, weight: .bold)
        statusDotLabel.textColor = NSColor.systemGray
        statusDotLabel.frame = NSRect(x: 16, y: 12, width: 18, height: 20)
        statusDotLabel.autoresizingMask = [.maxXMargin]
        topBarView.addSubview(statusDotLabel)

        statusTextLabel = NSTextField(labelWithString: "正在检查环境与连接状态…")
        statusTextLabel.font = NSFont.systemFont(ofSize: 12.5, weight: .medium)
        statusTextLabel.textColor = NSColor(calibratedWhite: 0.2, alpha: 1.0)
        statusTextLabel.lineBreakMode = .byTruncatingTail
        statusTextLabel.frame = NSRect(x: 36, y: 12, width: bounds.width - 344, height: 20)
        statusTextLabel.autoresizingMask = [.width]
        topBarView.addSubview(statusTextLabel)

        quickSyncButton = NSButton(title: "↻ 同步最新消息", target: self, action: #selector(handleQuickSyncClicked))
        quickSyncButton.bezelStyle = .rounded
        quickSyncButton.font = NSFont.systemFont(ofSize: 12.5, weight: .regular)
        quickSyncButton.frame = NSRect(x: bounds.width - 290, y: 8, width: 114, height: 28)
        quickSyncButton.autoresizingMask = [.minXMargin]
        topBarView.addSubview(quickSyncButton)

        keyActionButton = NSButton(title: "🧭 账号与向导", target: self, action: #selector(openKeySetupWizard))
        keyActionButton.bezelStyle = .rounded
        if #available(macOS 11.0, *) {
            keyActionButton.bezelColor = NSColor(calibratedRed: 0.027, green: 0.757, blue: 0.376, alpha: 1.0)
        }
        keyActionButton.font = NSFont.systemFont(ofSize: 12.5, weight: .semibold)
        keyActionButton.frame = NSRect(x: bounds.width - 168, y: 8, width: 154, height: 28)
        keyActionButton.autoresizingMask = [.minXMargin]
        topBarView.addSubview(keyActionButton)

        workbenchContainerView.addSubview(topBarView)

        let config = WKWebViewConfiguration()
        config.defaultWebpagePreferences.allowsContentJavaScript = true
        config.preferences.setValue(true, forKey: "developerExtrasEnabled")
        config.userContentController.add(WeakScriptMessageProxy(target: self), name: "workbenchAccountChanged")
        config.userContentController.add(WeakScriptMessageProxy(target: self), name: "workbench")

        let webFrame = NSRect(x: 0, y: 0, width: bounds.width, height: bounds.height - barHeight)
        webView = WKWebView(frame: webFrame, configuration: config)
        webView.autoresizingMask = [.width, .height]
        webView.navigationDelegate = self
        workbenchContainerView.addSubview(webView)

        rootView.addSubview(workbenchContainerView)

        onboardingController.rootView.frame = bounds
        onboardingController.rootView.autoresizingMask = [.width, .height]
        onboardingController.rootView.isHidden = true
        rootView.addSubview(onboardingController.rootView)

        let overlay = FdaDragOverlayView(
            frame: bounds,
            stateMachine: fdaOverlayMachine,
            appBundleURL: AppDelegate.resolveDraggableAppBundleURL()
        )
        overlay.isHidden = true
        overlay.onReopenSettings = { [weak self] in
            self?.openExternalSystemSettingsSafely(WorkbenchFdaDetector.systemSettingsFdaURL)
        }
        overlay.onManualRecheck = { [weak self] in
            guard let self = self else { return }
            self.fdaOverlayMachine.updateDiagnosticHint("正在重新检测完全磁盘访问权限…")
            self.fdaOverlayView?.syncWithStateMachine(forceLayout: true)
            self.probeFdaOverlayOnceAsync()
            self.refreshPreflightAsync()
        }
        overlay.onExportDiagnostics = { [weak self] in
            self?.exportDiagnosticsFromOverlay()
        }
        overlay.onRevealDiagnostics = { [weak self] in
            guard let path = self?.lastExportedDiagnosticPath, !path.isEmpty else { return }
            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
        }
        overlay.onDismiss = { [weak self] in
            self?.dismissFdaOverlay()
        }
        rootView.addSubview(overlay)
        self.fdaOverlayView = overlay
    }

    func showOnboarding(resetToStep: OnboardingStep? = nil, triggerImmediateRecheck: Bool = true) {
        if let step = resetToStep, !onboardingState.isBusy {
            onboardingState.jumpToStep(step)
        }
        isShowingOnboarding = true
        onboardingController.rootView.frame = window.contentView?.bounds ?? onboardingController.rootView.frame
        onboardingController.rootView.isHidden = false
        workbenchContainerView.isHidden = true
        onboardingController.render(forceRebuildBody: true)
        startAutoRecheckTimerIfNeeded()
        if triggerImmediateRecheck {
            refreshPreflightAsync()
        }
    }

    func hideOnboardingAndShowWorkbench() {
        if onboardingState.isBusy { return }
        stopAutoRecheckTimer()
        isShowingOnboarding = false
        onboardingController.rootView.isHidden = true
        workbenchContainerView.isHidden = false
        ensureServerRunningAndLoadAsync()
        refreshPreflightAsync()
    }

    // MARK: - Auto-Recheck Timer for Permissions & Preflight

    func startAutoRecheckTimerIfNeeded() {
        stopAutoRecheckTimer()
        autoRecheckTimer = Timer.scheduledTimer(withTimeInterval: 2.5, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            guard self.isShowingOnboarding, !self.onboardingState.isBusy else { return }
            let step = self.onboardingState.currentStep
            if step == .preflight || step == .permissions {
                self.refreshPreflightAsync()
            }
        }
    }

    func stopAutoRecheckTimer() {
        autoRecheckTimer?.invalidate()
        autoRecheckTimer = nil
    }

    // MARK: - Onboarding Callbacks Wiring

    func wireOnboardingCallbacks() {
        onboardingController.onRequestRecheck = { [weak self] in
            guard let self = self else { return }
            self.onboardingState.markPreflightChecking()
            self.onboardingController.render(forceRebuildBody: true)
            self.refreshPreflightAsync()
        }

        onboardingController.onOpenSystemSettings = { [weak self] urlString in
            guard let self = self else { return }
            if urlString.contains("Privacy_AllFiles") {
                self.presentFdaAuthorizationFlow(urlString: urlString, preferredState: nil)
            } else if urlString.hasPrefix("https://weixin.qq.com") {
                if !self.shouldSuppressExternalWorkspaceOpen, let u = URL(string: urlString) {
                    NSWorkspace.shared.open(u)
                }
            } else {
                self.openExternalSystemSettingsSafely(urlString)
            }
        }

        onboardingController.onOpenWeChatApp = { [weak self] in
            guard let self = self else { return }
            self.openOfficialWeChatAppSafely()
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in
                self?.refreshPreflightAsync()
            }
        }

        onboardingController.onInstallCommandLineTools = { [weak self] in
            DispatchQueue.global(qos: .userInitiated).async {
                _ = BoundedSubprocessRunner.run(
                    executable: "/usr/bin/xcode-select",
                    arguments: ["--install"],
                    timeoutSeconds: 30.0
                )
                DispatchQueue.main.async {
                    self?.refreshPreflightAsync()
                }
            }
        }

        onboardingController.onEnableDevToolsSecurity = { [weak self] in
            guard let self = self else { return }
            DispatchQueue.global(qos: .userInitiated).async {
                _ = BoundedSubprocessRunner.run(
                    executable: "/usr/bin/osascript",
                    arguments: [
                        "-e",
                        KeyWizardStrategy.adminAuthorizationAppleScript,
                        "/usr/sbin/DevToolsSecurity -enable"
                    ],
                    timeoutSeconds: 120.0
                )
                DispatchQueue.main.async {
                    self.refreshPreflightAsync()
                }
            }
        }

        onboardingController.onStartKeyCapture = { [weak self] mode, wxid, manualKey in
            self?.triggerKeyCaptureInOnboarding(mode: mode, wxid: wxid, manualKey: manualKey)
        }

        onboardingController.onRestoreOfficialBackup = { [weak self] in
            self?.runRestoreWeChatBundlePrivileged()
        }

        onboardingController.onOpenSipGuideFallback = { [weak self] fallbackMode in
            self?.triggerKeyCaptureInOnboarding(mode: fallbackMode, wxid: self?.onboardingController.selectedWxid() ?? "", manualKey: nil)
        }

        onboardingController.onOpenSipReEnableGuide = { [weak self] in
            guard let self = self else { return }
            SipGuideController.presentReEnableGuide(on: self.window, chip: SipGuideController.detectChip())
        }

        onboardingController.onStartFirstSync = { [weak self] in
            self?.runOnboardingFirstSync()
        }

        onboardingController.onBringShadowToFront = { [weak self] in
            guard let self = self else { return }
            self.bringShadowWeChatToFront(
                pid: self.onboardingState.keyMachine.activeShadowPid,
                appPath: self.onboardingState.keyMachine.activeShadowAppPath
            )
        }

        onboardingController.onEnterWorkbench = { [weak self] in
            guard let self = self else { return }
            self.userManuallyOpenedWizard = false
            self.hideOnboardingAndShowWorkbench()
            if !self.isNoServerPreviewMode {
                self.restartServerAndReload()
            }
        }

        onboardingController.onDismissToWorkbenchPreview = { [weak self] in
            self?.userManuallyOpenedWizard = false
            self?.hideOnboardingAndShowWorkbench()
        }
    }

    // MARK: - Background Read-Only Preflight Check (Strict 20s Timeout, Never Main Thread)

    enum PreflightRunOutcome {
        case success(KeyPreflightResponse)
        case timedOut
        case failed(String)
    }

    func refreshPreflightAsync() {
        if isPreflightCheckInFlight {
            pendingPreflightRerun = true
            return
        }
        isPreflightCheckInFlight = true
        pendingPreflightRerun = false

        let root = projectRoot
        let knownRoot: String? = hasResolvedInitialDataRoot ? activeDataRoot : nil
        let timeout = preflightTimeoutSeconds

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let effRoot = AppDelegate.resolveEffectiveDataRootOffMainThread(
                codeRoot: root,
                knownResolvedRoot: knownRoot
            )
            let outcome = AppDelegate.executePreflightOffMainThread(
                projectRoot: root,
                dataRoot: effRoot,
                timeoutSeconds: timeout
            )
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.isPreflightCheckInFlight = false
                if !self.hasResolvedInitialDataRoot {
                    self.activeDataRoot = effRoot
                    self.hasResolvedInitialDataRoot = true
                }
                let rootChangedWhileRunning = (effRoot != self.activeDataRoot)
                if !rootChangedWhileRunning {
                    self.handlePreflightOutcome(outcome)
                }
                if self.pendingPreflightRerun || rootChangedWhileRunning {
                    self.pendingPreflightRerun = false
                    self.refreshPreflightAsync()
                }
            }
        }
    }

    static func executePreflightOffMainThread(
        projectRoot: String,
        dataRoot: String,
        timeoutSeconds: TimeInterval
    ) -> PreflightRunOutcome {
        switch runPythonCLIOffMainThread(
            projectRoot: projectRoot,
            dataRoot: dataRoot,
            cliSubcommandArgs: ["key-check", "--json"],
            extraEnv: [:],  // 预检纯只读；不可带离线单测锁，否则钥匙串被禁用、已连接账号误报未连接
            timeoutSeconds: timeoutSeconds
        ) {
        case .timedOut:
            return .timedOut
        case .launchFailed(let msg):
            return .failed(msg)
        case .completed(let code, let stdout, let stderr):
            if let decoded = try? JSONDecoder().decode(KeyPreflightResponse.self, from: stdout) {
                return .success(decoded)
            }
            let errText = String(data: stderr, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return .failed(errText.isEmpty ? "暂时未能读取本机环境状态（状态 \(code)），请点击重新检测" : errText)
        }
    }

    func handlePreflightOutcome(_ outcome: PreflightRunOutcome) {
        switch outcome {
        case .timedOut:
            onboardingState.markPreflightTimedOutOrFailed(isTimeout: true)
            applyPreflightFailureToTopBar(isTimeout: true)
            if isShowingOnboarding {
                onboardingController.render(forceRebuildBody: true)
            }

        case .failed(let msg):
            onboardingState.markPreflightTimedOutOrFailed(isTimeout: false, detail: msg)
            applyPreflightFailureToTopBar(isTimeout: false)
            if isShowingOnboarding {
                onboardingController.render(forceRebuildBody: true)
            }

        case .success(let rawCheck):
            if let serverRoot = rawCheck.data_root, !serverRoot.isEmpty {
                let keepCurrentConfiguredRoot = WorkbenchDataRootResolver.hasConfiguredData(in: activeDataRoot)
                    && !WorkbenchDataRootResolver.hasConfiguredData(in: serverRoot)
                if !keepCurrentConfiguredRoot && activeDataRoot != serverRoot {
                    activeDataRoot = serverRoot
                    hasResolvedInitialDataRoot = true
                    let updatedRoot = serverRoot
                    let curPort = self.port
                    DispatchQueue.global(qos: .utility).async { [weak self] in
                        guard let self = self else { return }
                        let snap = self.envStore.writeEnvStateOffMainThread(dataRoot: updatedRoot, port: curPort)
                        DispatchQueue.main.async {
                            self.latestEnvState = snap
                        }
                    }
                }
            }

            let prevPermProceed = onboardingState.preflight?.permissions?.can_proceed
            let prevPermGreen = onboardingState.preflight?.permissions?.all_green
            let prevStale = onboardingState.preflight?.permissions?.stale_after_upgrade
            let prevEnvProceed = onboardingState.preflight?.environment?.can_proceed

            var effectiveCheck = rawCheck
            if sipLiveConfirmedDisabled && !rawCheck.sip.sip_disabled {
                effectiveCheck = KeyPreflightResponse(
                    status: rawCheck.status,
                    data_root: rawCheck.data_root,
                    config_exists: rawCheck.config_exists,
                    config_ready: rawCheck.config_ready,
                    config_key_saved: rawCheck.config_key_saved,
                    config_detail: rawCheck.config_detail,
                    configured_wxid: rawCheck.configured_wxid,
                    configured_display_name: rawCheck.configured_display_name,
                    recommended_wxid: rawCheck.recommended_wxid,
                    recommended_mode: rawCheck.recommended_mode,
                    recommended_wxkey_mode: rawCheck.recommended_wxkey_mode,
                    wxkey_ready: rawCheck.wxkey_ready,
                    pending_official_backup: rawCheck.pending_official_backup,
                    wechat_running: rawCheck.wechat_running,
                    wechat_logged_in: rawCheck.wechat_logged_in,
                    logged_in_wxid: rawCheck.logged_in_wxid,
                    logged_in_nickname: rawCheck.logged_in_nickname,
                    logged_in_display_name: rawCheck.logged_in_display_name,
                    logged_in_alias: rawCheck.logged_in_alias,
                    wechat_app: rawCheck.wechat_app,
                    sip: SipStatus(sip_disabled: true, detail: "已确认关闭系统保护（SIP）"),
                    lldb: rawCheck.lldb,
                    environment: rawCheck.environment,
                    permissions: rawCheck.permissions,
                    entry_gates: rawCheck.entry_gates,
                    accounts: rawCheck.accounts,
                    external_cache_available: rawCheck.external_cache_available,
                    external_cache_sources: rawCheck.external_cache_sources
                )
            }

            let wasFdaDenied = self.topBarActionOpensPrivacyFDA
            onboardingState.updatePreflight(effectiveCheck, detectedChip: SipGuideController.detectChip())
            applyPreflightToTopBar(effectiveCheck)

            // 用户在系统设置补齐完全磁盘访问权限后自动转绿：关闭浮层并通知前端刷新 health，无需重启服务
            if effectiveCheck.permissions?.full_disk_access_granted == true {
                latestFdaTriState = .ok
                if fdaOverlayMachine.isVisible {
                    stopFdaOverlayPolling()
                    fdaOverlayMachine.dismiss()
                    fdaOverlayView?.isHidden = true
                }
                if wasFdaDenied {
                    ensureServerRunningAsync()
                    notifyWebViewRefreshHealth()
                }
            } else if effectiveCheck.permissions?.full_disk_access_granted == false, !serverConfirmedSourceReadable {
                let isMis = (effectiveCheck.permissions?.fda_status == "mismatch")
                    || (effectiveCheck.permissions?.stale_after_upgrade == true)
                    || (latestEnvState?.signing.changed_since_last_run == true)
                let inferred: FdaTriState = isMis ? .mismatch : .missing
                latestFdaTriState = inferred
                autoTriggerStartupFdaFlowIfNeeded(inferred)
            }

            // 若首次启动时老配置延迟识别完成且用户尚未主动操作向导，自动进工作台
            if effectiveCheck.config_ready && !hasEnteredConfiguredWorkbench && !userManuallyOpenedWizard && !onboardingState.isBusy {
                stopAutoRecheckTimer()
                enterWorkbenchImmediatelyForConfiguredUser()
                applyPreflightToTopBar(effectiveCheck)
                return
            }

            if isShowingOnboarding {
                let permChanged = (effectiveCheck.permissions?.can_proceed != prevPermProceed)
                    || (effectiveCheck.permissions?.all_green != prevPermGreen)
                    || (effectiveCheck.permissions?.stale_after_upgrade != prevStale)
                    || (effectiveCheck.environment?.can_proceed != prevEnvProceed)
                if onboardingState.currentStep == .preflight || onboardingState.currentStep == .permissions || permChanged {
                    onboardingController.render(forceRebuildBody: true)
                } else if !onboardingState.isBusy {
                    onboardingController.render(forceRebuildBody: false)
                }
            }
        }
    }

    func applyPreflightFailureToTopBar(isTimeout: Bool) {
        if hasEnteredConfiguredWorkbench {
            statusDotLabel.textColor = .systemOrange
            statusTextLabel.stringValue = isTimeout
                ? "环境状态检查超时（若有系统权限弹窗请点「允许」），工作台数据仍可正常查看 · 点右侧可重检"
                : "暂未完成环境状态核对，工作台可正常使用 · 点右侧「🧭 配置向导」可查看详情或重试"
        } else {
            statusDotLabel.textColor = .systemOrange
            statusTextLabel.stringValue = isTimeout
                ? "系统可能正在请求文件夹或数据访问权限，请在弹窗里点「允许」后点击右侧重试"
                : "未能读取环境状态，请点击右侧「🧭 开始开箱向导」查看并重试"
        }
    }

    func applyPreflightToTopBar(_ info: KeyPreflightResponse) {
        let fdaDenied = (info.permissions?.full_disk_access_granted == false) && !serverConfirmedSourceReadable
        let isFdaMismatch = fdaDenied && ((info.permissions?.fda_status == "mismatch") || (info.permissions?.stale_after_upgrade == true))
        let hasValidSetup = info.config_ready || (info.config_key_saved == true) || hasEnteredConfiguredWorkbench
        let acctTitle: String = {
            let disp = (info.configured_display_name ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !disp.isEmpty { return disp }
            if !info.configured_wxid.isEmpty { return info.configured_wxid }
            return "本机微信号"
        }()

        if hasValidSetup && fdaDenied {
            topBarActionOpensPrivacyFDA = true
            statusDotLabel.textColor = .systemOrange
            topBarView.layer?.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.975, blue: 0.92, alpha: 1.0).cgColor
            if isFdaMismatch {
                statusTextLabel.stringValue = "⚠️ 已连接「\(acctTitle)」· 因为换了新版本，要先在列表里删掉旧的“微信数据工作台”再把新的拖进去 →"
                keyActionButton.title = "🔓 去系统设置重新授权"
            } else {
                statusTextLabel.stringValue = "⚠️ 已连接「\(acctTitle)」· 尚未开启完全磁盘访问权限，开启后才能同步新消息 →"
                keyActionButton.title = "🔓 去开启完全磁盘访问"
            }
        } else if info.config_ready || (info.config_key_saved == true) {
            topBarActionOpensPrivacyFDA = false
            statusDotLabel.textColor = NSColor(calibratedRed: 0.027, green: 0.757, blue: 0.376, alpha: 1.0)
            topBarView.layer?.backgroundColor = NSColor(calibratedRed: 0.965, green: 0.972, blue: 0.968, alpha: 1.0).cgColor
            statusTextLabel.stringValue = "已连接 ✓（\(acctTitle)）· 只读取本机聊天记录，不会修改或上传任何数据"
            keyActionButton.title = "🧭 账号与向导"
        } else if fdaDenied {
            topBarActionOpensPrivacyFDA = true
            statusDotLabel.textColor = .systemOrange
            topBarView.layer?.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.975, blue: 0.92, alpha: 1.0).cgColor
            if isFdaMismatch {
                statusTextLabel.stringValue = "⚠️ 因为换了新版本，要先在列表里删掉旧的“微信数据工作台”再把新的拖进去 →"
                keyActionButton.title = "🔓 去系统设置重新授权"
            } else {
                statusTextLabel.stringValue = "⚠️ 尚未开启「完全磁盘访问权限」，请点右侧去系统设置把“微信数据工作台”拖进去并打开开关 →"
                keyActionButton.title = "🔓 去开启完全磁盘访问"
            }
        } else {
            topBarActionOpensPrivacyFDA = false
            statusDotLabel.textColor = .systemOrange
            topBarView.layer?.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.975, blue: 0.92, alpha: 1.0).cgColor
            statusTextLabel.stringValue = "尚未连接你的电脑微信，请点右侧「🧭 开始连接微信」按提示完成 →"
            keyActionButton.title = "🧭 开始连接微信"
        }
    }

    // MARK: - Top Bar Actions

    @objc func openKeySetupWizard() {
        if topBarActionOpensPrivacyFDA {
            presentFdaAuthorizationFlow(urlString: WorkbenchFdaDetector.systemSettingsFdaURL, preferredState: nil)
            return
        }
        userManuallyOpenedWizard = true
        if !onboardingState.isBusy {
            showOnboarding(resetToStep: .preflight)
        } else {
            showOnboarding(resetToStep: nil)
        }
    }

    @objc func handleQuickSyncClicked() {
        if onboardingState.isBusy { return }
        quickSyncButton.isEnabled = false
        quickSyncButton.title = "同步中…"

        let root = projectRoot
        let knownRoot: String? = hasResolvedInitialDataRoot ? activeDataRoot : nil

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let effRoot = AppDelegate.resolveEffectiveDataRootOffMainThread(
                codeRoot: root,
                knownResolvedRoot: knownRoot
            )
            let res = AppDelegate.runPythonCLIOffMainThread(
                projectRoot: root,
                dataRoot: effRoot,
                cliSubcommandArgs: ["sync"],
                timeoutSeconds: 300.0
            )

            DispatchQueue.main.async {
                self.activeDataRoot = effRoot
                self.hasResolvedInitialDataRoot = true
                self.quickSyncButton.isEnabled = true
                self.quickSyncButton.title = "↻ 同步最新消息"
                switch res {
                case .completed(let code, _, _) where code == 0:
                    self.notifyWebViewRefreshHealth()
                    if !self.isNoServerPreviewMode {
                        self.restartServerAndReload()
                    }
                    self.refreshPreflightAsync()
                case .timedOut:
                    let alert = NSAlert()
                    alert.messageText = "同步等待超时"
                    alert.informativeText = "若屏幕上弹出了系统访问权限询问框，请先点击「允许」后再重试同步。"
                    alert.alertStyle = .warning
                    alert.addButton(withTitle: "重新同步消息")
                    alert.addButton(withTitle: "关闭提示")
                    if alert.runModal() == .alertFirstButtonReturn {
                        self.handleQuickSyncClicked()
                    }
                case .completed(_, let out, let err):
                    let errStr = String(data: err.isEmpty ? out : err, encoding: .utf8) ?? ""
                    let friendly = HumanFriendlyError.explain(errorCode: nil, rawMessage: errStr)
                    if friendly.isPermissionIssue {
                        self.presentFdaAuthorizationFlow(
                            urlString: WorkbenchFdaDetector.systemSettingsFdaURL,
                            preferredState: nil
                        )
                    } else {
                        let alert = NSAlert()
                        alert.messageText = friendly.headline
                        alert.informativeText = friendly.formattedBody
                        alert.alertStyle = .warning
                        alert.addButton(withTitle: "打开配置向导")
                        alert.addButton(withTitle: "关闭提示")
                        if alert.runModal() == .alertFirstButtonReturn {
                            self.userManuallyOpenedWizard = true
                            self.showOnboarding(resetToStep: .preflight)
                        }
                    }
                case .launchFailed(let msg):
                    let friendly = HumanFriendlyError.explain(errorCode: nil, rawMessage: msg)
                    let alert = NSAlert()
                    alert.messageText = friendly.headline
                    alert.informativeText = friendly.formattedBody
                    alert.alertStyle = .warning
                    alert.addButton(withTitle: "重新同步消息")
                    alert.addButton(withTitle: "关闭提示")
                    if alert.runModal() == .alertFirstButtonReturn {
                        self.handleQuickSyncClicked()
                    }
                }
            }
        }
    }

    // MARK: - Step 3 Key Capture & Route A SIP Fallback Gate

    func sipGuideNeeded(for mode: KeyFetchMode) -> Bool {
        if sipLiveConfirmedDisabled { return false }
        return KeyWizardStrategy.shouldShowSipGuide(mode: mode, preflight: onboardingState.preflight)
    }

    func openSipGuide() {
        let guide = sipGuide ?? SipGuideController()
        guide.machine.showGuideAgain()
        guide.onCheckFinished = { [weak self] status in
            guard let self = self else { return }
            self.sipLiveConfirmedDisabled = (status == .disabled)
            self.refreshPreflightAsync()
        }
        guide.onProceed = { [weak self] in
            guard let self = self else { return }
            self.sipLiveConfirmedDisabled = true
            let mode = self.pendingModeAfterSip ?? KeyWizardStrategy.fallbackRouteAMode(for: self.onboardingState.preflight)
            self.pendingModeAfterSip = nil
            self.triggerKeyCaptureInOnboarding(
                mode: mode,
                wxid: self.onboardingController.selectedWxid(),
                manualKey: nil
            )
        }
        guide.onDismiss = { [weak self] in
            self?.pendingModeAfterSip = nil
            self?.onboardingController.render(forceRebuildBody: false)
        }
        sipGuide = guide
        guide.present(on: window)
    }

    func triggerKeyCaptureInOnboarding(
        mode: KeyFetchMode,
        wxid: String,
        manualKey: String?,
        confirmedReconnect: Bool = false
    ) {
        if onboardingState.isBusy { return }

        // 对已配置好钥匙的账号：拦截直接开影子，显式提示「重新获取会临时关掉正在用的微信几分钟」
        if !confirmedReconnect,
           mode != .manual,
           mode != .cache,
           KeyWizardStrategy.isAccountAlreadyConnected(wxid: wxid, preflight: onboardingState.preflight) {
            let alert = NSAlert()
            alert.messageText = "这个微信号已经连接好了，确定要重新连接吗？"
            let humanTitle = onboardingController.selectedAccountHumanTitle()
            alert.informativeText =
                "「\(humanTitle)」已经连接就绪，直接进入工作台就能查看记录。\n\n" +
                "⚠️ 注意：重新连接会暂时关掉正在用的微信几分钟。除非确实连不上，否则直接点「进入工作台」即可。"
            alert.alertStyle = .warning
            alert.addButton(withTitle: "不用重连，进入工作台")
            alert.addButton(withTitle: "确定重新获取（会暂时重启微信）")
            alert.addButton(withTitle: "取消重连")
            alert.beginSheetModal(for: window) { [weak self] response in
                guard let self = self else { return }
                if response == .alertFirstButtonReturn {
                    if self.onboardingState.preflight?.config_ready == true && self.onboardingState.preflight?.configured_wxid == wxid {
                        self.hideOnboardingAndShowWorkbench()
                    } else {
                        self.startKeySetupSubprocess(mode: .cache, wxid: wxid, requiresAdmin: false, manualKey: nil)
                    }
                } else if response == .alertSecondButtonReturn {
                    self.triggerKeyCaptureInOnboarding(
                        mode: mode,
                        wxid: wxid,
                        manualKey: manualKey,
                        confirmedReconnect: true
                    )
                }
            }
            return
        }

        if mode != .manual, let info = onboardingState.preflight {
            if info.wechat_app.signature_tampered {
                onboardingState.keyMachine.finishProcess(
                    exitCode: 1,
                    response: KeySetupResponse(
                        status: "error",
                        error_code: "SIGNATURE_TAMPERED",
                        error: info.wechat_app.signature_detail
                    ),
                    stderrText: ""
                )
                onboardingState.recordKeyCaptureOutcome()
                onboardingController.render(forceRebuildBody: true)
                return
            }
            if sipGuideNeeded(for: mode) {
                pendingModeAfterSip = mode
                openSipGuide()
                return
            }
            if (mode == .lldb || mode == .lldb42 || mode.isWxkeyFamily) && !info.lldb.lldb_ready {
                onboardingState.keyMachine.finishProcess(
                    exitCode: 1,
                    response: KeySetupResponse(
                        status: "error",
                        error_code: "NO_LLDB",
                        error: "尚未安装苹果官方组件，请先返回上一步点击安装。"
                    ),
                    stderrText: ""
                )
                onboardingState.recordKeyCaptureOutcome()
                onboardingController.render(forceRebuildBody: true)
                return
            }
        }

        let needsAdmin = (mode != .manual && mode != .cache && !mode.isWxkeyFamily)
        startKeySetupSubprocess(mode: mode, wxid: wxid, requiresAdmin: needsAdmin, manualKey: manualKey)
    }

    func prepareStatusFileURL() -> URL {
        let exportsDir = URL(fileURLWithPath: activeDataRoot).appendingPathComponent("exports", isDirectory: true)
        try? FileManager.default.createDirectory(at: exportsDir, withIntermediateDirectories: true)
        let fileURL = exportsDir.appendingPathComponent(".key_wizard_status_\(ProcessInfo.processInfo.processIdentifier).json")
        try? FileManager.default.removeItem(at: fileURL)
        return fileURL
    }

    func bringShadowWeChatToFront(pid: Int?, appPath: String?) {
        if ProcessInfo.processInfo.environment["WECHAT_KEY_OFFLINE_ONLY"] == "1" {
            return
        }
        var activated = false
        if let p = pid, p > 0 {
            if let running = NSRunningApplication(processIdentifier: pid_t(p)) {
                running.unhide()
                _ = running.activate(options: [.activateAllWindows, .activateIgnoringOtherApps])
            }
            let osa = Process()
            osa.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
            osa.arguments = [
                "-e",
                "tell application \"System Events\" to set frontmost of (every process whose unix id is \(p)) to true"
            ]
            osa.standardOutput = FileHandle.nullDevice
            osa.standardError = FileHandle.nullDevice
            try? osa.run()
        }
        if let rawPath = appPath, !rawPath.isEmpty {
            let targetURL = URL(fileURLWithPath: rawPath).standardizedFileURL
            if let matched = NSWorkspace.shared.runningApplications.first(where: {
                $0.bundleURL?.standardizedFileURL == targetURL
            }) {
                matched.unhide()
                let ok = matched.activate(options: [.activateAllWindows, .activateIgnoringOtherApps])
                activated = activated || ok
                let openProc = Process()
                openProc.executableURL = URL(fileURLWithPath: "/usr/bin/open")
                openProc.arguments = ["-a", rawPath]
                openProc.standardOutput = FileHandle.nullDevice
                openProc.standardError = FileHandle.nullDevice
                try? openProc.run()
            }
        }
        _ = activated
    }

    /// F6：拉到最前 1.5 秒后核对临时微信是否真成了活动窗口；没成就让向导显示 ⌘Tab 兜底提示。
    func scheduleShadowActivationCheck(pid: Int?, appPath: String?) {
        if ProcessInfo.processInfo.environment["WECHAT_KEY_OFFLINE_ONLY"] == "1" {
            return
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + KeyWizardStateMachine.shadowActivationCheckDelay) { [weak self] in
            guard let self = self else { return }
            var isActive = false
            if let p = pid, p > 0, let running = NSRunningApplication(processIdentifier: pid_t(p)) {
                isActive = running.isActive
            }
            if !isActive, let rawPath = appPath, !rawPath.isEmpty {
                let targetURL = URL(fileURLWithPath: rawPath).standardizedFileURL
                isActive = NSWorkspace.shared.runningApplications.contains(where: {
                    $0.bundleURL?.standardizedFileURL == targetURL && $0.isActive
                })
            }
            self.onboardingState.keyMachine.markShadowActivationResult(isActive: isActive)
            self.onboardingController.render(forceRebuildBody: false)
        }
    }

    func startStatusPolling(fileURL: URL) {
        stopStatusPolling()
        self.activeStatusFileURL = fileURL
        self.lastShadowActivateKey = ""
        self.pollTimer = Timer.scheduledTimer(withTimeInterval: 0.5, repeats: true) { [weak self] _ in
            guard let self = self else { return }
            if let data = try? Data(contentsOf: fileURL),
               let ev = try? JSONDecoder().decode(WizardStatusFileEvent.self, from: data) {
                self.onboardingState.keyMachine.applyStatusEvent(ev)
            } else {
                self.onboardingState.keyMachine.tickCountdown()
            }
            let km = self.onboardingState.keyMachine
            if case .waitingRelogin = km.stage {
                let milestone = "\(km.activeShadowPid ?? 0):\(km.has415AutoOpenTimedOut ? 1 : 0)"
                if milestone != self.lastShadowActivateKey {
                    self.lastShadowActivateKey = milestone
                    self.bringShadowWeChatToFront(pid: km.activeShadowPid, appPath: km.activeShadowAppPath)
                    self.scheduleShadowActivationCheck(pid: km.activeShadowPid, appPath: km.activeShadowAppPath)
                }
            }
            self.onboardingController.render(forceRebuildBody: false)
        }
    }

    func stopStatusPolling() {
        pollTimer?.invalidate()
        pollTimer = nil
        if let url = activeStatusFileURL {
            try? FileManager.default.removeItem(at: url)
            activeStatusFileURL = nil
        }
    }

    func startKeySetupSubprocess(mode: KeyFetchMode, wxid: String, requiresAdmin: Bool, manualKey: String?) {
        let cleanWxid = KeyWizardStrategy.sanitizeWxid(wxid)
        let root = projectRoot
        let cliPath = (root as NSString).appendingPathComponent("cli.py")
        let knownRoot: String? = hasResolvedInitialDataRoot ? activeDataRoot : nil
        let userHome = WorkbenchDataRootResolver.resolveEffectiveUserHome()
        let statusURL = prepareStatusFileURL()
        let capTimeout = defaultCaptureTimeout

        onboardingState.keyMachine.beginFlow(mode: mode, timeoutSeconds: capTimeout)
        onboardingController.render(forceRebuildBody: true)
        startStatusPolling(fileURL: statusURL)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let effRoot = AppDelegate.resolveEffectiveDataRootOffMainThread(
                codeRoot: root,
                knownResolvedRoot: knownRoot
            )
            let env = WorkbenchDataRootResolver.buildPythonSubprocessEnvironment(
                baseEnv: ProcessInfo.processInfo.environment,
                dataRoot: effRoot,
                userHome: userHome
            )

            let procResult: BoundedProcessResult
            if requiresAdmin {
                let shellCmd = KeyWizardStrategy.buildPrivilegedShellCommand(
                    cliPath: cliPath,
                    mode: mode,
                    wxid: cleanWxid,
                    userHome: userHome,
                    statusFilePath: statusURL.path,
                    timeoutSeconds: capTimeout,
                    noSync: true,
                    dataDir: effRoot
                )
                procResult = BoundedSubprocessRunner.run(
                    executable: "/usr/bin/osascript",
                    arguments: ["-e", KeyWizardStrategy.adminAuthorizationAppleScript, shellCmd],
                    currentDirectory: root,
                    environment: env,
                    timeoutSeconds: TimeInterval(capTimeout + 90)
                )
            } else {
                var subArgs = [
                    "key-setup",
                    "--mode", mode.rawValue,
                    "--timeout", "\(capTimeout)",
                    "--status-file", statusURL.path,
                    "--no-sync",
                    "--json"
                ]
                if !cleanWxid.isEmpty {
                    subArgs.append(contentsOf: ["--wxid", cleanWxid])
                }
                var stdinBytes: Data? = nil
                if mode == .manual {
                    subArgs.append("--key-stdin")
                    if let keyStr = manualKey {
                        stdinBytes = (keyStr + "\n").data(using: .utf8)
                    }
                }
                procResult = AppDelegate.runPythonCLIOffMainThread(
                    projectRoot: root,
                    dataRoot: effRoot,
                    cliSubcommandArgs: subArgs,
                    stdinData: stdinBytes,
                    timeoutSeconds: TimeInterval(capTimeout + 60)
                )
            }

            var exitCode: Int32 = -1
            var outData = Data()
            var errText = ""
            switch procResult {
            case .completed(let code, let out, let err):
                exitCode = code
                outData = out
                errText = String(data: err, encoding: .utf8) ?? ""
            case .timedOut:
                exitCode = 2
                errText = "读取钥匙等待超时，请重试。"
            case .launchFailed(let msg):
                exitCode = 1
                errText = msg
            }

            let rawStdout = String(data: outData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            let jsonLine = rawStdout.components(separatedBy: .newlines).last ?? rawStdout
            let decoded = try? JSONDecoder().decode(KeySetupResponse.self, from: Data(jsonLine.utf8))

            let finalEvent: WizardStatusFileEvent? = {
                guard let d = try? Data(contentsOf: statusURL) else { return nil }
                return try? JSONDecoder().decode(WizardStatusFileEvent.self, from: d)
            }()

            DispatchQueue.main.async {
                self.stopStatusPolling()
                if let ev = finalEvent, (ev.phase == "timeout" || ev.phase == "error") && decoded == nil {
                    self.onboardingState.keyMachine.applyStatusEvent(ev)
                } else {
                    self.onboardingState.keyMachine.finishProcess(exitCode: exitCode, response: decoded, stderrText: errText)
                }
                self.onboardingState.recordKeyCaptureOutcome()
                self.onboardingController.render(forceRebuildBody: true)
                self.notifyWebViewRefreshHealth()

                if self.onboardingState.currentStep == .firstSync {
                    self.runOnboardingFirstSync()
                }
            }
        }
    }

    // MARK: - Step 4 First Sync Execution

    func runOnboardingFirstSync() {
        onboardingState.beginFirstSync()
        onboardingController.render(forceRebuildBody: true)

        let root = projectRoot
        let knownRoot: String? = hasResolvedInitialDataRoot ? activeDataRoot : nil
        let startTime = Date().timeIntervalSince1970

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let effRoot = AppDelegate.resolveEffectiveDataRootOffMainThread(
                codeRoot: root,
                knownResolvedRoot: knownRoot
            )
            let res = AppDelegate.runPythonCLIOffMainThread(
                projectRoot: root,
                dataRoot: effRoot,
                cliSubcommandArgs: ["sync", "--force"],
                timeoutSeconds: 600.0
            )

            var ok = false
            var rawErr = ""
            switch res {
            case .completed(let code, let out, let err):
                ok = (code == 0)
                let errS = String(data: err, encoding: .utf8) ?? ""
                let outS = String(data: out, encoding: .utf8) ?? ""
                rawErr = errS.isEmpty ? outS : errS
            case .timedOut:
                ok = false
                rawErr = "首次同步等待超时，请确认磁盘空间充足并点击重试。"
            case .launchFailed(let msg):
                ok = false
                rawErr = msg
            }

            let decDir = URL(fileURLWithPath: effRoot).appendingPathComponent("decrypted", isDirectory: true)
            let dbFiles = (try? FileManager.default.contentsOfDirectory(atPath: decDir.path))?.filter { $0.hasSuffix(".db") } ?? []
            let elapsedMs = (Date().timeIntervalSince1970 - startTime) * 1000.0

            DispatchQueue.main.async {
                self.activeDataRoot = effRoot
                self.hasResolvedInitialDataRoot = true
                if ok {
                    self.hasEnteredConfiguredWorkbench = true
                }
                self.onboardingState.finishFirstSync(
                    ok: ok,
                    syncedCount: dbFiles.count,
                    durationMs: elapsedMs,
                    rawError: rawErr
                )
                self.onboardingController.render(forceRebuildBody: true)
                self.refreshPreflightAsync()
                self.notifyWebViewRefreshHealth()
                if ok && !self.isNoServerPreviewMode {
                    self.restartServerAndReload()
                }
            }
        }
    }

    func runRestoreWeChatBundlePrivileged() {
        if onboardingState.isBusy { return }
        let root = projectRoot
        let cliPath = (root as NSString).appendingPathComponent("cli.py")
        let knownRoot: String? = hasResolvedInitialDataRoot ? activeDataRoot : nil
        let userHome = WorkbenchDataRootResolver.resolveEffectiveUserHome()
        onboardingState.keyMachine.beginFlow(mode: .lldb42, timeoutSeconds: 60)
        onboardingState.keyMachine.applyStatusEvent(WizardStatusFileEvent(
            phase: "restoring_signature",
            message: "正在恢复腾讯官方正版微信…"
        ))
        onboardingController.render(forceRebuildBody: true)

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self = self else { return }
            let effRoot = AppDelegate.resolveEffectiveDataRootOffMainThread(
                codeRoot: root,
                knownResolvedRoot: knownRoot
            )
            let shellCmd = KeyWizardStrategy.buildRestoreShellCommand(
                cliPath: cliPath,
                userHome: userHome,
                dataDir: effRoot
            )
            let env = WorkbenchDataRootResolver.buildPythonSubprocessEnvironment(
                baseEnv: ProcessInfo.processInfo.environment,
                dataRoot: effRoot,
                userHome: userHome
            )
            let res = BoundedSubprocessRunner.run(
                executable: "/usr/bin/osascript",
                arguments: ["-e", KeyWizardStrategy.adminAuthorizationAppleScript, shellCmd],
                currentDirectory: root,
                environment: env,
                timeoutSeconds: 120.0
            )
            DispatchQueue.main.async {
                switch res {
                case .completed(let code, _, _) where code == 0:
                    self.refreshPreflightAsync()
                    self.onboardingState.keyMachine.resetWithPreflight(self.onboardingState.preflight)
                    self.onboardingController.render(forceRebuildBody: true)
                case .completed(let code, _, let err):
                    let errStr = String(data: err, encoding: .utf8) ?? ""
                    self.onboardingState.keyMachine.finishProcess(exitCode: code, response: nil, stderrText: errStr)
                    self.onboardingController.render(forceRebuildBody: true)
                case .timedOut:
                    self.onboardingState.keyMachine.finishProcess(exitCode: 2, response: nil, stderrText: "恢复操作超时")
                    self.onboardingController.render(forceRebuildBody: true)
                case .launchFailed(let msg):
                    self.onboardingState.keyMachine.finishProcess(exitCode: 1, response: nil, stderrText: msg)
                    self.onboardingController.render(forceRebuildBody: true)
                }
            }
        }
    }

    // MARK: - Local Web Server Lifecycle (Strictly Off Main Thread)

    private static func normalizedCanonicalPath(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        return URL(fileURLWithPath: trimmed).resolvingSymlinksInPath().standardizedFileURL.path
    }

    private func isCompatibleServerAliveOffMainThread(
        expectedCodeRoot: String,
        expectedDataRoot: String,
        candidatePort: Int? = nil
    ) -> Bool {
        let reuseExternal = (ProcessInfo.processInfo.environment["WECHAT_REUSE_EXTERNAL_SERVER"] == "1")
        if !reuseExternal {
            guard let proc = serverProcess, proc.isRunning else {
                return false
            }
        }
        let targetPort = candidatePort ?? self.port
        guard let url = URL(string: "http://127.0.0.1:\(targetPort)/api/status") else { return false }
        var request = URLRequest(url: url)
        request.timeoutInterval = 0.6
        let sema = DispatchSemaphore(value: 0)
        var compatible = false
        let managedPid: Int? = serverProcess.map { Int($0.processIdentifier) }
        let wantCode = AppDelegate.normalizedCanonicalPath(expectedCodeRoot)
        let wantData = AppDelegate.normalizedCanonicalPath(expectedDataRoot)

        URLSession.shared.dataTask(with: request) { [weak self] data, response, _ in
            defer { sema.signal() }
            guard let http = response as? HTTPURLResponse, let d = data, d.count > 0 else { return }
            if http.statusCode == 423 {
                compatible = reuseExternal || (managedPid != nil)
                return
            }
            guard http.statusCode == 200,
                  let obj = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] else {
                return
            }
            let gotCode = AppDelegate.normalizedCanonicalPath((obj["code_root"] as? String) ?? "")
            let gotData = AppDelegate.normalizedCanonicalPath((obj["data_root"] as? String) ?? "")
            if !reuseExternal, let mPid = managedPid, let sPid = obj["server_pid"] as? Int, sPid != mPid {
                return
            }
            if !wantCode.isEmpty, (gotCode.isEmpty || gotCode != wantCode) {
                return
            }
            if !wantData.isEmpty, (gotData.isEmpty || gotData != wantData) {
                return
            }
            let srcReadable = (obj["src_any_readable"] as? Bool) == true
            let srcDenied = (obj["src_permission_denied"] as? Bool) == true
            DispatchQueue.main.async {
                self?.serverConfirmedSourceReadable = (srcReadable && !srcDenied)
            }
            compatible = true
        }.resume()
        _ = sema.wait(timeout: .now() + 0.75)
        return compatible
    }

    private func stopManagedServerOffMainThread() {
        if isNoServerPreviewMode { return }
        if let proc = serverProcess, proc.isRunning {
            let pid = proc.processIdentifier
            proc.terminate()
            Thread.sleep(forTimeInterval: 0.15)
            if proc.isRunning, pid > 0 {
                kill(pid, SIGKILL)
            }
        }
        serverProcess = nil
    }

    private func ensureServerRunningOffMainThread(forceRestart: Bool = false, dataRoot: String) {
        if isNoServerPreviewMode { return }
        let effRoot = AppDelegate.resolveEffectiveDataRootOffMainThread(
            codeRoot: projectRoot,
            knownResolvedRoot: dataRoot.isEmpty ? nil : dataRoot
        )
        if forceRestart {
            stopManagedServerOffMainThread()
        }
        if !isCompatibleServerAliveOffMainThread(expectedCodeRoot: projectRoot, expectedDataRoot: effRoot, candidatePort: self.port) {
            stopManagedServerOffMainThread()

            // 契约第六节第 4 条：启动服务前探测端口，占用即顺延（28765→28766…最多 10 个）
            let selectedPort = WorkbenchPortProbe.selectAvailablePort(
                preferredPort: self.preferredBasePort,
                maxAttempts: WorkbenchPortProbe.defaultMaxAttempts
            )
            self.port = selectedPort
            let envSnap = self.envStore.writeEnvStateOffMainThread(
                dataRoot: effRoot,
                port: selectedPort,
                userHome: WorkbenchDataRootResolver.resolveEffectiveUserHome()
            )
            DispatchQueue.main.async { [weak self] in
                self?.latestEnvState = envSnap
            }

            let serverPy = (projectRoot as NSString).appendingPathComponent("web/server.py")
            let proc = Process()
            proc.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            proc.arguments = [serverPy, "\(selectedPort)"]
            proc.currentDirectoryURL = URL(fileURLWithPath: projectRoot)
            proc.environment = WorkbenchDataRootResolver.buildPythonSubprocessEnvironment(
                baseEnv: ProcessInfo.processInfo.environment,
                dataRoot: effRoot,
                port: selectedPort,
                userHome: WorkbenchDataRootResolver.resolveEffectiveUserHome()
            )
            try? proc.run()
            self.serverProcess = proc

            for _ in 0..<30 {
                Thread.sleep(forTimeInterval: 0.15)
                if isCompatibleServerAliveOffMainThread(expectedCodeRoot: projectRoot, expectedDataRoot: effRoot, candidatePort: selectedPort) {
                    break
                }
            }
        }
    }

    func ensureServerRunningAsync() {
        if isNoServerPreviewMode { return }
        let dataSnap = hasResolvedInitialDataRoot ? activeDataRoot : ""
        serverQueue.async { [weak self] in
            self?.ensureServerRunningOffMainThread(forceRestart: false, dataRoot: dataSnap)
        }
    }

    func ensureServerRunningAndLoadAsync() {
        if isNoServerPreviewMode { return }
        let dataSnap = hasResolvedInitialDataRoot ? activeDataRoot : ""
        serverQueue.async { [weak self] in
            guard let self = self else { return }
            self.ensureServerRunningOffMainThread(forceRestart: false, dataRoot: dataSnap)
            DispatchQueue.main.async {
                self.loadWorkbench()
            }
        }
    }

    func restartServerAndReload() {
        if isNoServerPreviewMode { return }
        let dataSnap = hasResolvedInitialDataRoot ? activeDataRoot : ""
        serverQueue.async { [weak self] in
            guard let self = self else { return }
            self.ensureServerRunningOffMainThread(forceRestart: true, dataRoot: dataSnap)
            DispatchQueue.main.async {
                self.reloadWorkbench()
            }
        }
    }

    func loadWorkbench() {
        if isNoServerPreviewMode { return }
        let timestamp = Int(Date().timeIntervalSince1970)
        guard let url = URL(string: "http://127.0.0.1:\(port)/?_=\(timestamp)") else { return }
        var req = URLRequest(url: url)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        webView.load(req)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        guard !isNoServerPreviewMode else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { [weak self] in
            self?.loadWorkbench()
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        guard !isNoServerPreviewMode else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { [weak self] in
            self?.loadWorkbench()
        }
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.cancel)
            return
        }

        if url.scheme == "http", url.host == "127.0.0.1", url.port == port {
            decisionHandler(.allow)
            return
        }

        if navigationAction.navigationType == .linkActivated || navigationAction.targetFrame == nil {
            NSWorkspace.shared.open(url)
        }
        decisionHandler(.cancel)
    }

    // MARK: - Menu Bar

    func setupMainMenu() {
        let mainMenu = NSMenu()

        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenuItem.submenu = appMenu
        appMenu.addItem(withTitle: "关于 微信数据工作台", action: nil, keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "打开开箱配置向导…", action: #selector(openKeySetupWizard), keyEquivalent: "k")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "隐藏 微信数据工作台", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthersItem = NSMenuItem(title: "隐藏其他", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthersItem.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(hideOthersItem)
        appMenu.addItem(withTitle: "全部显示", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "退出 微信数据工作台", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "编辑")
        editMenuItem.submenu = editMenu
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "复制", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")

        let keyMenuItem = NSMenuItem()
        mainMenu.addItem(keyMenuItem)
        let keyMenu = NSMenu(title: "连接与同步")
        keyMenuItem.submenu = keyMenu
        keyMenu.addItem(withTitle: "打开开箱配置向导…", action: #selector(openKeySetupWizard), keyEquivalent: "K")
        keyMenu.addItem(withTitle: "立即同步最新消息", action: #selector(handleQuickSyncClicked), keyEquivalent: "s")

        let viewMenuItem = NSMenuItem()
        mainMenu.addItem(viewMenuItem)
        let viewMenu = NSMenu(title: "视图")
        viewMenuItem.submenu = viewMenu
        viewMenu.addItem(withTitle: "重新加载界面", action: #selector(reloadWorkbench), keyEquivalent: "r")
        let forceReloadItem = NSMenuItem(title: "清理界面缓存并刷新", action: #selector(reloadWorkbench), keyEquivalent: "R")
        forceReloadItem.keyEquivalentModifierMask = [.command, .shift]
        viewMenu.addItem(forceReloadItem)

        NSApp.mainMenu = mainMenu
    }

    @objc func reloadWorkbench() {
        let websiteDataTypes = NSSet(array: [WKWebsiteDataTypeDiskCache, WKWebsiteDataTypeMemoryCache])
        let date = Date(timeIntervalSince1970: 0)
        WKWebsiteDataStore.default().removeData(ofTypes: websiteDataTypes as! Set<String>, modifiedSince: date) { [weak self] in
            DispatchQueue.main.async {
                self?.loadWorkbench()
            }
        }
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.name == "workbenchAccountChanged" {
            refreshPreflightAsync()
            return
        }
        if message.name == "workbench" {
            handleWorkbenchBridgeMessage(message.body)
        }
    }

    // MARK: - 2.2.2 Native Workbench Bridge & F1 Drag-and-Drop Overlay

    static func resolveDraggableAppBundleURL() -> URL {
        let bundleURL = Bundle.main.bundleURL
        if bundleURL.pathExtension.lowercased() == "app" {
            return bundleURL
        }
        if let execURL = Bundle.main.executableURL {
            var cursor = execURL.resolvingSymlinksInPath()
            for _ in 0..<4 {
                cursor = cursor.deletingLastPathComponent()
                if cursor.pathExtension.lowercased() == "app" {
                    return cursor
                }
            }
        }
        let installedPath = "/Applications/微信数据工作台.app"
        if FileManager.default.fileExists(atPath: installedPath) {
            return URL(fileURLWithPath: installedPath)
        }
        return bundleURL
    }

    private var shouldSuppressExternalWorkspaceOpen: Bool {
        let env = ProcessInfo.processInfo.environment
        return env["WECHAT_KEY_OFFLINE_ONLY"] == "1" || env["WECHAT_SUPPRESS_EXTERNAL_OPEN"] == "1"
    }

    func openExternalSystemSettingsSafely(_ urlString: String) {
        guard urlString.hasPrefix("x-apple.systempreferences:"),
              let url = URL(string: urlString) else { return }
        guard !shouldSuppressExternalWorkspaceOpen else { return }
        NSWorkspace.shared.open(url)
    }

    func openOfficialWeChatAppSafely() {
        guard !shouldSuppressExternalWorkspaceOpen else { return }
        let appURL = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.tencent.xinWeChat")
            ?? URL(fileURLWithPath: "/Applications/WeChat.app")
        guard FileManager.default.fileExists(atPath: appURL.path) else { return }
        let cfg = NSWorkspace.OpenConfiguration()
        cfg.activates = true
        NSWorkspace.shared.openApplication(at: appURL, configuration: cfg, completionHandler: nil)
    }

    func handleWorkbenchBridgeMessage(_ body: Any) {
        switch WorkbenchBridgeCommand.parse(body: body) {
        case .openSettings(let urlString):
            if urlString.contains("Privacy_AllFiles") {
                presentFdaAuthorizationFlow(urlString: urlString, preferredState: nil)
            } else {
                openExternalSystemSettingsSafely(urlString)
            }
        case .openWeChat:
            openOfficialWeChatAppSafely()
        case .ignored:
            break
        }
    }

    func autoTriggerStartupFdaFlowIfNeeded(_ state: FdaTriState) {
        guard state == .missing || state == .mismatch else { return }
        guard !hasAutoTriggeredStartupFdaOverlay else { return }
        hasAutoTriggeredStartupFdaOverlay = true
        presentFdaAuthorizationFlow(
            urlString: WorkbenchFdaDetector.systemSettingsFdaURL,
            preferredState: state
        )
    }

    private func inferCurrentOverlayFdaState(preferredState: FdaTriState?) -> FdaTriState {
        if let pref = preferredState, (pref == .mismatch || pref == .missing) {
            return pref
        }
        if latestFdaTriState == .mismatch || latestFdaTriState == .missing {
            return latestFdaTriState
        }
        let changed = latestEnvState?.signing.changed_since_last_run == true
        let pfMis = (onboardingState.preflight?.permissions?.fda_status == "mismatch")
            || (onboardingState.preflight?.permissions?.stale_after_upgrade == true)
        let hadPrior = WorkbenchFdaDetector.hasEverGrantedFdaOrConfigured(dataRoot: activeDataRoot)
        return (changed || pfMis || hadPrior) ? .mismatch : .missing
    }

    func presentFdaAuthorizationFlow(urlString: String, preferredState: FdaTriState?) {
        let targetState = inferCurrentOverlayFdaState(preferredState: preferredState)
        openExternalSystemSettingsSafely(urlString)
        fdaOverlayMachine.present(state: targetState)
        if let overlay = fdaOverlayView, let rootView = window.contentView {
            overlay.frame = rootView.bounds
            overlay.currentDraggableBundleURL = AppDelegate.resolveDraggableAppBundleURL()
            overlay.syncWithStateMachine(forceLayout: true)
            overlay.isHidden = false
            rootView.addSubview(overlay, positioned: .above, relativeTo: nil)
        }
        startFdaOverlayPolling()
    }

    func dismissFdaOverlay() {
        stopFdaOverlayPolling()
        fdaOverlayMachine.dismiss()
        fdaOverlayView?.isHidden = true
    }

    func startFdaOverlayPolling() {
        stopFdaOverlayPolling()
        fdaOverlayPollTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            self?.probeFdaOverlayOnceAsync()
        }
    }

    func stopFdaOverlayPolling() {
        fdaOverlayPollTimer?.invalidate()
        fdaOverlayPollTimer = nil
    }

    func probeFdaOverlayOnceAsync() {
        guard fdaOverlayMachine.isVisible, !isFdaOverlayProbeInFlight else { return }
        isFdaOverlayProbeInFlight = true
        let changed = latestEnvState?.signing.changed_since_last_run ?? false
        let currentRoot = activeDataRoot

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let detected = WorkbenchFdaDetector.detectFdaStateOffMainThread(
                userHome: WorkbenchDataRootResolver.resolveEffectiveUserHome(),
                dataRoot: currentRoot,
                changedSinceLastRun: changed
            )
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.isFdaOverlayProbeInFlight = false
                self.latestFdaTriState = detected
                let becameOk = self.fdaOverlayMachine.recordPollTick(currentState: detected)
                if becameOk {
                    self.stopFdaOverlayPolling()
                    self.fdaOverlayView?.isHidden = true
                    self.ensureServerRunningAsync()
                    self.notifyWebViewRefreshHealth()
                    self.refreshPreflightAsync()
                } else {
                    self.fdaOverlayView?.syncWithStateMachine()
                }
            }
        }
    }

    func exportDiagnosticsFromOverlay() {
        let targetPort = self.port
        guard let url = URL(string: "http://127.0.0.1:\(targetPort)/api/diagnostics/export") else { return }
        fdaOverlayView?.setExportingDiagnostics(true, hasExportedFile: lastExportedDiagnosticPath != nil)
        fdaOverlayMachine.updateDiagnosticHint("正在生成脱敏诊断包…")
        fdaOverlayView?.syncWithStateMachine(forceLayout: true)

        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = Data("{}".utf8)
        req.timeoutInterval = 25.0

        URLSession.shared.dataTask(with: req) { [weak self] data, response, _ in
            DispatchQueue.main.async {
                guard let self = self else { return }
                if let http = response as? HTTPURLResponse,
                   let d = data,
                   let obj = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] {
                    if (200..<300).contains(http.statusCode),
                       (obj["ok"] as? Bool) == true,
                       let exportedPath = (obj["path"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
                       !exportedPath.isEmpty {
                        self.lastExportedDiagnosticPath = exportedPath
                        let fileName = (exportedPath as NSString).lastPathComponent
                        self.fdaOverlayMachine.updateDiagnosticHint("诊断包已保存到桌面：\(fileName)")
                        self.fdaOverlayView?.setExportingDiagnostics(false, hasExportedFile: true)
                        return
                    }
                    if let errObj = obj["error"] as? [String: Any],
                       let errTitle = (errObj["title"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines),
                       !errTitle.isEmpty {
                        self.fdaOverlayMachine.updateDiagnosticHint(errTitle)
                        self.fdaOverlayView?.setExportingDiagnostics(false, hasExportedFile: self.lastExportedDiagnosticPath != nil)
                        return
                    }
                }
                self.fdaOverlayMachine.updateDiagnosticHint("出了点问题，可点击按钮重新导出诊断")
                self.fdaOverlayView?.setExportingDiagnostics(false, hasExportedFile: self.lastExportedDiagnosticPath != nil)
            }
        }.resume()
    }

    func windowWillClose(_ notification: Notification) {
        NSApp.terminate(nil)
    }

    func applicationWillTerminate(_ notification: Notification) {
        stopFdaOverlayPolling()
        if let proc = serverProcess, proc.isRunning {
            let pid = proc.processIdentifier
            proc.terminate()
            usleep(100_000)
            if proc.isRunning, pid > 0 {
                kill(pid, SIGKILL)
            }
        }
        serverProcess = nil
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    // MARK: - Offline UI Verification Screenshot Exporter (Runs Subprocess Off Main Thread)

    private func captureViewPNG(_ view: NSView, to fileURL: URL) {
        view.layoutSubtreeIfNeeded()
        view.displayIfNeeded()
        guard let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return }
        view.cacheDisplay(in: view.bounds, to: rep)
        if let png = rep.representation(using: .png, properties: [:]) {
            try? png.write(to: fileURL)
        }
    }

    private func exportVerificationScreenshotsAsync(to outDirPath: String) {
        let root = projectRoot
        let knownRoot: String? = hasResolvedInitialDataRoot ? activeDataRoot : nil

        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let effRoot = AppDelegate.resolveEffectiveDataRootOffMainThread(
                codeRoot: root,
                knownResolvedRoot: knownRoot
            )
            let outcome = AppDelegate.executePreflightOffMainThread(
                projectRoot: root,
                dataRoot: effRoot,
                timeoutSeconds: 20.0
            )
            DispatchQueue.main.async {
                self?.renderAndSaveVerificationScreenshots(to: outDirPath, outcome: outcome)
            }
        }
    }

    private func renderAndSaveVerificationScreenshots(to outDirPath: String, outcome: PreflightRunOutcome) {
        let outDir = URL(fileURLWithPath: outDirPath, isDirectory: true)
        try? FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)
        guard let rootView = window.contentView else {
            NSApp.terminate(nil)
            return
        }

        onboardingController.rootView.frame = rootView.bounds
        onboardingController.rootView.isHidden = false
        workbenchContainerView.isHidden = true

        // 0. 启动中「正在检查电脑与微信环境…」与超时提示截图
        onboardingState.markPreflightChecking()
        onboardingState.jumpToStep(.preflight)
        onboardingController.render(forceRebuildBody: true)
        captureViewPNG(onboardingController.rootView, to: outDir.appendingPathComponent("00_step1_async_checking_nonblocking.png"))

        onboardingState.markPreflightTimedOutOrFailed(isTimeout: true)
        onboardingController.render(forceRebuildBody: true)
        captureViewPNG(onboardingController.rootView, to: outDir.appendingPathComponent("00b_step1_timeout_tcc_prompt_retry.png"))

        if case .success(let realCheck) = outcome {
            let redactedAccounts = realCheck.accounts.enumerated().map { idx, a in
                AccountCandidate(
                    myWxid: "wxid_demo\(idx + 1)",
                    dbPath: "~/Library/Containers/com.tencent.xinWeChat/...",
                    dbCount: a.dbCount,
                    latestActive: a.latestActive
                )
            }
            let sanitizedCheck = KeyPreflightResponse(
                status: realCheck.status,
                data_root: realCheck.data_root,
                config_exists: false,
                config_ready: false,
                config_detail: "首次使用，待连接本机微信",
                configured_wxid: "",
                recommended_wxid: redactedAccounts.first?.myWxid ?? "wxid_demo1",
                recommended_mode: realCheck.recommended_mode,
                recommended_wxkey_mode: realCheck.recommended_wxkey_mode,
                wxkey_ready: realCheck.wxkey_ready,
                pending_official_backup: false,
                wechat_running: realCheck.wechat_running,
                wechat_app: realCheck.wechat_app,
                sip: realCheck.sip,
                lldb: realCheck.lldb,
                environment: realCheck.environment,
                permissions: realCheck.permissions,
                accounts: redactedAccounts,
                external_cache_available: false,
                external_cache_sources: []
            )

            onboardingState.updatePreflight(sanitizedCheck, detectedChip: SipGuideController.detectChip())
            onboardingState.jumpToStep(.preflight)
            onboardingController.render(forceRebuildBody: true)
            captureViewPNG(onboardingController.rootView, to: outDir.appendingPathComponent("01_step1_preflight_real_mac.png"))
        }

        // 授权失配（换了新版本，提示先在列表里删掉旧的“微信数据工作台”再把新的拖进去）截图
        let stalePerm = PermissionsReport(
            can_proceed: false,
            all_green: false,
            full_disk_access_granted: false,
            fda_status: "mismatch",
            stale_after_upgrade: true,
            lldb_ready: true,
            devtools_enabled: true,
            is_admin: true,
            omitted_note: "安心说明：本工具不模拟鼠标键盘、不操控其他软件，因此不需要「辅助功能」或「自动化」权限。",
            items: [
                PreflightCheckItem(
                    id: "full_disk_access",
                    title: "完全磁盘访问权限（需重新打开一次）",
                    level: "error",
                    badge: "⚠️",
                    summary: "因为换了新版本，要先在列表里删掉旧的“微信数据工作台”再把新的拖进去。",
                    remedy: "点右侧「去重新授权」，在列表里选中旧的“微信数据工作台”点左下角「−」删掉，再从「应用程序」把新的拖进去并打开开关（原来的数据不受影响）。",
                    settings_url: "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
                    required: true,
                    granted: false,
                    fda_status: "mismatch",
                    stale_after_upgrade: true,
                    button_label: "去重新授权"
                ),
                PreflightCheckItem(
                    id: "developer_tools",
                    title: "苹果系统辅助组件",
                    level: "ok",
                    badge: "✅",
                    summary: "已准备就绪，无需额外设置。",
                    settings_url: "x-apple.systempreferences:com.apple.preference.security?Privacy_DevTools",
                    required: true,
                    granted: true,
                    button_label: "查看系统设置",
                    lldb_ready: true,
                    devtools_enabled: true
                ),
                PreflightCheckItem(
                    id: "admin_auth",
                    title: "电脑账户验证",
                    level: "ok",
                    badge: "✅",
                    summary: "已就绪。遇到苹果系统确认框时按指纹或输开机密码即可。",
                    settings_url: "x-apple.systempreferences:com.apple.Users-Groups-Settings.extension",
                    required: false,
                    granted: true,
                    button_label: "打开账户设置"
                )
            ]
        )
        let stalePf = KeyPreflightResponse(
            status: "ok",
            config_exists: true,
            config_ready: false,
            config_detail: "需重新打开磁盘访问开关",
            configured_wxid: "wxid_demo1",
            recommended_wxid: "wxid_demo1",
            wechat_running: false,
            wechat_app: WeChatAppStatus(installed: true, path: "/Applications/WeChat.app", version: "4.2.1", build: "1", signature_valid: true, signature_tampered: false, signature_detail: "腾讯官方正版"),
            sip: SipStatus(sip_disabled: false, detail: "正常"),
            lldb: LldbStatus(lldb_ready: true, detail: "ready"),
            environment: onboardingState.preflight?.environment,
            permissions: stalePerm,
            accounts: [],
            external_cache_available: false,
            external_cache_sources: []
        )
        let staleSM = OnboardingStateMachine(initialStep: .permissions, chip: .appleSilicon)
        staleSM.updatePreflight(stalePf, detectedChip: .appleSilicon)
        _ = staleSM.advanceFromPermissions()
        let staleVC = OnboardingViewController(stateMachine: staleSM)
        staleVC.rootView.frame = rootView.bounds
        staleVC.render(forceRebuildBody: true)
        captureViewPNG(staleVC.rootView, to: outDir.appendingPathComponent("03b_step2_stale_permission_after_upgrade.png"))

        // Step 3 截图 A：头像 + 昵称 + 微信号 + 已连接 ✓ 默认直接进工作台（不露出内部标识或方案名词）
        let step3WeChatApp = WeChatAppStatus(installed: true, path: "/Applications/WeChat.app", version: "4.1.15", build: "1", is_v4: true, is_4_1_10_plus: true, is_4_2_plus: false, signature_valid: true, signature_tampered: false, signature_detail: "腾讯官方正版")
        let step3ModeSeed = KeyPreflightResponse(
            status: "ok",
            config_exists: true,
            config_ready: true,
            config_detail: "已连接微信号",
            configured_wxid: "wxid_demo1",
            recommended_wxid: "wxid_demo1",
            wechat_running: true,
            wechat_app: step3WeChatApp,
            sip: SipStatus(sip_disabled: false, detail: "正常"),
            lldb: LldbStatus(lldb_ready: true, detail: "ready"),
            accounts: [],
            external_cache_available: false,
            external_cache_sources: []
        )
        let step3ConnectedPf = KeyPreflightResponse(
            status: "ok",
            config_exists: true,
            config_ready: true,
            config_key_saved: true,
            config_detail: "已连接微信号",
            configured_wxid: "wxid_demo1",
            configured_display_name: "主号演示",
            recommended_wxid: "wxid_demo1",
            recommended_mode: KeyWizardStrategy.recommendedMode(for: step3ModeSeed).rawValue,
            recommended_wxkey_mode: KeyWizardStrategy.recommendedWxkeyMode(for: step3ModeSeed).rawValue,
            wxkey_ready: true,
            wechat_running: true,
            wechat_app: step3WeChatApp,
            sip: SipStatus(sip_disabled: false, detail: "正常"),
            lldb: LldbStatus(lldb_ready: true, detail: "ready"),
            environment: onboardingState.preflight?.environment,
            permissions: PermissionsReport(can_proceed: true, all_green: true, full_disk_access_granted: true, lldb_ready: true, devtools_enabled: true, is_admin: true, omitted_note: "", items: []),
            accounts: [
                AccountCandidate(
                    myWxid: "wxid_demo1",
                    dbPath: "/mock",
                    dbCount: 26,
                    latestActive: "2026-12-05 14:15:00",
                    already_added: true,
                    key_saved: true,
                    key_valid: true,
                    key_storage: "keychain",
                    nickname: "演示主号",
                    alias: "demo_wechat_id",
                    display_name: "演示主号"
                ),
                AccountCandidate(
                    myWxid: "wxid_demo2",
                    dbPath: "/mock",
                    dbCount: 19,
                    latestActive: "2026-12-05 12:00:00",
                    already_added: false,
                    key_saved: false,
                    key_valid: false,
                    key_storage: "missing",
                    display_name: "账号2（最近活跃 2026-12-05）"
                )
            ],
            external_cache_available: false,
            external_cache_sources: []
        )
        let s3ConnectedSM = OnboardingStateMachine(initialStep: .keyCapture, chip: .appleSilicon)
        s3ConnectedSM.updatePreflight(step3ConnectedPf, detectedChip: .appleSilicon)
        let s3ConnectedVC = OnboardingViewController(stateMachine: s3ConnectedSM)
        s3ConnectedVC.rootView.frame = rootView.bounds
        s3ConnectedVC.render(forceRebuildBody: true)
        captureViewPNG(s3ConnectedVC.rootView, to: outDir.appendingPathComponent("04a_step3_connected_avatar_alias.png"))

        // Step 3 截图 B：微信 4.15 等待满 20 秒自动切为「请看屏幕最前面那个微信窗口，点一下『进入微信』」且保留 300s 倒计时
        let s3SwitchSM = OnboardingStateMachine(initialStep: .keyCapture, chip: .appleSilicon)
        s3SwitchSM.updatePreflight(step3ConnectedPf, detectedChip: .appleSilicon)
        s3SwitchSM.keyMachine.beginFlow(mode: .wxkey, timeoutSeconds: 300)
        let tDemo: Double = 10_000_000.0
        s3SwitchSM.keyMachine.applyStatusEvent(WizardStatusFileEvent(
            phase: "waiting_relogin",
            message: "请点进入微信",
            timestamp: tDemo,
            timeout_seconds: 300,
            deadline_epoch: tDemo + 300.0,
            waiting_started_epoch: tDemo,
            shadow_pid: 8888,
            shadow_app_path: "/mock/WeChat-shadow.app",
            wxkey_profile: "wxkey_41"
        ), nowEpoch: tDemo + 21.0)
        let s3SwitchVC = OnboardingViewController(stateMachine: s3SwitchSM)
        s3SwitchVC.rootView.frame = rootView.bounds
        s3SwitchVC.render(forceRebuildBody: true)
        captureViewPNG(s3SwitchVC.rootView, to: outDir.appendingPathComponent("04b_step3_415_20s_switch_enter_wechat.png"))

        // 2.2.2 F1 就地拖拽浮层截图（授权失配态 + 30 秒兜底双按钮态）
        let f1Machine = FdaOverlayStateMachine()
        f1Machine.present(state: .mismatch)
        let f1Overlay = FdaDragOverlayView(
            frame: rootView.bounds,
            stateMachine: f1Machine,
            appBundleURL: AppDelegate.resolveDraggableAppBundleURL()
        )
        f1Overlay.syncWithStateMachine(forceLayout: true)
        captureViewPNG(f1Overlay, to: outDir.appendingPathComponent("05a_f1_overlay_mismatch.png"))

        for _ in 0..<30 {
            _ = f1Machine.recordPollTick(currentState: .mismatch)
        }
        f1Overlay.syncWithStateMachine(forceLayout: true)
        captureViewPNG(f1Overlay, to: outDir.appendingPathComponent("05b_f1_overlay_30s_fallback.png"))

        NSApp.terminate(nil)
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.run()
