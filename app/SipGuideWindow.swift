import Cocoa

/// 「关闭系统保护（SIP）分步指引」面板。
/// 只做：图文分步引导 + 只读运行 `/usr/bin/csrutil status` 检测 + 检测通过才放行。
/// 绝不替用户关闭或开启 SIP（那必须由用户本人在恢复模式终端完成）。
final class SipGuideController: NSObject {
    let machine: SipGuideStateMachine
    let autoDetectedChip: MacChipType
    private(set) var panel: NSPanel!

    /// 检测确认 SIP 已关闭后，用户点「继续取钥匙」时回调
    var onProceed: (() -> Void)?
    /// 用户点「稍后再说」关闭面板时回调
    var onDismiss: (() -> Void)?
    /// 只读检测完成时回调（用于刷新外层环境检测）
    var onCheckFinished: ((CsrutilParsedStatus) -> Void)?

    private var chipControl: NSSegmentedControl!
    private var chipHintLabel: NSTextField!
    private var stepsScroll: NSScrollView!
    private var statusCard: NSView!
    private var statusIconLabel: NSTextField!
    private var statusTextLabel: NSTextField!
    private var checkSpinner: NSProgressIndicator!
    private var checkBtn: NSButton!
    private var proceedBtn: NSButton!

    static let brandGreen = NSColor(calibratedRed: 0.027, green: 0.757, blue: 0.376, alpha: 1.0)
    static let darkGreen = NSColor(calibratedRed: 0.02, green: 0.46, blue: 0.20, alpha: 1.0)

    let panelWidth: CGFloat = 780
    let panelHeight: CGFloat = 760

    init(chip: MacChipType? = nil) {
        let detected = SipGuideController.detectChip()
        self.autoDetectedChip = detected
        self.machine = SipGuideStateMachine(chip: chip ?? detected)
        super.init()
        buildPanel()
        render()
    }

    // MARK: - Chip Detection (read-only: uname -m + sysctl)

    static func detectChip() -> MacChipType {
        var sysinfo = utsname()
        uname(&sysinfo)
        let machine = withUnsafePointer(to: &sysinfo.machine) {
            $0.withMemoryRebound(to: CChar.self, capacity: Int(_SYS_NAMELEN)) { String(cString: $0) }
        }
        return MacChipType.detect(
            unameMachine: machine,
            runningUnderRosetta: sysctlFlag("sysctl.proc_translated"),
            hasArm64Hardware: sysctlFlag("hw.optional.arm64")
        )
    }

    private static func sysctlFlag(_ name: String) -> Bool {
        var value: Int32 = 0
        var size = MemoryLayout<Int32>.size
        if sysctlbyname(name, &value, &size, nil, 0) != 0 { return false }
        return value == 1
    }

    // MARK: - Layout helpers

    private func wrapLabel(_ text: String, font: NSFont, color: NSColor = NSColor(calibratedWhite: 0.15, alpha: 1.0)) -> NSTextField {
        let l = NSTextField(wrappingLabelWithString: text)
        l.font = font
        l.textColor = color
        l.isSelectable = true
        return l
    }

    private func fittedHeight(_ field: NSTextField, width: CGFloat) -> CGFloat {
        field.preferredMaxLayoutWidth = width
        let h = field.cell?.cellSize(forBounds: NSRect(x: 0, y: 0, width: width, height: 10_000)).height ?? 18
        return ceil(h)
    }

    private func buildPanel() {
        let W = panelWidth, H = panelHeight
        let p = NSPanel(
            contentRect: NSRect(x: 0, y: 0, width: W, height: H),
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        p.title = SipGuideContent.panelTitle
        p.appearance = NSAppearance(named: .aqua)
        p.isReleasedWhenClosed = false
        self.panel = p
        guard let cv = p.contentView else { return }

        var top = H - 18

        // 标题
        let title = NSTextField(labelWithString: "🛡 关闭系统保护（SIP）· 小白分步指引")
        title.font = NSFont.systemFont(ofSize: 18, weight: .bold)
        top -= 26
        title.frame = NSRect(x: 24, y: top, width: W - 48, height: 26)
        cv.addSubview(title)

        // 一句话解释（绿色横幅）
        let banner = NSView()
        banner.wantsLayer = true
        banner.layer?.cornerRadius = 8
        banner.layer?.backgroundColor = NSColor(calibratedRed: 0.93, green: 0.985, blue: 0.95, alpha: 1.0).cgColor
        banner.layer?.borderWidth = 1
        banner.layer?.borderColor = SipGuideController.brandGreen.withAlphaComponent(0.45).cgColor
        let bannerText = wrapLabel(
            "💡 " + SipGuideContent.intro + "\n🔍 本工具只会「读取」SIP 状态（csrutil status），绝不会替你修改任何系统设置——关闭这一步只能由你本人在恢复模式里完成。",
            font: NSFont.systemFont(ofSize: 12.8, weight: .medium),
            color: NSColor(calibratedRed: 0.05, green: 0.33, blue: 0.16, alpha: 1.0)
        )
        let bannerTextH = fittedHeight(bannerText, width: W - 48 - 28)
        let bannerH = bannerTextH + 18
        top -= 8 + bannerH
        banner.frame = NSRect(x: 24, y: top, width: W - 48, height: bannerH)
        bannerText.frame = NSRect(x: 14, y: 9, width: W - 48 - 28, height: bannerTextH)
        banner.addSubview(bannerText)
        cv.addSubview(banner)

        // 芯片选择行
        top -= 12 + 26
        let chipTitle = NSTextField(labelWithString: "你的电脑芯片：")
        chipTitle.font = NSFont.systemFont(ofSize: 13, weight: .semibold)
        chipTitle.frame = NSRect(x: 24, y: top + 3, width: 100, height: 20)
        cv.addSubview(chipTitle)

        let seg = NSSegmentedControl(
            labels: [MacChipType.appleSilicon.displayName, MacChipType.intel.displayName],
            trackingMode: .selectOne,
            target: self,
            action: #selector(chipChanged(_:))
        )
        seg.frame = NSRect(x: 124, y: top, width: 330, height: 26)
        cv.addSubview(seg)
        self.chipControl = seg

        let hint = NSTextField(labelWithString: "")
        hint.font = NSFont.systemFont(ofSize: 11.5)
        hint.textColor = NSColor(calibratedWhite: 0.42, alpha: 1.0)
        hint.frame = NSRect(x: 462, y: top + 4, width: 180, height: 18)
        cv.addSubview(hint)
        self.chipHintLabel = hint

        let copyBtn = NSButton(title: "📋 复制全部步骤", target: self, action: #selector(copyStepsClicked))
        copyBtn.bezelStyle = .rounded
        copyBtn.font = NSFont.systemFont(ofSize: 12)
        copyBtn.frame = NSRect(x: W - 24 - 128, y: top - 1, width: 128, height: 28)
        cv.addSubview(copyBtn)

        // 开始前提示（橙色）
        let tip = wrapLabel("📸 " + SipGuideContent.beforeYouStart,
                            font: NSFont.systemFont(ofSize: 12),
                            color: NSColor(calibratedRed: 0.70, green: 0.36, blue: 0.0, alpha: 1.0))
        let tipH = fittedHeight(tip, width: W - 48)
        top -= 10 + tipH
        tip.frame = NSRect(x: 24, y: top, width: W - 48, height: tipH)
        cv.addSubview(tip)

        // 底部区域（自下而上）
        let btnRowY: CGFloat = 18
        let check = NSButton(title: "① 检测 SIP 是否已关闭", target: self, action: #selector(checkClicked))
        check.bezelStyle = .rounded
        if #available(macOS 11.0, *) { check.bezelColor = NSColor.systemBlue }
        check.font = NSFont.systemFont(ofSize: 13.5, weight: .semibold)
        check.frame = NSRect(x: 24, y: btnRowY, width: 216, height: 34)
        cv.addSubview(check)
        self.checkBtn = check

        let proceed = NSButton(title: "② 已关闭，继续取钥匙 →", target: self, action: #selector(proceedClicked))
        proceed.bezelStyle = .rounded
        proceed.font = NSFont.systemFont(ofSize: 13.5, weight: .semibold)
        proceed.frame = NSRect(x: 248, y: btnRowY, width: 220, height: 34)
        cv.addSubview(proceed)
        self.proceedBtn = proceed

        let reEnable = NSButton(title: "🔒 取完后怎么重开 SIP", target: self, action: #selector(reEnableClicked))
        reEnable.bezelStyle = .rounded
        reEnable.font = NSFont.systemFont(ofSize: 12)
        reEnable.frame = NSRect(x: 476, y: btnRowY + 2, width: 170, height: 30)
        cv.addSubview(reEnable)

        let close = NSButton(title: "稍后再说", target: self, action: #selector(dismissClicked))
        close.bezelStyle = .rounded
        close.keyEquivalent = "\u{1b}"
        close.font = NSFont.systemFont(ofSize: 12)
        close.frame = NSRect(x: W - 24 - 100, y: btnRowY + 2, width: 100, height: 30)
        cv.addSubview(close)

        // 可逆说明
        let reversible = wrapLabel("♻️ " + SipGuideContent.reversibleNote,
                                   font: NSFont.systemFont(ofSize: 12),
                                   color: NSColor(calibratedWhite: 0.32, alpha: 1.0))
        let revH = fittedHeight(reversible, width: W - 48)
        let revY = btnRowY + 34 + 10
        reversible.frame = NSRect(x: 24, y: revY, width: W - 48, height: revH)
        cv.addSubview(reversible)

        // 检测状态卡
        let cardH: CGFloat = 58
        let cardY = revY + revH + 8
        let card = NSView(frame: NSRect(x: 24, y: cardY, width: W - 48, height: cardH))
        card.wantsLayer = true
        card.layer?.cornerRadius = 8
        card.layer?.borderWidth = 1.2
        let icon = NSTextField(labelWithString: "")
        icon.font = NSFont.systemFont(ofSize: 22)
        icon.alignment = .center
        icon.frame = NSRect(x: 10, y: (cardH - 30) / 2, width: 34, height: 30)
        card.addSubview(icon)
        let spinner = NSProgressIndicator(frame: NSRect(x: 18, y: (cardH - 18) / 2, width: 18, height: 18))
        spinner.style = .spinning
        spinner.controlSize = .small
        spinner.isDisplayedWhenStopped = false
        card.addSubview(spinner)
        let statusText = wrapLabel("", font: NSFont.systemFont(ofSize: 12.5, weight: .medium))
        statusText.frame = NSRect(x: 50, y: 6, width: W - 48 - 62, height: cardH - 12)
        card.addSubview(statusText)
        cv.addSubview(card)
        self.statusCard = card
        self.statusIconLabel = icon
        self.statusTextLabel = statusText
        self.checkSpinner = spinner

        // 分步滚动区
        let scrollTop = top - 10
        let scrollBottom = cardY + cardH + 10
        let scroll = NSScrollView(frame: NSRect(x: 24, y: scrollBottom, width: W - 48, height: scrollTop - scrollBottom))
        scroll.hasVerticalScroller = true
        scroll.borderType = .lineBorder
        scroll.drawsBackground = true
        scroll.backgroundColor = NSColor(calibratedWhite: 0.985, alpha: 1.0)
        cv.addSubview(scroll)
        self.stepsScroll = scroll
    }

    // MARK: - Steps rendering

    private func rebuildSteps(for chip: MacChipType) {
        let width = stepsScroll.contentSize.width
        let doc = FlippedView(frame: NSRect(x: 0, y: 0, width: width, height: 10))
        var y: CGFloat = 14
        let steps = SipGuideContent.steps(for: chip)
        let textX: CGFloat = 54
        let textW = width - textX - 18

        let header = NSTextField(labelWithString: "\(chip.displayName) 共 \(steps.count) 步（从上往下照着做，每步都写了「你会看到什么」）")
        header.font = NSFont.systemFont(ofSize: 12.5, weight: .semibold)
        header.textColor = NSColor(calibratedWhite: 0.30, alpha: 1.0)
        header.frame = NSRect(x: 16, y: y, width: width - 32, height: 18)
        doc.addSubview(header)
        y += 28

        for (i, step) in steps.enumerated() {
            let stepTop = y

            // 序号圆标
            let badge = NSTextField(labelWithString: "\(i + 1)")
            badge.alignment = .center
            badge.font = NSFont.systemFont(ofSize: 14, weight: .bold)
            badge.textColor = .white
            badge.wantsLayer = true
            badge.drawsBackground = false
            badge.layer?.backgroundColor = SipGuideController.brandGreen.cgColor
            badge.layer?.cornerRadius = 14
            badge.frame = NSRect(x: 16, y: y, width: 28, height: 28)
            doc.addSubview(badge)

            let t = NSTextField(labelWithString: "\(step.icon)  \(step.title)")
            t.font = NSFont.systemFont(ofSize: 14.5, weight: .bold)
            t.textColor = NSColor(calibratedWhite: 0.1, alpha: 1.0)
            t.frame = NSRect(x: textX, y: y + 4, width: textW, height: 22)
            doc.addSubview(t)
            y += 32

            let d = wrapLabel(step.detail, font: NSFont.systemFont(ofSize: 12.8))
            let dh = fittedHeight(d, width: textW)
            d.frame = NSRect(x: textX, y: y, width: textW, height: dh)
            doc.addSubview(d)
            y += dh + 8

            // “你会看到什么”示意框
            let seeBox = NSView()
            seeBox.wantsLayer = true
            seeBox.layer?.cornerRadius = 6
            seeBox.layer?.borderWidth = 1
            seeBox.layer?.borderColor = NSColor(calibratedRed: 0.55, green: 0.65, blue: 0.80, alpha: 0.7).cgColor
            seeBox.layer?.backgroundColor = NSColor(calibratedRed: 0.95, green: 0.965, blue: 0.99, alpha: 1.0).cgColor
            let seeTitle = NSTextField(labelWithString: "👀 你会看到")
            seeTitle.font = NSFont.systemFont(ofSize: 11.5, weight: .semibold)
            seeTitle.textColor = NSColor(calibratedRed: 0.20, green: 0.32, blue: 0.55, alpha: 1.0)
            let looksLikeScreen = step.youWillSee.contains("\n") || step.youWillSee.contains("[")
            let seeText = wrapLabel(
                step.youWillSee,
                font: looksLikeScreen
                    ? NSFont.monospacedSystemFont(ofSize: 11.5, weight: .regular)
                    : NSFont.systemFont(ofSize: 12.2),
                color: NSColor(calibratedRed: 0.12, green: 0.18, blue: 0.30, alpha: 1.0)
            )
            let seeInnerW = textW - 24
            let sh = fittedHeight(seeText, width: seeInnerW)
            let boxH = sh + 34
            seeBox.frame = NSRect(x: textX, y: y, width: textW, height: boxH)
            // seeBox 不是 flipped，坐标自下而上
            seeTitle.frame = NSRect(x: 12, y: boxH - 24, width: 200, height: 16)
            seeText.frame = NSRect(x: 12, y: 8, width: seeInnerW, height: sh)
            seeBox.addSubview(seeTitle)
            seeBox.addSubview(seeText)
            doc.addSubview(seeBox)
            y += boxH + 14

            // 竖向连接线
            if i < steps.count - 1 {
                let line = NSView(frame: NSRect(x: 29, y: stepTop + 30, width: 2, height: y - stepTop - 30))
                line.wantsLayer = true
                line.layer?.backgroundColor = SipGuideController.brandGreen.withAlphaComponent(0.3).cgColor
                doc.addSubview(line)
            }
            y += 6
        }

        let done = NSTextField(labelWithString: "✅ 做完这些、电脑重新开机后，点下方「① 检测 SIP 是否已关闭」")
        done.font = NSFont.systemFont(ofSize: 13, weight: .semibold)
        done.textColor = SipGuideController.darkGreen
        done.frame = NSRect(x: 16, y: y, width: width - 32, height: 20)
        doc.addSubview(done)
        y += 34

        doc.frame = NSRect(x: 0, y: 0, width: width, height: max(y, stepsScroll.contentSize.height))
        stepsScroll.documentView = doc
        doc.scroll(NSPoint(x: 0, y: 0))
    }

    private var renderedChip: MacChipType?

    private func setProceedEnabled(_ enabled: Bool) {
        proceedBtn.isEnabled = enabled
        if #available(macOS 11.0, *) {
            proceedBtn.bezelColor = enabled ? SipGuideController.brandGreen : nil
        }
    }

    func render() {
        let stage = machine.stage
        let chip = stage.chip
        chipControl.selectedSegment = (chip == .appleSilicon) ? 0 : 1
        chipControl.isEnabled = !machine.isChecking
        chipHintLabel.stringValue = (chip == autoDetectedChip)
            ? "（已自动识别你的电脑）"
            : "（自动识别为 \(autoDetectedChip == .appleSilicon ? "Apple 芯片" : "Intel")）"
        if renderedChip != chip {
            rebuildSteps(for: chip)
            renderedChip = chip
        }

        switch stage {
        case .guiding(_, let note):
            checkSpinner.stopAnimation(nil)
            if let note = note {
                statusIconLabel.stringValue = "⚠️"
                statusTextLabel.stringValue = note
                statusTextLabel.textColor = NSColor(calibratedRed: 0.70, green: 0.32, blue: 0.0, alpha: 1.0)
                statusCard.layer?.backgroundColor = NSColor(calibratedRed: 1.0, green: 0.97, blue: 0.91, alpha: 1.0).cgColor
                statusCard.layer?.borderColor = NSColor.systemOrange.withAlphaComponent(0.7).cgColor
            } else {
                statusIconLabel.stringValue = "🔒"
                statusTextLabel.stringValue = "当前状态：系统保护（SIP）还开着。请照上面步骤操作，电脑重新开机回来后点「① 检测 SIP 是否已关闭」，确认关好了才能进行下一步取钥匙。"
                statusTextLabel.textColor = NSColor(calibratedWhite: 0.2, alpha: 1.0)
                statusCard.layer?.backgroundColor = NSColor(calibratedWhite: 0.965, alpha: 1.0).cgColor
                statusCard.layer?.borderColor = NSColor(calibratedWhite: 0.75, alpha: 1.0).cgColor
            }
            statusIconLabel.isHidden = false
            checkBtn.isEnabled = true
            checkBtn.title = machine.checkAttempts > 0 ? "① 重新检测 SIP 是否已关闭" : "① 检测 SIP 是否已关闭"
            setProceedEnabled(false)
        case .checking:
            statusIconLabel.isHidden = true
            checkSpinner.startAnimation(nil)
            statusTextLabel.stringValue = "正在只读检测（csrutil status）……只读取状态，不做任何修改。"
            statusTextLabel.textColor = NSColor(calibratedRed: 0.08, green: 0.35, blue: 0.72, alpha: 1.0)
            statusCard.layer?.backgroundColor = NSColor(calibratedRed: 0.94, green: 0.97, blue: 1.0, alpha: 1.0).cgColor
            statusCard.layer?.borderColor = NSColor.systemBlue.withAlphaComponent(0.45).cgColor
            checkBtn.isEnabled = false
            checkBtn.title = "正在检测…"
            setProceedEnabled(false)
        case .confirmedDisabled:
            checkSpinner.stopAnimation(nil)
            statusIconLabel.isHidden = false
            statusIconLabel.stringValue = "✅"
            statusTextLabel.stringValue = "检测通过：系统保护（SIP）已关闭！点「② 已关闭，继续取钥匙 →」进入下一步。取完钥匙后记得按「🔒 取完后怎么重开 SIP」把保护开回来。"
            statusTextLabel.textColor = SipGuideController.darkGreen
            statusCard.layer?.backgroundColor = NSColor(calibratedRed: 0.91, green: 0.985, blue: 0.93, alpha: 1.0).cgColor
            statusCard.layer?.borderColor = SipGuideController.brandGreen.withAlphaComponent(0.9).cgColor
            checkBtn.isEnabled = true
            checkBtn.title = "① 再检测一次"
            setProceedEnabled(true)
        }
    }

    // MARK: - Actions

    @objc private func chipChanged(_ sender: NSSegmentedControl) {
        machine.selectChip(sender.selectedSegment == 0 ? .appleSilicon : .intel)
        render()
    }

    @objc private func checkClicked() {
        guard machine.beginCheck() else { return }
        render()
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            let result = SipGuideController.runReadOnlyCsrutilStatus()
            DispatchQueue.main.async {
                guard let self = self else { return }
                if let launchErr = result.launchError {
                    self.machine.applyCheckLaunchFailure(launchErr)
                    self.onCheckFinished?(.unknown)
                } else {
                    self.machine.applyCheckResult(output: result.output, exitCode: result.exitCode)
                    self.onCheckFinished?(SipGuideContent.parseCsrutilStatus(result.output))
                }
                self.render()
            }
        }
    }

    /// 只读：固定在后台线程执行 `/usr/bin/csrutil status`（带 5 秒超时保护），不接受任何外部参数。
    static func runReadOnlyCsrutilStatus() -> (output: String, exitCode: Int32, launchError: String?) {
        let cmd = SipGuideContent.readOnlyStatusCommand
        switch BoundedSubprocessRunner.run(
            executable: cmd[0],
            arguments: Array(cmd.dropFirst()),
            timeoutSeconds: 5.0
        ) {
        case .completed(let code, let out, let err):
            let combined = (String(data: out, encoding: .utf8) ?? "") + (String(data: err, encoding: .utf8) ?? "")
            return (combined, code, nil)
        case .timedOut:
            return ("", -1, "读取 csrutil 状态超时")
        case .launchFailed(let msg):
            return ("", -1, msg)
        }
    }

    @objc private func proceedClicked() {
        guard machine.canProceedToKeyFetch else { return }
        endSheetIfAttached()
        onProceed?()
    }

    @objc private func dismissClicked() {
        endSheetIfAttached()
        onDismiss?()
    }

    @objc private func copyStepsClicked() {
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(SipGuideContent.plainTextGuide(for: machine.stage.chip), forType: .string)
        let alert = NSAlert()
        alert.messageText = "已复制全部步骤"
        alert.informativeText = "可以粘贴到备忘录，或发到手机（例如微信「文件传输助手」）。关机后电脑屏幕看不到本页，用手机对照着做最方便。"
        alert.addButton(withTitle: "好的")
        alert.beginSheetModal(for: panel, completionHandler: nil)
    }

    @objc private func reEnableClicked() {
        SipGuideController.presentReEnableGuide(on: panel, chip: machine.stage.chip)
    }

    private func endSheetIfAttached() {
        if let parent = panel.sheetParent {
            parent.endSheet(panel)
        } else {
            panel.orderOut(nil)
        }
    }

    func present(on host: NSWindow) {
        render()
        if host.attachedSheet == nil {
            host.beginSheet(panel, completionHandler: nil)
        } else {
            panel.center()
            panel.makeKeyAndOrderFront(nil)
        }
    }

    // MARK: - Re-enable SIP guide (instructions only; never executes)

    static func reEnableGuideText(chip: MacChipType) -> String {
        let steps = SipGuideContent.reEnableSteps(for: chip)
        let body = steps.enumerated().map { "\($0.offset + 1). \($0.element)" }.joined(separator: "\n")
        return "这一步同样只能由你本人在恢复模式里操作（\(chip.displayName)）：\n\n\(body)\n\n开回 SIP 后，日常查看、同步聊天数据都不受影响，以后也不需要再关。"
    }

    static func presentReEnableGuide(on window: NSWindow, chip: MacChipType) {
        let alert = NSAlert()
        alert.messageText = "🔒 取完钥匙后，重新开启系统保护（SIP）"
        alert.informativeText = reEnableGuideText(chip: chip)
        alert.addButton(withTitle: "知道了")
        alert.addButton(withTitle: "📋 复制这些步骤")
        alert.beginSheetModal(for: window) { resp in
            if resp == .alertSecondButtonReturn {
                let pb = NSPasteboard.general
                pb.clearContents()
                pb.setString(reEnableGuideText(chip: chip), forType: .string)
            }
        }
    }
}

/// 自上而下排布的文档视图
final class FlippedView: NSView {
    override var isFlipped: Bool { true }
}
