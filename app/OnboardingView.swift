import Cocoa

/// 首次开箱五步向导视图控制器：
/// ① 环境预检（开箱首屏） → ② 系统权限（深链+自动重检） → ③ 连接微信（B主线/4.2确认页/失败才露A兜底） → ④ 首次同步 → ⑤ 进入工作台
final class OnboardingViewController: NSObject {
    let stateMachine: OnboardingStateMachine
    let rootView: OnboardingCanvasView

    // Callbacks wired by AppDelegate
    var onRequestRecheck: (() -> Void)?
    var onOpenSystemSettings: ((String) -> Void)?
    var onOpenWeChatApp: (() -> Void)?
    var onInstallCommandLineTools: (() -> Void)?
    var onEnableDevToolsSecurity: (() -> Void)?
    var onStartKeyCapture: ((KeyFetchMode, String, String?) -> Void)?
    var onRestoreOfficialBackup: (() -> Void)?
    var onOpenSipGuideFallback: ((KeyFetchMode) -> Void)?
    var onOpenSipReEnableGuide: (() -> Void)?
    var onStartFirstSync: (() -> Void)?
    var onEnterWorkbench: (() -> Void)?
    var onDismissToWorkbenchPreview: (() -> Void)?
    var onBringShadowToFront: (() -> Void)?

    // Persistent subviews inside card
    private var headerRightBtn: NSButton!
    private var stepPillsStack: NSView!
    private var warningBanner: NSView!
    private var warningLabel: NSTextField!
    private var bodyContainer: NSView!
    private var footerBackBtn: NSButton!
    private var footerSecondaryBtn: NSButton!
    private var footerPrimaryBtn: NSButton!

    // Step 3 persistent controls (for live 0.5s countdown updates without rebuilding text input focus)
    private var accountPopup: NSPopUpButton?
    private var manualKeyField: NSSecureTextField?
    private var step3LiveHeadline: NSTextField?
    private var step3LiveCountdown: NSTextField?
    private var step3LiveProgress: NSProgressIndicator?
    private var step3LiveBody: NSTextField?
    private var step3LiveCard: NSView?
    private var step3Spinner: NSProgressIndicator?
    private var step3BringFrontBtn: NSButton?
    private var lastRenderedStep: OnboardingStep?
    private var lastStep3WasInteractiveReady: Bool = false

    static let brandGreen = NSColor(calibratedRed: 0.027, green: 0.757, blue: 0.376, alpha: 1.0)
    static let deepGreen = NSColor(calibratedRed: 0.02, green: 0.45, blue: 0.21, alpha: 1.0)
    static let cardWidth: CGFloat = 880
    static let cardHeight: CGFloat = 668

    init(stateMachine: OnboardingStateMachine) {
        self.stateMachine = stateMachine
        self.rootView = OnboardingCanvasView(frame: NSRect(x: 0, y: 0, width: 1200, height: 800))
        super.init()
        buildChrome()
        render(forceRebuildBody: true)
    }

    // MARK: - Outer Chrome & Card Skeleton

    private func buildChrome() {
        let card = rootView.cardView
        let W = OnboardingViewController.cardWidth
        let H = OnboardingViewController.cardHeight

        // 1. Top Brand & Safety Promise Header inside card
        let topHeader = NSView(frame: NSRect(x: 0, y: H - 68, width: W, height: 68))
        topHeader.wantsLayer = true
        topHeader.layer?.backgroundColor = NSColor(calibratedRed: 0.965, green: 0.985, blue: 0.972, alpha: 1.0).cgColor

        let appTitle = NSTextField(labelWithString: "💬 微信数据工作台 · 开始使用")
        appTitle.font = NSFont.systemFont(ofSize: 18, weight: .bold)
        appTitle.textColor = NSColor(calibratedWhite: 0.1, alpha: 1.0)
        appTitle.frame = NSRect(x: 28, y: 34, width: 340, height: 24)
        topHeader.addSubview(appTitle)

        let promiseLabel = NSTextField(labelWithString: "🔒 只读取你自己电脑上的聊天记录，不会修改、上传或删除任何数据")
        promiseLabel.font = NSFont.systemFont(ofSize: 12, weight: .medium)
        promiseLabel.textColor = OnboardingViewController.deepGreen
        promiseLabel.frame = NSRect(x: 28, y: 11, width: 580, height: 18)
        topHeader.addSubview(promiseLabel)

        let previewBtn = NSButton(title: "先看看工作台界面", target: self, action: #selector(handlePreviewWorkbenchClicked))
        previewBtn.bezelStyle = .rounded
        previewBtn.font = NSFont.systemFont(ofSize: 12)
        previewBtn.frame = NSRect(x: W - 168, y: 20, width: 142, height: 28)
        topHeader.addSubview(previewBtn)
        self.headerRightBtn = previewBtn

        let sep1 = NSBox(frame: NSRect(x: 0, y: 0, width: W, height: 1))
        sep1.boxType = .separator
        topHeader.addSubview(sep1)
        card.addSubview(topHeader)

        // 2. Five-Step Progress Bar
        let stepBar = NSView(frame: NSRect(x: 28, y: H - 114, width: W - 56, height: 38))
        card.addSubview(stepBar)
        self.stepPillsStack = stepBar

        // 3. Optional Inline Warning Banner (for friendly step gate messages)
        let warnBox = NSView(frame: NSRect(x: 28, y: H - 156, width: W - 56, height: 36))
        warnBox.wantsLayer = true
        warnBox.layer?.cornerRadius = 8
        warnBox.layer?.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.965, blue: 0.90, alpha: 1.0).cgColor
        warnBox.layer?.borderWidth = 1
        warnBox.layer?.borderColor = NSColor.systemOrange.withAlphaComponent(0.65).cgColor
        warnBox.isHidden = true

        let warnLbl = NSTextField(wrappingLabelWithString: "")
        warnLbl.font = NSFont.systemFont(ofSize: 12.2, weight: .medium)
        warnLbl.textColor = NSColor(calibratedRed: 0.68, green: 0.30, blue: 0.0, alpha: 1.0)
        warnLbl.frame = NSRect(x: 12, y: 8, width: W - 80, height: 20)
        warnBox.addSubview(warnLbl)
        card.addSubview(warnBox)
        self.warningBanner = warnBox
        self.warningLabel = warnLbl

        // 4. Central Step Body Container
        let body = NSView(frame: NSRect(x: 28, y: 68, width: W - 56, height: H - 188))
        card.addSubview(body)
        self.bodyContainer = body

        // 5. Bottom Navigation Footer
        let sep2 = NSBox(frame: NSRect(x: 0, y: 60, width: W, height: 1))
        sep2.boxType = .separator
        card.addSubview(sep2)

        let backBtn = NSButton(title: "← 上一步", target: self, action: #selector(handleBackClicked))
        backBtn.bezelStyle = .rounded
        backBtn.font = NSFont.systemFont(ofSize: 13)
        backBtn.frame = NSRect(x: 28, y: 15, width: 132, height: 32)
        card.addSubview(backBtn)
        self.footerBackBtn = backBtn

        let secBtn = NSButton(title: "↻ 重新检测", target: self, action: #selector(handleFooterSecondaryClicked))
        secBtn.bezelStyle = .rounded
        secBtn.font = NSFont.systemFont(ofSize: 12.5)
        secBtn.frame = NSRect(x: 170, y: 15, width: 220, height: 32)
        card.addSubview(secBtn)
        self.footerSecondaryBtn = secBtn

        let primBtn = NSButton(title: "下一步 →", target: self, action: #selector(handleFooterPrimaryClicked))
        primBtn.bezelStyle = .rounded
        primBtn.keyEquivalent = "\r"
        if #available(macOS 11.0, *) {
            primBtn.bezelColor = OnboardingViewController.brandGreen
        }
        primBtn.font = NSFont.systemFont(ofSize: 13.5, weight: .semibold)
        primBtn.frame = NSRect(x: W - 318, y: 13, width: 290, height: 36)
        card.addSubview(primBtn)
        self.footerPrimaryBtn = primBtn
    }

    // MARK: - Render Dispatcher

    func render(forceRebuildBody: Bool = false) {
        let step = stateMachine.currentStep
        let busy = stateMachine.isBusy
        let configReady = (stateMachine.preflight?.config_ready == true)

        headerRightBtn.isEnabled = !busy
        headerRightBtn.title = configReady ? "返回工作台 →" : "先看看界面"

        renderStepPills(activeStep: step)
        let warnBottomY = renderWarningBanner()

        let bodyTopOffset: CGFloat = warnBottomY - 8
        bodyContainer.frame = NSRect(
            x: 28,
            y: 68,
            width: OnboardingViewController.cardWidth - 56,
            height: bodyTopOffset - 68
        )

        // 若正停留在第 3 步进行中（如 4.2 倒计时每秒跳动），原地刷新卡片标签与进度条，不销毁重建整个视图
        if !forceRebuildBody, lastRenderedStep == step, step == .keyCapture, !lastStep3WasInteractiveReady, step3LiveCard != nil {
            updateStep3LiveElementsOnly()
            updateFooterButtons()
            return
        }

        lastRenderedStep = step
        bodyContainer.subviews.forEach { $0.removeFromSuperview() }
        step3LiveCard = nil
        accountPopup = nil
        manualKeyField = nil

        switch step {
        case .preflight:
            buildStep1PreflightView(in: bodyContainer)
        case .permissions:
            buildStep2PermissionsView(in: bodyContainer)
        case .keyCapture:
            buildStep3KeyCaptureView(in: bodyContainer)
        case .firstSync:
            buildStep4FirstSyncView(in: bodyContainer)
        case .readyToEnter:
            buildStep5ReadyView(in: bodyContainer)
        }

        updateFooterButtons()
    }

    private func renderStepPills(activeStep: OnboardingStep) {
        stepPillsStack.subviews.forEach { $0.removeFromSuperview() }
        let steps = OnboardingStep.allCases
        let totalW = stepPillsStack.bounds.width
        let pillW: CGFloat = 148
        let gap = (totalW - CGFloat(steps.count) * pillW) / CGFloat(max(1, steps.count - 1))

        for (idx, item) in steps.enumerated() {
            let x = CGFloat(idx) * (pillW + gap)
            let pill = NSView(frame: NSRect(x: x, y: 4, width: pillW, height: 30))
            pill.wantsLayer = true
            pill.layer?.cornerRadius = 15

            let isDone = item.rawValue < activeStep.rawValue || (activeStep == .readyToEnter && item == .readyToEnter)
            let isCurrent = (item == activeStep)

            if isCurrent {
                pill.layer?.backgroundColor = OnboardingViewController.brandGreen.cgColor
            } else if isDone {
                pill.layer?.backgroundColor = NSColor(calibratedRed: 0.88, green: 0.965, blue: 0.91, alpha: 1.0).cgColor
            } else {
                pill.layer?.backgroundColor = NSColor(calibratedWhite: 0.94, alpha: 1.0).cgColor
            }

            let prefix = isDone && !isCurrent ? "✓" : "\(item.stepNumber)."
            let lbl = NSTextField(labelWithString: "\(prefix) \(item.shortTitle)")
            lbl.alignment = .center
            lbl.font = NSFont.systemFont(ofSize: 12.5, weight: isCurrent ? .bold : .medium)
            lbl.textColor = isCurrent
                ? .white
                : (isDone ? OnboardingViewController.deepGreen : NSColor(calibratedWhite: 0.42, alpha: 1.0))
            lbl.frame = NSRect(x: 6, y: 6, width: pillW - 12, height: 18)
            pill.addSubview(lbl)
            stepPillsStack.addSubview(pill)
        }
    }

    private func renderWarningBanner() -> CGFloat {
        let H = OnboardingViewController.cardHeight
        let W = OnboardingViewController.cardWidth
        if let msg = stateMachine.stepWarningMessage, !msg.isEmpty {
            let fullText = "⚠️ " + msg
            let lblW = W - 80
            let textH = fittedTextHeight(fullText, font: NSFont.systemFont(ofSize: 12.2, weight: .medium), width: lblW)
            let boxH = max(34, textH + 14)
            let boxY = H - 120 - boxH
            warningBanner.frame = NSRect(x: 28, y: boxY, width: W - 56, height: boxH)
            warningLabel.frame = NSRect(x: 12, y: 7, width: lblW, height: textH)
            warningLabel.stringValue = fullText
            warningBanner.isHidden = false
            return boxY
        } else {
            warningBanner.isHidden = true
            return H - 114
        }
    }

    // MARK: - Step 1: Environment Preflight (开箱首屏)

    private func buildStep1PreflightView(in host: NSView) {
        let W = host.bounds.width
        let H = host.bounds.height

        let title = NSTextField(labelWithString: "第一步：检查电脑与微信是否就绪")
        title.font = NSFont.systemFont(ofSize: 16.5, weight: .bold)
        title.frame = NSRect(x: 0, y: H - 26, width: W, height: 24)
        host.addSubview(title)

        let sub = NSTextField(labelWithString: "自动检查电脑版本、微信安装状态和可用空间。哪一项需要处理，直接点右边按钮就行。")
        sub.font = NSFont.systemFont(ofSize: 12.5)
        sub.textColor = NSColor(calibratedWhite: 0.36, alpha: 1.0)
        sub.frame = NSRect(x: 0, y: H - 48, width: W, height: 18)
        host.addSubview(sub)

        let scroll = NSScrollView(frame: NSRect(x: 0, y: 0, width: W, height: H - 56))
        scroll.hasVerticalScroller = true
        scroll.drawsBackground = false
        scroll.borderType = .noBorder

        let items = stateMachine.preflight?.entry_gates?.items
            ?? stateMachine.preflight?.environment?.items
            ?? fallbackEnvironmentItems()
        let doc = FlippedView()
        let contentW = W - 18
        var cursorY: CGFloat = 4

        for (index, item) in items.enumerated() {
            let row = buildCheckItemCard(
                item: item,
                width: contentW,
                actionTag: index,
                actionSelector: #selector(handleEnvItemActionClicked(_:)),
                defaultActionTitle: "打开系统设置处理 ↗"
            )
            row.frame.origin = NSPoint(x: 0, y: cursorY)
            doc.addSubview(row)
            cursorY += row.frame.height + 8
        }

        doc.frame = NSRect(x: 0, y: 0, width: contentW, height: max(cursorY + 6, scroll.bounds.height))
        scroll.documentView = doc
        host.addSubview(scroll)
    }

    private func fallbackEnvironmentItems() -> [PreflightCheckItem] {
        guard let pf = stateMachine.preflight else {
            switch stateMachine.preflightFetchState {
            case .checking:
                return [
                    PreflightCheckItem(
                        id: "loading",
                        title: "正在检查电脑与微信状态…",
                        level: "ok",
                        badge: "⏳",
                        value: "检查中",
                        summary: "如果屏幕弹出「想访问文件夹」的询问框，点一下「允许」即可。本工具只读取本地聊天记录，不会修改或上传任何数据。"
                    )
                ]
            case .timedOutOrFailed(let reason, let nextStep):
                return [
                    PreflightCheckItem(
                        id: "timeout_or_error",
                        title: "系统正在请求访问权限或环境检查超时",
                        level: "warn",
                        badge: "⚠️",
                        value: "可点击下方重试",
                        summary: reason,
                        remedy: nextStep
                    )
                ]
            case .loaded:
                return []
            }
        }
        return [
            PreflightCheckItem(
                id: "wechat_version",
                title: "微信客户端版本",
                level: pf.wechat_app.installed ? "ok" : "error",
                badge: pf.wechat_app.installed ? "✅" : "❌",
                value: pf.wechat_app.installed ? "v\(pf.wechat_app.version)" : "未安装",
                summary: pf.wechat_app.signature_detail,
                remedy: pf.wechat_app.installed ? "" : "请先安装官方 Mac 微信并登录一次账号。"
            )
        ]
    }

    // MARK: - Step 2: macOS Permissions Guide (一站式权限引导 + 自动重检)

    private func buildStep2PermissionsView(in host: NSView) {
        let W = host.bounds.width
        let H = host.bounds.height

        let title = NSTextField(labelWithString: "第二步：开启读取本地记录所需的权限")
        title.font = NSFont.systemFont(ofSize: 16.5, weight: .bold)
        title.frame = NSRect(x: 0, y: H - 26, width: W - 260, height: 24)
        host.addSubview(title)

        let autoBadge = NSTextField(labelWithString: "🔄 开启后自动变绿")
        autoBadge.font = NSFont.systemFont(ofSize: 11.8, weight: .semibold)
        autoBadge.alignment = .right
        autoBadge.textColor = OnboardingViewController.deepGreen
        autoBadge.frame = NSRect(x: W - 250, y: H - 24, width: 250, height: 20)
        host.addSubview(autoBadge)

        let sub = NSTextField(labelWithString: "点右边按钮去系统设置打开开关，回到本窗口就会自动识别通过。只读取本地记录，绝不改动或上传。")
        sub.font = NSFont.systemFont(ofSize: 12.5)
        sub.textColor = NSColor(calibratedWhite: 0.36, alpha: 1.0)
        sub.frame = NSRect(x: 0, y: H - 48, width: W, height: 18)
        host.addSubview(sub)

        let scroll = NSScrollView(frame: NSRect(x: 0, y: 38, width: W, height: H - 92))
        scroll.hasVerticalScroller = true
        scroll.drawsBackground = false
        scroll.borderType = .noBorder

        let permItems = stateMachine.preflight?.permissions?.items ?? []
        let doc = FlippedView()
        let contentW = W - 18
        var cursorY: CGFloat = 4

        for (index, item) in permItems.enumerated() {
            let extraBtnTitle: String? = (item.id == "developer_tools" && item.lldb_ready == true && item.devtools_enabled == false)
                ? "一键验证开启"
                : nil
            let card = buildCheckItemCard(
                item: item,
                width: contentW,
                actionTag: index,
                actionSelector: #selector(handlePermItemActionClicked(_:)),
                defaultActionTitle: item.button_label ?? "打开系统设置对应页",
                alwaysShowActionButton: true,
                secondaryButtonTitle: extraBtnTitle,
                secondarySelector: #selector(handleEnableDevToolsClicked)
            )
            card.frame.origin = NSPoint(x: 0, y: cursorY)
            doc.addSubview(card)
            cursorY += card.frame.height + 10
        }

        doc.frame = NSRect(x: 0, y: 0, width: contentW, height: max(cursorY + 6, scroll.bounds.height))
        scroll.documentView = doc
        host.addSubview(scroll)

        let omittedNote = stateMachine.preflight?.permissions?.omitted_note
            ?? "安心说明：本工具不模拟鼠标键盘、不操控其他软件，因此不需要「辅助功能」或「自动化」权限。"
        let footBox = NSView(frame: NSRect(x: 0, y: 0, width: W, height: 32))
        footBox.wantsLayer = true
        footBox.layer?.cornerRadius = 7
        footBox.layer?.backgroundColor = NSColor(calibratedRed: 0.95, green: 0.975, blue: 0.96, alpha: 1.0).cgColor
        let footLbl = NSTextField(labelWithString: "💡 " + omittedNote)
        footLbl.font = NSFont.systemFont(ofSize: 12)
        footLbl.textColor = NSColor(calibratedWhite: 0.30, alpha: 1.0)
        footLbl.frame = NSRect(x: 12, y: 7, width: W - 24, height: 18)
        footBox.addSubview(footLbl)
        host.addSubview(footBox)
    }

    // MARK: - Shared Check Card Builder

    private func fittedTextHeight(_ text: String, font: NSFont, width: CGFloat) -> CGFloat {
        let field = NSTextField(wrappingLabelWithString: text)
        field.font = font
        field.preferredMaxLayoutWidth = width
        let h = field.cell?.cellSize(forBounds: NSRect(x: 0, y: 0, width: width, height: 10_000)).height ?? 18
        return ceil(h)
    }

    private func buildCheckItemCard(
        item: PreflightCheckItem,
        width: CGFloat,
        actionTag: Int,
        actionSelector: Selector,
        defaultActionTitle: String,
        alwaysShowActionButton: Bool = false,
        secondaryButtonTitle: String? = nil,
        secondarySelector: Selector? = nil
    ) -> NSView {
        let hasActionId = !(item.action_id ?? "").isEmpty
        let hasUrl = hasActionId || !(item.settings_url ?? "").isEmpty || item.id == "developer_tools"
        let showActionBtn = hasUrl && (alwaysShowActionButton || item.level != "ok" || hasActionId)
        let btnAreaWidth: CGFloat = showActionBtn ? (secondaryButtonTitle != nil ? 300 : 196) : 0
        let textW = width - 48 - btnAreaWidth

        let sumFont = NSFont.systemFont(ofSize: 12.4)
        let remFont = NSFont.systemFont(ofSize: 12.0, weight: .medium)
        let sumH = fittedTextHeight(item.summary, font: sumFont, width: textW)
        let hasRemedy = !item.remedy.isEmpty
        let remText = hasRemedy ? "👉 怎么办：\(item.remedy)" : ""
        let remH = hasRemedy ? fittedTextHeight(remText, font: remFont, width: width - 56) : 0

        let totalH: CGFloat = 34 + sumH + (hasRemedy ? (remH + 16) : 0) + 12
        let card = FlippedView(frame: NSRect(x: 0, y: 0, width: width, height: totalH))
        card.wantsLayer = true
        card.layer?.cornerRadius = 9
        card.layer?.borderWidth = 1

        switch item.level {
        case "error":
            card.layer?.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.96, blue: 0.96, alpha: 1.0).cgColor
            card.layer?.borderColor = NSColor.systemRed.withAlphaComponent(0.55).cgColor
        case "warn":
            card.layer?.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.985, blue: 0.94, alpha: 1.0).cgColor
            card.layer?.borderColor = NSColor.systemOrange.withAlphaComponent(0.55).cgColor
        default:
            card.layer?.backgroundColor = NSColor.white.cgColor
            card.layer?.borderColor = NSColor(calibratedWhite: 0.88, alpha: 1.0).cgColor
        }

        let badgeLbl = NSTextField(labelWithString: item.badge)
        badgeLbl.font = NSFont.systemFont(ofSize: 15)
        badgeLbl.frame = NSRect(x: 12, y: 10, width: 24, height: 22)
        card.addSubview(badgeLbl)

        var titleStr = item.title
        if let req = item.required {
            titleStr += req ? "（必选）" : "（按需）"
        }
        let titleLbl = NSTextField(labelWithString: titleStr)
        titleLbl.font = NSFont.systemFont(ofSize: 13.5, weight: .bold)
        titleLbl.textColor = NSColor(calibratedWhite: 0.12, alpha: 1.0)
        titleLbl.frame = NSRect(x: 38, y: 10, width: max(180, textW - 140), height: 20)
        card.addSubview(titleLbl)

        if let val = item.value, !val.isEmpty, !showActionBtn {
            let valLbl = NSTextField(labelWithString: val)
            valLbl.font = NSFont.systemFont(ofSize: 11.8, weight: .medium)
            valLbl.alignment = .right
            valLbl.textColor = NSColor(calibratedWhite: 0.42, alpha: 1.0)
            valLbl.frame = NSRect(x: width - 250, y: 11, width: 236, height: 18)
            card.addSubview(valLbl)
        }

        if showActionBtn {
            let btnTitle = item.button_label ?? defaultActionTitle
            let btn = NSButton(title: btnTitle, target: self, action: actionSelector)
            btn.tag = actionTag
            btn.bezelStyle = .rounded
            btn.font = NSFont.systemFont(ofSize: 12, weight: item.level == "ok" ? .regular : .semibold)
            if item.level != "ok", #available(macOS 11.0, *) {
                btn.bezelColor = OnboardingViewController.brandGreen
            }
            btn.frame = NSRect(x: width - 190, y: 8, width: 178, height: 28)
            card.addSubview(btn)

            if let secTitle = secondaryButtonTitle, let secSel = secondarySelector {
                let secBtn = NSButton(title: secTitle, target: self, action: secSel)
                secBtn.bezelStyle = .rounded
                secBtn.font = NSFont.systemFont(ofSize: 12, weight: .medium)
                secBtn.frame = NSRect(x: width - 304, y: 8, width: 108, height: 28)
                card.addSubview(secBtn)
            }
        }

        let sumLbl = NSTextField(wrappingLabelWithString: item.summary)
        sumLbl.font = sumFont
        sumLbl.textColor = NSColor(calibratedWhite: 0.22, alpha: 1.0)
        sumLbl.frame = NSRect(x: 38, y: 33, width: textW, height: sumH)
        card.addSubview(sumLbl)

        if hasRemedy {
            let remBox = FlippedView(frame: NSRect(x: 38, y: 38 + sumH, width: width - 52, height: remH + 10))
            remBox.wantsLayer = true
            remBox.layer?.cornerRadius = 6
            remBox.layer?.backgroundColor = NSColor(calibratedWhite: 0.96, alpha: 1.0).cgColor

            let remLbl = NSTextField(wrappingLabelWithString: remText)
            remLbl.font = remFont
            remLbl.textColor = item.level == "error"
                ? NSColor(calibratedRed: 0.68, green: 0.12, blue: 0.12, alpha: 1.0)
                : NSColor(calibratedRed: 0.55, green: 0.28, blue: 0.0, alpha: 1.0)
            remLbl.frame = NSRect(x: 8, y: 5, width: width - 68, height: remH)
            remBox.addSubview(remLbl)
            card.addSubview(remBox)
        }

        return card
    }

    // MARK: - Step 3: Key Capture (B 主线优先 · 4.2 进入微信倒计时确认页 · 失败才露 A 兜底)

    private func buildStep3KeyCaptureView(in host: NSView) {
        let W = host.bounds.width
        let H = host.bounds.height
        let stage = stateMachine.keyMachine.stage

        let title = NSTextField(labelWithString: "第三步：连接你的电脑微信")
        title.font = NSFont.systemFont(ofSize: 16.5, weight: .bold)
        title.frame = NSRect(x: 0, y: H - 26, width: W, height: 24)
        host.addSubview(title)

        let sub = NSTextField(labelWithString: "只需连接一次，以后打开软件会自动同步新消息。只读取你自己电脑上的聊天记录，不会修改或上传任何数据。")
        sub.font = NSFont.systemFont(ofSize: 12.5)
        sub.textColor = NSColor(calibratedWhite: 0.36, alpha: 1.0)
        sub.frame = NSRect(x: 0, y: H - 48, width: W, height: 18)
        host.addSubview(sub)

        // Account selector row (头像 + 昵称 + 微信号 alias，不展示内部账号目录名)
        let acctBar = NSView(frame: NSRect(x: 0, y: H - 94, width: W, height: 40))
        acctBar.wantsLayer = true
        acctBar.layer?.cornerRadius = 8
        acctBar.layer?.backgroundColor = NSColor(calibratedWhite: 0.965, alpha: 1.0).cgColor

        let acctTitle = NSTextField(labelWithString: "选择你的微信号：")
        acctTitle.font = NSFont.systemFont(ofSize: 12.5, weight: .medium)
        acctTitle.frame = NSRect(x: 12, y: 10, width: 118, height: 20)
        acctBar.addSubview(acctTitle)

        let popup = NSPopUpButton(frame: NSRect(x: 130, y: 6, width: W - 144, height: 28), pullsDown: false)
        popup.font = NSFont.systemFont(ofSize: 13)
        popup.target = self
        popup.action = #selector(handleAccountSelectionChanged)
        let accounts = stateMachine.preflight?.accounts ?? []
        if accounts.isEmpty {
            if stateMachine.preflight?.permissions?.full_disk_access_granted == false {
                popup.addItem(withTitle: "⚠️ 请先点左下方「← 上一步」开启完全磁盘访问权限")
            } else {
                popup.addItem(withTitle: "暂未发现微信记录（请先在电脑微信扫码登录一次）")
            }
        } else {
            for (idx, acct) in accounts.enumerated() {
                let fallbackTitle: String = {
                    let nick = (acct.nickname ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    let al = (acct.alias ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    let disp = (acct.display_name ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    let baseTitle: String
                    if !nick.isEmpty {
                        baseTitle = nick
                    } else if !disp.isEmpty {
                        baseTitle = disp
                    } else {
                        let dateOnly = acct.latestActive.components(separatedBy: " ").first ?? "-"
                        baseTitle = "账号\(idx + 1)（最近活跃 \(dateOnly)）"
                    }
                    if !al.isEmpty && al != acct.myWxid {
                        return "\(baseTitle)  ·  微信号：\(al)"
                    }
                    return baseTitle
                }()

                popup.addItem(withTitle: "\(fallbackTitle)（最近活跃 \(acct.latestActive.components(separatedBy: " ").first ?? "-")）")
                if let menuItem = popup.lastItem {
                    menuItem.representedObject = acct.myWxid
                    menuItem.image = Self.makeCircularAvatarImage(avatarURL: acct.avatar_url, title: fallbackTitle, size: 22)
                    let attr = NSMutableAttributedString(
                        string: fallbackTitle,
                        attributes: [
                            .font: NSFont.systemFont(ofSize: 13, weight: .semibold),
                            .foregroundColor: NSColor.labelColor
                        ]
                    )
                    if acct.isAlreadyConnected {
                        attr.append(NSAttributedString(
                            string: "   已连接 ✓",
                            attributes: [
                                .font: NSFont.systemFont(ofSize: 12, weight: .bold),
                                .foregroundColor: OnboardingViewController.deepGreen
                            ]
                        ))
                    } else {
                        let dateOnly = acct.latestActive.components(separatedBy: " ").first ?? ""
                        if !dateOnly.isEmpty && !fallbackTitle.contains(dateOnly) {
                            attr.append(NSAttributedString(
                                string: "   （最近登录 \(dateOnly)）",
                                attributes: [
                                    .font: NSFont.systemFont(ofSize: 11, weight: .regular),
                                    .foregroundColor: NSColor.secondaryLabelColor
                                ]
                            ))
                        }
                    }
                    menuItem.attributedTitle = attr
                }
            }
            if let rec = stateMachine.preflight?.recommended_wxid,
               let idx = accounts.firstIndex(where: { $0.myWxid == rec }) {
                popup.selectItem(at: idx)
            }
        }
        popup.isEnabled = !stage.isBusy
        acctBar.addSubview(popup)
        self.accountPopup = popup
        host.addSubview(acctBar)

        // Central Stage Card
        let cardH: CGFloat = H - 178
        let liveCard = NSView(frame: NSRect(x: 0, y: 74, width: W, height: cardH))
        liveCard.wantsLayer = true
        liveCard.layer?.cornerRadius = 12
        liveCard.layer?.borderWidth = 1.5

        let spinner = NSProgressIndicator(frame: NSRect(x: 22, y: cardH - 46, width: 22, height: 22))
        spinner.style = .spinning
        spinner.controlSize = .regular
        spinner.isDisplayedWhenStopped = false
        liveCard.addSubview(spinner)
        self.step3Spinner = spinner

        let head = NSTextField(wrappingLabelWithString: "")
        head.font = NSFont.systemFont(ofSize: 17.5, weight: .bold)
        head.frame = NSRect(x: 22, y: cardH - 52, width: W - 210, height: 32)
        liveCard.addSubview(head)
        self.step3LiveHeadline = head

        let cdBadge = NSTextField(labelWithString: "")
        cdBadge.font = NSFont.monospacedDigitSystemFont(ofSize: 19, weight: .bold)
        cdBadge.alignment = .right
        cdBadge.frame = NSRect(x: W - 186, y: cardH - 50, width: 164, height: 30)
        liveCard.addSubview(cdBadge)
        self.step3LiveCountdown = cdBadge

        let bar = NSProgressIndicator(frame: NSRect(x: 22, y: cardH - 72, width: W - 44, height: 14))
        bar.style = .bar
        bar.isIndeterminate = false
        bar.isHidden = true
        liveCard.addSubview(bar)
        self.step3LiveProgress = bar

        let body = NSTextField(wrappingLabelWithString: "")
        body.font = NSFont.systemFont(ofSize: 13.5)
        body.frame = NSRect(x: 22, y: 42, width: W - 44, height: cardH - 124)
        liveCard.addSubview(body)
        self.step3LiveBody = body

        let frontBtn = NSButton(title: "👀 没看到微信窗口？点此拉到最前", target: self, action: #selector(handleBringShadowFrontClicked))
        frontBtn.bezelStyle = .rounded
        frontBtn.font = NSFont.systemFont(ofSize: 12, weight: .semibold)
        frontBtn.frame = NSRect(x: 22, y: 10, width: 228, height: 28)
        frontBtn.isHidden = true
        liveCard.addSubview(frontBtn)
        self.step3BringFrontBtn = frontBtn

        host.addSubview(liveCard)
        self.step3LiveCard = liveCard

        // Optional compact manual key bar at bottom
        let manualBar = NSView(frame: NSRect(x: 0, y: 4, width: W, height: 58))
        manualBar.wantsLayer = true
        manualBar.layer?.cornerRadius = 9
        manualBar.layer?.borderWidth = 1
        manualBar.layer?.borderColor = NSColor(calibratedWhite: 0.88, alpha: 1.0).cgColor
        manualBar.layer?.backgroundColor = NSColor(calibratedWhite: 0.985, alpha: 1.0).cgColor

        let mTitle = NSTextField(labelWithString: "可选：如果你之前备份过 64 位连接码，也可直接粘贴连接：")
        mTitle.font = NSFont.systemFont(ofSize: 11.5)
        mTitle.textColor = NSColor(calibratedWhite: 0.40, alpha: 1.0)
        mTitle.frame = NSRect(x: 12, y: 34, width: W - 24, height: 16)
        manualBar.addSubview(mTitle)

        let keyField = NSSecureTextField(frame: NSRect(x: 12, y: 6, width: W - 188, height: 25))
        keyField.placeholderString = "在此粘贴 64 位连接码（全程自动隐藏不显示）"
        keyField.font = NSFont.monospacedSystemFont(ofSize: 12, weight: .regular)
        keyField.isEnabled = !stage.isBusy
        manualBar.addSubview(keyField)
        self.manualKeyField = keyField

        let mBtn = NSButton(title: "使用连接码连接", target: self, action: #selector(handleManualKeySaveClicked))
        mBtn.bezelStyle = .rounded
        mBtn.font = NSFont.systemFont(ofSize: 12, weight: .medium)
        mBtn.isEnabled = !stage.isBusy
        mBtn.frame = NSRect(x: W - 166, y: 5, width: 154, height: 27)
        manualBar.addSubview(mBtn)
        host.addSubview(manualBar)

        if case .ready = stage {
            lastStep3WasInteractiveReady = true
        } else {
            lastStep3WasInteractiveReady = false
        }
        updateStep3LiveElementsOnly()
    }

    private func updateStep3LiveElementsOnly() {
        guard let card = step3LiveCard,
              let head = step3LiveHeadline,
              let cd = step3LiveCountdown,
              let bar = step3LiveProgress,
              let body = step3LiveBody,
              let spinner = step3Spinner else { return }

        let km = stateMachine.keyMachine
        let stage = km.stage
        let pf = stateMachine.preflight
        let bAvailable = pf?.environment?.mainline_b_available
            ?? KeyWizardStrategy.isMainlineBAvailable(preflight: pf, chip: stateMachine.chip)
        let is42Version = (pf?.wechat_app.is_4_2_plus == true) || (KeyWizardStrategy.recommendedWxkeyMode(for: pf) == .wxkey42)

        accountPopup?.isEnabled = !stage.isBusy
        manualKeyField?.isEnabled = !stage.isBusy
        step3BringFrontBtn?.isHidden = true

        // 4.15 前 20 秒自动连接观察窗：主动拉起窗口到最前 + 大字提示看最前面微信窗口 + 保留实时倒计时
        if km.isAutoEntering415Shadow, case .waitingRelogin(let rem, let total, _) = stage {
            spinner.startAnimation(nil)
            head.frame.origin.x = 52
            bar.isHidden = false
            bar.maxValue = Double(max(1, total))
            bar.doubleValue = Double(rem)
            step3BringFrontBtn?.isHidden = false

            cd.font = NSFont.monospacedDigitSystemFont(ofSize: 19, weight: .bold)
            cd.stringValue = "⏱ \(KeyWizardStateMachine.formatCountdown(rem))"
            cd.textColor = .systemBlue
            card.layer?.backgroundColor = NSColor(calibratedRed: 0.94, green: 0.975, blue: 1.0, alpha: 1.0).cgColor
            card.layer?.borderColor = NSColor.systemBlue.withAlphaComponent(0.55).cgColor
            head.textColor = NSColor(calibratedRed: 0.06, green: 0.32, blue: 0.70, alpha: 1.0)
            head.stringValue = "👀 请看屏幕最前面的微信窗口（正在自动连接…）"
            body.textColor = NSColor(calibratedWhite: 0.16, alpha: 1.0)
            body.stringValue =
                "1. 如果微信窗口自动进入聊天界面，等几秒就会自动完成，无需点击；\n\n" +
                "2. 如果停在登录页（有绿色「进入微信」按钮），现在直接点一下「进入微信」即可（若头像不是当前微信号，先点下方「切换账号」）；\n\n" +
                "3. 放心：本工具只读取你自己电脑上的聊天记录，不会修改、上传或删除任何数据。"
            if km.shadowActivationMissed {
                body.stringValue = "⌘ 没看到新的微信窗口？它可能在别的窗口后面：按住 ⌘ 再按 Tab，选第二个「微信」图标；或点下方按钮把它拉到最前。\n\n" + body.stringValue
            }
            return
        }

        // 4.2+ 或满 20 秒仍未自动完成：醒目大字提示点「进入微信」+ 保留实时倒计时 + 置顶按钮
        if km.shouldShow42EnterWeChatPrompt, case .waitingRelogin(let rem, let total, _) = stage {
            spinner.stopAnimation(nil)
            head.frame.origin.x = 22
            bar.isHidden = false
            bar.maxValue = Double(max(1, total))
            bar.doubleValue = Double(rem)
            step3BringFrontBtn?.isHidden = false

            cd.font = NSFont.monospacedDigitSystemFont(ofSize: 20, weight: .bold)
            cd.stringValue = "⏱ \(KeyWizardStateMachine.formatCountdown(rem))"
            cd.textColor = rem <= 30 ? .systemRed : OnboardingViewController.deepGreen

            card.layer?.backgroundColor = NSColor(calibratedRed: 0.91, green: 0.985, blue: 0.935, alpha: 1.0).cgColor
            card.layer?.borderColor = OnboardingViewController.brandGreen.cgColor
            head.textColor = OnboardingViewController.deepGreen
            if km.is415ShadowMode && km.has415AutoOpenTimedOut {
                head.stringValue = "👉 请看屏幕最前面那个微信窗口，点一下「进入微信」"
            } else {
                head.stringValue = "👀 请看屏幕最前面那个微信窗口，点一下「进入微信」"
            }
            body.textColor = NSColor(calibratedWhite: 0.12, alpha: 1.0)
            body.stringValue =
                "1. 找到屏幕最前面的微信窗口（没看到可点下方按钮拉到最前），直接点一下里面的绿色按钮「进入微信」；\n\n" +
                "2. 如果头像不对，先点窗口下方「切换账号」选对微信号；若手机微信弹出确认提示，在手机上点一下「确认登录」；\n\n" +
                "3. 点完就不用管了，连上后会自动进入下一步。我们只读取本地聊天记录，不会动你的任何数据。"
            if km.shadowActivationMissed {
                body.stringValue = "⌘ 没看到新的微信窗口？它可能在别的窗口后面：按住 ⌘ 再按 Tab，选第二个「微信」图标；或点下方按钮把它拉到最前。\n\n" + body.stringValue
            }
            return
        }

        switch stage {
        case .ready:
            spinner.stopAnimation(nil)
            head.frame.origin.x = 22
            bar.isHidden = true
            cd.stringValue = ""
            card.layer?.backgroundColor = NSColor(calibratedRed: 0.965, green: 0.988, blue: 0.972, alpha: 1.0).cgColor
            card.layer?.borderColor = OnboardingViewController.brandGreen.withAlphaComponent(0.50).cgColor
            head.textColor = NSColor(calibratedWhite: 0.1, alpha: 1.0)
            body.textColor = NSColor(calibratedWhite: 0.18, alpha: 1.0)

            if isSelectedAccountAlreadyConnected() {
                let humanTitle = selectedAccountHumanTitle()
                head.textColor = OnboardingViewController.deepGreen
                head.stringValue = "已连接 ✓：\(humanTitle)"
                body.stringValue =
                    "• 这个微信号已经连接好了，不用再操作微信。\n\n" +
                    "• 直接点右下角绿色按钮「✨ 进入工作台」即可查看聊天记录。\n\n" +
                    "• 本工具只读取你自己电脑上的记录，不会修改、上传或删除任何数据。"
            } else if let info = pf, info.external_cache_available {
                head.stringValue = "⚡ 检测到这台电脑已有连接记录，可一键完成"
                body.stringValue =
                    "• 直接点击右下角绿色按钮即可一键完成连接并整理聊天记录，无需重新打开微信窗口。\n\n" +
                    "• 只读取你自己电脑上的记录，不会修改、上传或删除任何数据。"
            } else if bAvailable {
                head.stringValue = "准备好了，点右下角按钮开始连接"
                let stepHint = is42Version
                    ? "1. 点右下角「开始连接微信」后，屏幕上会弹出一个微信登录窗口，你在里面点一下绿色「进入微信」按钮就完成了。"
                    : "1. 点右下角「开始连接微信」后，屏幕上会弹出一个微信窗口并自动完成连接（若停在登录页，点一下「进入微信」即可）。"
                let runningNote = (pf?.wechat_running == true)
                    ? "\n\n2. 连接那十几秒会先把正在开的微信暂时关一下，完成后会自动恢复。"
                    : "\n\n2. 只需连接这一次，以后每次打开软件都会自动更新最新消息。"
                body.stringValue =
                    stepHint + runningNote +
                    "\n\n3. 安心保障：我们只是一个帮你在本地查看整理的工具，肯定不会修改、上传或删除你的任何微信数据。"
            } else {
                let sipOff = (pf?.sip.sip_disabled == true)
                if sipOff {
                    head.stringValue = "准备好了，点右下角按钮开始连接"
                    body.stringValue =
                        "1. 点右下角按钮，按系统弹窗提示验证一次开机密码即可完成连接。\n\n" +
                        "2. 只读取你自己电脑上的聊天记录，不会修改、上传或删除任何数据。"
                } else {
                    head.stringValue = "建议先更新微信，或查看备用连接步骤"
                    body.stringValue =
                        "• 如果你用的是 Apple 芯片电脑：先把电脑微信更新到最新版，再点「重新检测」，就能直接一键连接。\n\n" +
                        "• 如果你用的是 Intel 芯片电脑或暂不更新微信：请点下方「查看备用连接步骤」照着图文提示操作。"
                }
            }

        case .authorizing:
            spinner.startAnimation(nil)
            head.frame.origin.x = 52
            bar.isHidden = true
            cd.font = NSFont.systemFont(ofSize: 13.5, weight: .semibold)
            cd.stringValue = "等待确认…"
            cd.textColor = .systemBlue
            card.layer?.backgroundColor = NSColor(calibratedRed: 0.94, green: 0.975, blue: 1.0, alpha: 1.0).cgColor
            card.layer?.borderColor = NSColor.systemBlue.withAlphaComponent(0.45).cgColor
            head.textColor = NSColor(calibratedRed: 0.08, green: 0.35, blue: 0.72, alpha: 1.0)
            head.stringValue = "请在弹出的苹果系统窗口中按指纹或输入开机密码"
            body.stringValue =
                "• 验证通过后立即继续。\n\n" +
                "• 这是苹果系统自带的确认框，本软件绝不接触、也不保存你的开机密码。"

        case .preparingShadowWxkey(let msg), .preparingBundle42(let msg):
            spinner.startAnimation(nil)
            head.frame.origin.x = 52
            bar.isHidden = true
            cd.font = NSFont.systemFont(ofSize: 13.5, weight: .semibold)
            cd.stringValue = "正在准备…"
            cd.textColor = .systemBlue
            card.layer?.backgroundColor = NSColor(calibratedRed: 0.94, green: 0.975, blue: 1.0, alpha: 1.0).cgColor
            card.layer?.borderColor = NSColor.systemBlue.withAlphaComponent(0.45).cgColor
            head.textColor = NSColor(calibratedRed: 0.08, green: 0.35, blue: 0.72, alpha: 1.0)
            let km = stateMachine.keyMachine
            if km.isPreparingSlow() {
                head.stringValue = "临时微信窗口准备得比平时慢（已等 \(km.preparingElapsedSeconds()) 秒）…"
                body.stringValue =
                    "\(HumanFriendlyError.sanitizeCopy(msg))\n\n" +
                    "• 你的微信被暂时关掉了，这一步结束后会自动重新打开，不用自己去开。\n" +
                    "• 最长约 2 分钟，超时会自动停下并告诉你原因，请先别关本软件。"
            } else {
                head.stringValue = "正在打开微信确认窗口（约 5～10 秒）…"
                body.stringValue =
                    "\(HumanFriendlyError.sanitizeCopy(msg))\n\n" +
                    "• 只读取你自己电脑上的聊天记录，不会修改、上传或删除任何数据。"
            }

        case .waitingRelogin(let rem, let total, _):
            spinner.stopAnimation(nil)
            head.frame.origin.x = 22
            bar.isHidden = false
            bar.maxValue = Double(max(1, total))
            bar.doubleValue = Double(rem)
            cd.font = NSFont.monospacedDigitSystemFont(ofSize: 19, weight: .bold)
            cd.stringValue = "⏱ \(KeyWizardStateMachine.formatCountdown(rem))"
            cd.textColor = rem <= 30 ? .systemRed : OnboardingViewController.deepGreen
            card.layer?.backgroundColor = NSColor(calibratedRed: 0.92, green: 0.985, blue: 0.94, alpha: 1.0).cgColor
            card.layer?.borderColor = OnboardingViewController.brandGreen.cgColor
            head.textColor = OnboardingViewController.deepGreen
            head.stringValue = "请到电脑微信「退出登录 → 重新登录一次」"
            body.stringValue =
                "1. 切到电脑微信窗口，点左下角「≡ 设置 → 退出登录」（若已在登录页可跳过）；\n\n" +
                "2. 点击「进入微信」并在手机上确认登录；\n\n" +
                "3. 登录完成后会自动进入下一步整理记录。"

        case .cleaningShadowWxkey, .restoringSignature42:
            spinner.startAnimation(nil)
            head.frame.origin.x = 52
            bar.isHidden = true
            cd.font = NSFont.systemFont(ofSize: 13.5, weight: .semibold)
            cd.stringValue = "即将完成…"
            cd.textColor = OnboardingViewController.deepGreen
            card.layer?.backgroundColor = NSColor(calibratedRed: 0.93, green: 0.985, blue: 0.95, alpha: 1.0).cgColor
            card.layer?.borderColor = OnboardingViewController.brandGreen.withAlphaComponent(0.75).cgColor
            head.textColor = OnboardingViewController.deepGreen
            head.stringValue = "已连接成功！正在收尾并进入下一步…"
            body.stringValue = "你的微信和聊天记录完好未动，马上开始整理显示。"

        case .scanningLegacy:
            spinner.startAnimation(nil)
            head.frame.origin.x = 52
            bar.isHidden = true
            cd.stringValue = "连接中…"
            card.layer?.backgroundColor = NSColor(calibratedRed: 0.94, green: 0.975, blue: 1.0, alpha: 1.0).cgColor
            card.layer?.borderColor = NSColor.systemBlue.withAlphaComponent(0.45).cgColor
            head.stringValue = "正在连接你的电脑微信…"
            body.stringValue = "预计 5～15 秒完成，连接成功后会自动进入下一步。"

        case .syncing(let msg):
            spinner.startAnimation(nil)
            head.frame.origin.x = 52
            bar.isHidden = true
            cd.stringValue = "保存中…"
            cd.textColor = OnboardingViewController.deepGreen
            card.layer?.backgroundColor = NSColor(calibratedRed: 0.93, green: 0.985, blue: 0.95, alpha: 1.0).cgColor
            card.layer?.borderColor = OnboardingViewController.brandGreen.withAlphaComponent(0.8).cgColor
            head.textColor = OnboardingViewController.deepGreen
            head.stringValue = "正在保存连接状态…"
            body.stringValue = HumanFriendlyError.sanitizeCopy(msg)

        case .succeeded:
            spinner.stopAnimation(nil)
            head.frame.origin.x = 22
            bar.isHidden = true
            cd.stringValue = "已连接"
            cd.textColor = OnboardingViewController.deepGreen
            card.layer?.backgroundColor = NSColor(calibratedRed: 0.91, green: 0.985, blue: 0.935, alpha: 1.0).cgColor
            card.layer?.borderColor = OnboardingViewController.brandGreen.cgColor
            head.textColor = OnboardingViewController.deepGreen
            head.stringValue = "✅ 微信号「\(selectedAccountHumanTitle())」已连接成功！"
            body.stringValue = "点右下角「下一步：整理聊天记录 →」即可开始查看。"

        case .timedOut(let msg):
            spinner.stopAnimation(nil)
            head.frame.origin.x = 22
            bar.isHidden = true
            cd.font = NSFont.systemFont(ofSize: 13.5, weight: .bold)
            cd.stringValue = "等待超时"
            cd.textColor = .systemOrange
            let friendly = HumanFriendlyError.explain(errorCode: "CAPTURE_TIMEOUT", rawMessage: msg)
            card.layer?.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.975, blue: 0.92, alpha: 1.0).cgColor
            card.layer?.borderColor = NSColor.systemOrange.withAlphaComponent(0.75).cgColor
            head.textColor = NSColor(calibratedRed: 0.72, green: 0.34, blue: 0.0, alpha: 1.0)
            head.stringValue = "⏱ " + friendly.headline
            body.stringValue = friendly.formattedBody

        case .failed(let msg, _):
            spinner.stopAnimation(nil)
            head.frame.origin.x = 22
            bar.isHidden = true
            cd.font = NSFont.systemFont(ofSize: 13.5, weight: .bold)
            cd.stringValue = "需要处理"
            cd.textColor = .systemRed
            let friendly = HumanFriendlyError.explain(errorCode: nil, rawMessage: msg)
            card.layer?.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.955, blue: 0.955, alpha: 1.0).cgColor
            card.layer?.borderColor = NSColor.systemRed.withAlphaComponent(0.6).cgColor
            head.textColor = NSColor(calibratedRed: 0.72, green: 0.12, blue: 0.12, alpha: 1.0)
            head.stringValue = "⚠️ " + friendly.headline
            body.stringValue = friendly.formattedBody
        }
    }

    // MARK: - Step 4: First Sync (首次同步)

    private func buildStep4FirstSyncView(in host: NSView) {
        let W = host.bounds.width
        let H = host.bounds.height

        let title = NSTextField(labelWithString: "第四步：整理这台电脑上的聊天记录")
        title.font = NSFont.systemFont(ofSize: 16.5, weight: .bold)
        title.frame = NSRect(x: 0, y: H - 26, width: W, height: 24)
        host.addSubview(title)

        let sub = NSTextField(labelWithString: "只读取你电脑里已有的聊天记录，不会修改、上传或删除你的任何微信数据。")
        sub.font = NSFont.systemFont(ofSize: 12.5)
        sub.textColor = NSColor(calibratedWhite: 0.36, alpha: 1.0)
        sub.frame = NSRect(x: 0, y: H - 48, width: W, height: 18)
        host.addSubview(sub)

        let box = NSView(frame: NSRect(x: 0, y: 24, width: W, height: H - 86))
        box.wantsLayer = true
        box.layer?.cornerRadius = 12
        box.layer?.borderWidth = 1.5

        switch stateMachine.syncStage {
        case .idle, .running:
            let msg: String = {
                if case .running(let m) = stateMachine.syncStage { return HumanFriendlyError.sanitizeCopy(m) }
                return "正在整理你的会话、联系人与消息记录…"
            }()
            box.layer?.backgroundColor = NSColor(calibratedRed: 0.94, green: 0.98, blue: 0.955, alpha: 1.0).cgColor
            box.layer?.borderColor = OnboardingViewController.brandGreen.withAlphaComponent(0.6).cgColor

            let sp = NSProgressIndicator(frame: NSRect(x: 26, y: box.bounds.height - 56, width: 24, height: 24))
            sp.style = .spinning
            sp.startAnimation(nil)
            box.addSubview(sp)

            let hd = NSTextField(labelWithString: "正在整理会话、联系人、聊天记录与朋友圈…")
            hd.font = NSFont.systemFont(ofSize: 17, weight: .bold)
            hd.textColor = OnboardingViewController.deepGreen
            hd.frame = NSRect(x: 60, y: box.bounds.height - 56, width: W - 84, height: 26)
            box.addSubview(hd)

            let bar = NSProgressIndicator(frame: NSRect(x: 26, y: box.bounds.height - 86, width: W - 52, height: 14))
            bar.style = .bar
            bar.isIndeterminate = true
            bar.startAnimation(nil)
            box.addSubview(bar)

            let bd = NSTextField(wrappingLabelWithString:
                "\(msg)\n\n" +
                "• 第一次整理大约需要十几秒到两分钟（聊天越多稍微久一点），请不要关闭窗口。\n" +
                "• 整理完成后以后每次打开软件都会自动更新最新消息。"
            )
            bd.font = NSFont.systemFont(ofSize: 13.5)
            bd.textColor = NSColor(calibratedWhite: 0.2, alpha: 1.0)
            bd.frame = NSRect(x: 26, y: 24, width: W - 52, height: box.bounds.height - 124)
            box.addSubview(bd)

        case .failed(let friendly):
            box.layer?.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.955, blue: 0.955, alpha: 1.0).cgColor
            box.layer?.borderColor = NSColor.systemRed.withAlphaComponent(0.6).cgColor

            let hd = NSTextField(labelWithString: "⚠️ 整理记录暂时没有完成：\(friendly.headline)")
            hd.font = NSFont.systemFont(ofSize: 17, weight: .bold)
            hd.textColor = NSColor(calibratedRed: 0.72, green: 0.12, blue: 0.12, alpha: 1.0)
            hd.frame = NSRect(x: 26, y: box.bounds.height - 56, width: W - 52, height: 26)
            box.addSubview(hd)

            let bd = NSTextField(wrappingLabelWithString:
                "\(friendly.formattedBody)\n\n" +
                "微信号已经连好了，不用再去微信点登录，直接点右下角「重试同步」即可。"
            )
            bd.font = NSFont.systemFont(ofSize: 13.5)
            bd.textColor = NSColor(calibratedWhite: 0.18, alpha: 1.0)
            bd.frame = NSRect(x: 26, y: 24, width: W - 52, height: box.bounds.height - 96)
            box.addSubview(bd)

        case .succeeded(let cnt, _):
            box.layer?.backgroundColor = NSColor(calibratedRed: 0.91, green: 0.985, blue: 0.935, alpha: 1.0).cgColor
            box.layer?.borderColor = OnboardingViewController.brandGreen.cgColor
            let hd = NSTextField(labelWithString: "✅ 已成功整理 \(cnt) 个本地数据库！")
            hd.font = NSFont.systemFont(ofSize: 17, weight: .bold)
            hd.frame = NSRect(x: 26, y: box.bounds.height - 56, width: W - 52, height: 26)
            box.addSubview(hd)
        }

        host.addSubview(box)
    }

    // MARK: - Step 5: Ready To Enter Workbench (完成进入工作台)

    private func buildStep5ReadyView(in host: NSView) {
        let W = host.bounds.width
        let H = host.bounds.height

        let box = NSView(frame: NSRect(x: 0, y: 18, width: W, height: H - 28))
        box.wantsLayer = true
        box.layer?.cornerRadius = 14
        box.layer?.borderWidth = 1.5
        box.layer?.backgroundColor = NSColor(calibratedRed: 0.915, green: 0.988, blue: 0.94, alpha: 1.0).cgColor
        box.layer?.borderColor = OnboardingViewController.brandGreen.cgColor

        let badge = NSTextField(labelWithString: "🎉")
        badge.font = NSFont.systemFont(ofSize: 42)
        badge.frame = NSRect(x: 32, y: box.bounds.height - 82, width: 56, height: 52)
        box.addSubview(badge)

        let hd = NSTextField(labelWithString: "准备好了！现在可以开始查看你的微信记录")
        hd.font = NSFont.systemFont(ofSize: 20, weight: .bold)
        hd.textColor = OnboardingViewController.deepGreen
        hd.frame = NSRect(x: 96, y: box.bounds.height - 62, width: W - 124, height: 30)
        box.addSubview(hd)

        let sub = NSTextField(labelWithString: "只读取你自己电脑上的聊天记录，不会修改、上传或删除任何数据。")
        sub.font = NSFont.systemFont(ofSize: 13)
        sub.textColor = NSColor(calibratedWhite: 0.30, alpha: 1.0)
        sub.frame = NSRect(x: 96, y: box.bounds.height - 86, width: W - 124, height: 20)
        box.addSubview(sub)

        let acctTitle = selectedAccountHumanTitle().trimmingCharacters(in: .whitespacesAndNewlines)
        let acct = acctTitle.isEmpty ? "当前微信号" : acctTitle
        var syncedCnt = 0
        if case .succeeded(let c, _) = stateMachine.syncStage {
            syncedCnt = c
        }

        let summaryText =
            "✅ 已连接微信号：\(acct)\n\n" +
            "✅ 已为你整理好会话、联系人、聊天记录与朋友圈（共 \(max(1, syncedCnt)) 项本地数据）\n\n" +
            "✅ 以后每次打开软件，或点击窗口顶部的「↻ 同步最新消息」，都会自动更新最新消息，不用再重复以上步骤。"

        let bd = NSTextField(wrappingLabelWithString: summaryText)
        bd.font = NSFont.systemFont(ofSize: 14)
        bd.textColor = NSColor(calibratedWhite: 0.15, alpha: 1.0)
        bd.frame = NSRect(x: 36, y: 32, width: W - 72, height: box.bounds.height - 138)
        box.addSubview(bd)

        host.addSubview(box)
    }

    // MARK: - Footer Buttons State

    private func updateFooterButtons() {
        let step = stateMachine.currentStep
        let busy = stateMachine.isBusy

        footerBackBtn.isHidden = (step == .preflight)
        footerBackBtn.isEnabled = stateMachine.canGoBack

        switch step {
        case .preflight:
            footerSecondaryBtn.isHidden = false
            footerSecondaryBtn.isEnabled = !busy
            footerSecondaryBtn.title = "↻ 重新检测"
            footerPrimaryBtn.isEnabled = !busy
            if let gates = stateMachine.preflight?.entry_gates {
                if gates.can_enter_workbench_directly {
                    footerPrimaryBtn.title = "✨ 已连接 ✓，直接进入工作台 →"
                } else if !gates.prerequisites_ready {
                    let btnLabel = (gates.blocking_button_label ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                    footerPrimaryBtn.title = btnLabel.isEmpty ? "请先补齐上方未就绪项" : "👉 \(btnLabel)"
                } else {
                    footerPrimaryBtn.title = "下一步：获取钥匙连接微信 →"
                }
            } else {
                footerPrimaryBtn.title = "下一步：开启权限 →"
            }

        case .permissions:
            footerSecondaryBtn.isHidden = false
            footerSecondaryBtn.isEnabled = !busy
            footerSecondaryBtn.title = "↻ 我已开启，重新检测"
            footerPrimaryBtn.isEnabled = !busy
            footerPrimaryBtn.title = "下一步：连接微信 →"

        case .keyCapture:
            let pf = stateMachine.preflight
            let bAvailable = pf?.environment?.mainline_b_available
                ?? KeyWizardStrategy.isMainlineBAvailable(preflight: pf, chip: stateMachine.chip)

            switch stateMachine.keyMachine.stage {
            case .ready:
                if isSelectedAccountAlreadyConnected() {
                    footerPrimaryBtn.isEnabled = true
                    footerPrimaryBtn.title = "✨ 已连接 ✓，进入工作台 →"
                    footerSecondaryBtn.isHidden = false
                    footerSecondaryBtn.isEnabled = true
                    footerSecondaryBtn.title = "重新连接此账号"
                } else if let info = pf, info.external_cache_available {
                    footerPrimaryBtn.isEnabled = true
                    footerPrimaryBtn.title = "⚡ 一键完成连接 →"
                    footerSecondaryBtn.isHidden = false
                    footerSecondaryBtn.isEnabled = true
                    footerSecondaryBtn.title = "重新连接微信"
                } else if bAvailable {
                    footerPrimaryBtn.isEnabled = true
                    footerPrimaryBtn.title = "开始连接微信 →"
                    if pf?.pending_official_backup == true {
                        footerSecondaryBtn.isHidden = false
                        footerSecondaryBtn.isEnabled = true
                        footerSecondaryBtn.title = "恢复官方微信"
                    } else {
                        footerSecondaryBtn.isHidden = true
                    }
                } else {
                    let sipOff = (pf?.sip.sip_disabled == true)
                    if sipOff {
                        footerPrimaryBtn.isEnabled = true
                        footerPrimaryBtn.title = "开始连接微信 →"
                        footerSecondaryBtn.isHidden = true
                    } else {
                        footerPrimaryBtn.isEnabled = true
                        footerPrimaryBtn.title = "🔄 我已更新微信，重新检测"
                        footerSecondaryBtn.isHidden = false
                        footerSecondaryBtn.isEnabled = true
                        footerSecondaryBtn.title = "查看备用连接步骤"
                    }
                }

            case .timedOut, .failed:
                let retryable: Bool = {
                    if case .failed(_, let cr) = stateMachine.keyMachine.stage { return cr }
                    return true
                }()
                footerPrimaryBtn.isEnabled = retryable
                footerPrimaryBtn.title = retryable ? "🔄 再试一次" : "请先重装官方版微信"
                if stateMachine.shouldExposeRouteAFallback && retryable {
                    footerSecondaryBtn.isHidden = false
                    footerSecondaryBtn.isEnabled = true
                    footerSecondaryBtn.title = "查看备用连接步骤"
                } else {
                    footerSecondaryBtn.isHidden = false
                    footerSecondaryBtn.isEnabled = true
                    footerSecondaryBtn.title = "返回连接说明"
                }

            case .succeeded:
                footerPrimaryBtn.isEnabled = true
                footerPrimaryBtn.title = "下一步：整理聊天记录 →"
                footerSecondaryBtn.isHidden = true

            default:
                footerPrimaryBtn.isEnabled = false
                if case .waitingRelogin(let rem, _, _) = stateMachine.keyMachine.stage {
                    footerPrimaryBtn.title = "正在等待确认（剩 \(KeyWizardStateMachine.formatCountdown(rem))）"
                } else {
                    footerPrimaryBtn.title = "正在连接微信（约 5～15 秒）"
                }
                footerSecondaryBtn.isHidden = true
            }

        case .firstSync:
            switch stateMachine.syncStage {
            case .running:
                footerPrimaryBtn.isEnabled = false
                footerPrimaryBtn.title = "正在整理聊天记录…"
                footerSecondaryBtn.isHidden = true
            case .failed:
                footerPrimaryBtn.isEnabled = true
                footerPrimaryBtn.title = "🔄 重试同步"
                footerSecondaryBtn.isHidden = true
            case .idle, .succeeded:
                footerPrimaryBtn.isEnabled = true
                footerPrimaryBtn.title = "下一步：开始使用 →"
                footerSecondaryBtn.isHidden = true
            }

        case .readyToEnter:
            footerPrimaryBtn.isEnabled = true
            footerPrimaryBtn.title = "✨ 立即进入工作台"
            let sipDisabled = (stateMachine.preflight?.sip.sip_disabled == true)
            footerSecondaryBtn.isHidden = !sipDisabled
            footerSecondaryBtn.isEnabled = true
            footerSecondaryBtn.title = "查看恢复系统设置步骤"
        }
    }

    // MARK: - User Actions

    func selectedWxid() -> String {
        guard let raw = accountPopup?.selectedItem?.representedObject as? String else {
            return stateMachine.preflight?.recommended_wxid ?? ""
        }
        return KeyWizardStrategy.sanitizeWxid(raw)
    }

    func selectedAccountHumanTitle() -> String {
        let wxid = selectedWxid()
        if let cand = stateMachine.preflight?.accounts.first(where: { $0.myWxid == wxid }) {
            return cand.humanTitle
        }
        return wxid
    }

    static func makeCircularAvatarImage(avatarURL: String?, title: String, size: CGFloat) -> NSImage {
        let imgSize = NSSize(width: size, height: size)
        var rawSource: NSImage? = nil
        if let rawStr = avatarURL?.trimmingCharacters(in: .whitespacesAndNewlines),
           rawStr.hasPrefix("data:image/"),
           let commaIdx = rawStr.firstIndex(of: ",") {
            let b64 = String(rawStr[rawStr.index(after: commaIdx)...])
            if let decoded = Data(base64Encoded: b64) {
                rawSource = NSImage(data: decoded)
            }
        }

        let out = NSImage(size: imgSize)
        out.lockFocus()
        let rect = NSRect(origin: .zero, size: imgSize)
        let clip = NSBezierPath(ovalIn: rect)
        clip.addClip()
        if let src = rawSource {
            src.draw(in: rect, from: .zero, operation: .sourceOver, fraction: 1.0)
        } else {
            OnboardingViewController.brandGreen.withAlphaComponent(0.88).setFill()
            rect.fill()
            let ch = String(title.trimmingCharacters(in: .whitespacesAndNewlines).prefix(1))
            let glyph = ch.isEmpty ? "微" : ch
            let attrs: [NSAttributedString.Key: Any] = [
                .font: NSFont.systemFont(ofSize: size * 0.52, weight: .bold),
                .foregroundColor: NSColor.white
            ]
            let gs = (glyph as NSString).size(withAttributes: attrs)
            let gx = (size - gs.width) / 2.0
            let gy = (size - gs.height) / 2.0
            (glyph as NSString).draw(at: NSPoint(x: gx, y: gy), withAttributes: attrs)
        }
        out.unlockFocus()
        return out
    }

    func isSelectedAccountAlreadyConnected() -> Bool {
        return KeyWizardStrategy.isAccountAlreadyConnected(
            wxid: selectedWxid(),
            preflight: stateMachine.preflight
        )
    }

    @objc private func handleAccountSelectionChanged() {
        if stateMachine.isBusy { return }
        updateStep3LiveElementsOnly()
        updateFooterButtons()
    }

    @objc private func handleBringShadowFrontClicked() {
        onBringShadowToFront?()
    }

    @objc private func handlePreviewWorkbenchClicked() {
        if stateMachine.isBusy { return }
        onDismissToWorkbenchPreview?()
    }

    @objc private func handleBackClicked() {
        if stateMachine.goBack() {
            render(forceRebuildBody: true)
        }
    }

    private func executeEntryGateAction(actionId: String, settingsUrl: String?) {
        switch actionId {
        case "open_fda_settings":
            let targetUrl = (settingsUrl ?? "").isEmpty
                ? "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"
                : (settingsUrl ?? "")
            onOpenSystemSettings?(targetUrl)
        case "install_clt":
            onInstallCommandLineTools?()
        case "open_wechat":
            onOpenWeChatApp?()
        case "restore_official_backup", "restore_official_wechat":
            onRestoreOfficialBackup?()
        case "open_wechat_download", "open_storage_settings", "open_software_update":
            let fallbackUrl = (actionId == "open_wechat_download")
                ? "https://weixin.qq.com/"
                : "x-apple.systempreferences:com.apple.settings.Storage"
            let url = (settingsUrl ?? "").isEmpty ? fallbackUrl : (settingsUrl ?? "")
            onOpenSystemSettings?(url)
        case "enter_workbench":
            let targetWxid = stateMachine.preflight?.entry_gates?.target_wxid ?? selectedWxid()
            if stateMachine.preflight?.config_ready == true && stateMachine.preflight?.configured_wxid == targetWxid {
                onEnterWorkbench?()
            } else if !targetWxid.isEmpty {
                onStartKeyCapture?(.cache, targetWxid, nil)
            } else {
                onEnterWorkbench?()
            }
        case "start_key_capture":
            if stateMachine.advanceFromPreflight() {
                render(forceRebuildBody: true)
            } else {
                render(forceRebuildBody: false)
            }
        default:
            if let u = settingsUrl, !u.isEmpty {
                onOpenSystemSettings?(u)
            }
        }
    }

    @objc private func handleEnvItemActionClicked(_ sender: NSButton) {
        let items = stateMachine.preflight?.entry_gates?.items
            ?? stateMachine.preflight?.environment?.items
            ?? []
        guard sender.tag >= 0, sender.tag < items.count else { return }
        let item = items[sender.tag]
        executeEntryGateAction(actionId: item.action_id ?? "", settingsUrl: item.settings_url)
    }

    @objc private func handlePermItemActionClicked(_ sender: NSButton) {
        let items = stateMachine.preflight?.permissions?.items ?? []
        guard sender.tag >= 0, sender.tag < items.count else { return }
        let item = items[sender.tag]
        if item.id == "developer_tools" && item.lldb_ready == false {
            onInstallCommandLineTools?()
            return
        }
        if let url = item.settings_url, !url.isEmpty {
            onOpenSystemSettings?(url)
        }
    }

    @objc private func handleEnableDevToolsClicked() {
        onEnableDevToolsSecurity?()
    }

    @objc private func handleManualKeySaveClicked() {
        if stateMachine.isBusy { return }
        let raw = (manualKeyField?.stringValue ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else {
            stateMachine.updatePreflight(stateMachine.preflight)
            let alert = NSAlert()
            alert.messageText = "请先粘贴 64 位连接码"
            alert.informativeText = "在输入框里粘贴之前备份过的 64 位连接码，再点击连接。"
            alert.addButton(withTitle: "返回粘贴连接码")
            if let win = rootView.window {
                alert.beginSheetModal(for: win, completionHandler: nil)
            } else {
                alert.runModal()
            }
            return
        }
        onStartKeyCapture?(.manual, selectedWxid(), raw)
    }

    @objc private func handleFooterSecondaryClicked() {
        if stateMachine.isBusy { return }
        switch stateMachine.currentStep {
        case .preflight, .permissions:
            onRequestRecheck?()

        case .keyCapture:
            let pf = stateMachine.preflight
            let bAvailable = pf?.environment?.mainline_b_available
                ?? KeyWizardStrategy.isMainlineBAvailable(preflight: pf, chip: stateMachine.chip)
            switch stateMachine.keyMachine.stage {
            case .ready:
                if isSelectedAccountAlreadyConnected() {
                    let mode: KeyFetchMode = bAvailable ? .wxkey : KeyWizardStrategy.fallbackRouteAMode(for: pf)
                    onStartKeyCapture?(mode, selectedWxid(), nil)
                    return
                }
                if pf?.external_cache_available == true {
                    let mode: KeyFetchMode = bAvailable ? .wxkey : KeyWizardStrategy.fallbackRouteAMode(for: pf)
                    onStartKeyCapture?(mode, selectedWxid(), nil)
                    return
                }
                if pf?.pending_official_backup == true {
                    onRestoreOfficialBackup?()
                    return
                }
                onOpenSipGuideFallback?(KeyWizardStrategy.fallbackRouteAMode(for: pf))
            case .timedOut, .failed:
                if stateMachine.shouldExposeRouteAFallback {
                    onOpenSipGuideFallback?(KeyWizardStrategy.fallbackRouteAMode(for: pf))
                } else {
                    stateMachine.keyMachine.resetWithPreflight(pf)
                    render(forceRebuildBody: true)
                }
            default:
                break
            }

        case .readyToEnter:
            onOpenSipReEnableGuide?()

        default:
            break
        }
    }

    @objc private func handleFooterPrimaryClicked() {
        if stateMachine.isBusy { return }

        switch stateMachine.currentStep {
        case .preflight:
            if let gates = stateMachine.preflight?.entry_gates {
                if gates.can_enter_workbench_directly {
                    executeEntryGateAction(actionId: "enter_workbench", settingsUrl: nil)
                    return
                }
                if !gates.prerequisites_ready {
                    _ = stateMachine.advanceFromPreflight()
                    render(forceRebuildBody: false)
                    let blocker = gates.items.first(where: { $0.id != "key_status" && $0.level == "error" })
                    if let act = gates.blocking_action_id, !act.isEmpty {
                        executeEntryGateAction(actionId: act, settingsUrl: blocker?.settings_url)
                    }
                    return
                }
            }
            if stateMachine.advanceFromPreflight() {
                render(forceRebuildBody: true)
                if stateMachine.currentStep == .permissions {
                    onRequestRecheck?()
                }
            } else {
                render(forceRebuildBody: false)
            }

        case .permissions:
            if stateMachine.advanceFromPermissions() {
                render(forceRebuildBody: true)
            } else {
                render(forceRebuildBody: false)
            }

        case .keyCapture:
            let pf = stateMachine.preflight
            let bAvailable = pf?.environment?.mainline_b_available
                ?? KeyWizardStrategy.isMainlineBAvailable(preflight: pf, chip: stateMachine.chip)

            switch stateMachine.keyMachine.stage {
            case .succeeded:
                stateMachine.beginFirstSync()
                render(forceRebuildBody: true)
                onStartFirstSync?()

            case .ready:
                if isSelectedAccountAlreadyConnected() {
                    if stateMachine.preflight?.config_ready == true && stateMachine.preflight?.configured_wxid == selectedWxid() {
                        onEnterWorkbench?()
                    } else {
                        onStartKeyCapture?(.cache, selectedWxid(), nil)
                    }
                    return
                }
                if pf?.external_cache_available == true {
                    onStartKeyCapture?(.cache, selectedWxid(), nil)
                    return
                }
                if bAvailable {
                    onStartKeyCapture?(.wxkey, selectedWxid(), nil)
                } else if pf?.sip.sip_disabled == true {
                    onStartKeyCapture?(KeyWizardStrategy.fallbackRouteAMode(for: pf), selectedWxid(), nil)
                } else {
                    onRequestRecheck?()
                }

            case .timedOut, .failed:
                let prev = stateMachine.keyMachine.lastTriggeredMode
                let retryMode: KeyFetchMode
                if prev == .manual || prev == .cache {
                    retryMode = bAvailable ? .wxkey : KeyWizardStrategy.fallbackRouteAMode(for: pf)
                } else {
                    retryMode = prev
                }
                onStartKeyCapture?(retryMode, selectedWxid(), nil)

            default:
                break
            }

        case .firstSync:
            onStartFirstSync?()

        case .readyToEnter:
            onEnterWorkbench?()
        }
    }
}

/// 自适应居中的开箱向导画布背景视图
final class OnboardingCanvasView: NSView {
    let cardView: NSView

    override init(frame frameRect: NSRect) {
        self.cardView = NSView(frame: NSRect(
            x: 0,
            y: 0,
            width: OnboardingViewController.cardWidth,
            height: OnboardingViewController.cardHeight
        ))
        super.init(frame: frameRect)
        wantsLayer = true
        layer?.backgroundColor = NSColor(calibratedRed: 0.945, green: 0.962, blue: 0.952, alpha: 1.0).cgColor

        cardView.wantsLayer = true
        cardView.layer?.cornerRadius = 14
        cardView.layer?.backgroundColor = NSColor.white.cgColor
        cardView.layer?.borderWidth = 1
        cardView.layer?.borderColor = NSColor(calibratedWhite: 0.86, alpha: 1.0).cgColor
        cardView.layer?.shadowColor = NSColor.black.cgColor
        cardView.layer?.shadowOpacity = 0.08
        cardView.layer?.shadowOffset = NSSize(width: 0, height: -4)
        cardView.layer?.shadowRadius = 14

        addSubview(cardView)
        centerCard()
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    override func resizeSubviews(withOldSize oldSize: NSSize) {
        super.resizeSubviews(withOldSize: oldSize)
        centerCard()
    }

    private func centerCard() {
        let w = OnboardingViewController.cardWidth
        let h = OnboardingViewController.cardHeight
        let x = max(16, floor((bounds.width - w) / 2))
        let y = max(12, floor((bounds.height - h) / 2))
        cardView.frame = NSRect(x: x, y: y, width: w, height: h)
    }
}
