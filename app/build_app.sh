#!/usr/bin/env bash
# 从源码构建独立可运行的 macOS 原生应用包「微信数据工作台.app」
# - 编译原生 Swift 桌面壳与 vendor/wxkey CommonCrypto 校验助手
# - 自动构建（或复用已有）React 前端静态资源与 Python 运行模块，绝不打包个人配置或聊天数据
# - 代码签名读取环境变量 WECHAT_WORKBENCH_SIGN_IDENTITY；未设置或未匹配受信任证书时显式提示并使用 ad-hoc 签名
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
COMPILE_ONLY=0
if [[ "${1:-}" == "--compile-only" || "${WECHAT_COMPILE_ONLY:-0}" == "1" ]]; then
  COMPILE_ONLY=1
fi
OUT_DIR="${1:-${REPO_ROOT}/dist}"
APP_BUNDLE="${OUT_DIR}/微信数据工作台.app"
BUNDLE_ID="com.local.wechat.workbench"
SIGN_IDENTITY="${WECHAT_WORKBENCH_SIGN_IDENTITY:-}"
SIGN_KEYCHAIN="${WECHAT_SIGNING_KEYCHAIN:-}"

SWIFT_SOURCES=(
  "${SCRIPT_DIR}/KeyWizardCore.swift"
  "${SCRIPT_DIR}/SipGuideWindow.swift"
  "${SCRIPT_DIR}/OnboardingView.swift"
  "${SCRIPT_DIR}/main.swift"
)

SDK_PATH="$(/usr/bin/xcrun --show-sdk-path)"
SWIFT_BIN_DIR="$(dirname "$(/usr/bin/xcrun --find swiftc)")"
BUILD_TMP="$(/usr/bin/mktemp -d "${TMPDIR:-/tmp}/wechat_workbench_build.XXXXXXXX")"
mkdir -p "${BUILD_TMP}/mc"
trap 'rm -rf "${BUILD_TMP}"' EXIT

"${SWIFT_BIN_DIR}/swift-frontend" -c "${SWIFT_SOURCES[@]}" \
  -whole-module-optimization -module-name WeChatWorkbench \
  -sdk "${SDK_PATH}" -target arm64-apple-macos11.0 -O \
  -module-cache-path "${BUILD_TMP}/mc" \
  -o "${BUILD_TMP}/app.o"
/usr/bin/clang "${BUILD_TMP}/app.o" \
  -isysroot "${SDK_PATH}" -target arm64-apple-macos11.0 \
  -L"${SDK_PATH}/usr/lib/swift" -L"${SWIFT_BIN_DIR}/../lib/swift/macosx" \
  -Wl,-rpath,/usr/lib/swift \
  -framework Cocoa -framework WebKit \
  -o "${BUILD_TMP}/wechat_workbench"

if [[ "${COMPILE_ONLY}" == "1" ]]; then
  echo "[+] Swift 编译与链接校验通过 (--compile-only)"
  exit 0
fi

if [[ "${OUT_DIR}" == "/Applications" || "${APP_BUNDLE}" == "/Applications/微信数据工作台.app" ]]; then
  if [[ "${WECHAT_ALLOW_INSTALL_APPLICATIONS:-0}" != "1" ]]; then
    echo "[-] 已拦截直接覆盖 /Applications/微信数据工作台.app" >&2
    exit 2
  fi
fi

rm -rf "${APP_BUNDLE}"
mkdir -p "${APP_BUNDLE}/Contents/MacOS" "${APP_BUNDLE}/Contents/Resources"
install -m 0755 "${BUILD_TMP}/wechat_workbench" "${APP_BUNDLE}/Contents/MacOS/wechat_workbench"

CORE_DST="${APP_BUNDLE}/Contents/Resources/workbench_core"
mkdir -p \
  "${CORE_DST}/config" \
  "${CORE_DST}/lib" \
  "${CORE_DST}/modules" \
  "${CORE_DST}/vendor/wcdb_key_tool" \
  "${CORE_DST}/vendor/wxkey" \
  "${CORE_DST}/web"

cp "${REPO_ROOT}/cli.py" \
   "${REPO_ROOT}/decryptor.py" \
   "${REPO_ROOT}/parser.py" \
   "${REPO_ROOT}/exporter.py" \
   "${REPO_ROOT}/demo_data.py" \
   "${REPO_ROOT}/LICENSE" \
   "${REPO_ROOT}/THIRD_PARTY_NOTICES.md" \
   "${REPO_ROOT}/THIRD_PARTY_FRONTEND_LICENSES.txt" \
   "${CORE_DST}/"
cp "${REPO_ROOT}/config/wordcloud_blacklist.json" "${CORE_DST}/config/"

for py_mod in "${REPO_ROOT}"/modules/*.py; do
  cp "${py_mod}" "${CORE_DST}/modules/"
done

cp "${REPO_ROOT}/vendor/wcdb_key_tool/__init__.py" \
   "${REPO_ROOT}/vendor/wcdb_key_tool/wcdb_key_tool_macos.py" \
   "${REPO_ROOT}/vendor/wcdb_key_tool/LICENSE" \
   "${CORE_DST}/vendor/wcdb_key_tool/"

cp "${REPO_ROOT}/vendor/wxkey/__init__.py" \
   "${REPO_ROOT}/vendor/wxkey/kvcomm_image.py" \
   "${REPO_ROOT}/vendor/wxkey/shadow_workspace.py" \
   "${REPO_ROOT}/vendor/wxkey/wxkey_subprocess.py" \
   "${REPO_ROOT}/vendor/wxkey/wxkey_crypto_helper.c" \
   "${REPO_ROOT}/vendor/wxkey/build_wxkey.sh" \
   "${REPO_ROOT}/vendor/wxkey/LICENSE" \
   "${CORE_DST}/vendor/wxkey/"

/bin/bash "${REPO_ROOT}/vendor/wxkey/build_wxkey.sh" "${CORE_DST}/vendor/wxkey/wxkey_crypto_helper" >/dev/null

if [[ -d "${REPO_ROOT}/lib/zstandard" ]]; then
  cp -R "${REPO_ROOT}/lib/zstandard"* "${CORE_DST}/lib/"
elif [[ "${WECHAT_SKIP_PIP_BUNDLE:-0}" != "1" ]] && /usr/bin/python3 -m pip --version >/dev/null 2>&1; then
  /usr/bin/python3 -m pip install --quiet --disable-pip-version-check --no-compile --target "${CORE_DST}/lib" "zstandard>=0.23.0,<1.0.0" || true
fi

cp "${REPO_ROOT}/web/server.py" "${CORE_DST}/web/server.py"
cp -R "${REPO_ROOT}/web/static" "${CORE_DST}/web/static"

if [[ -f "${REPO_ROOT}/web/dist/index.html" ]]; then
  cp -R "${REPO_ROOT}/web/dist" "${CORE_DST}/web/dist"
elif command -v npm >/dev/null 2>&1 && [[ -f "${REPO_ROOT}/web/frontend/package.json" ]]; then
  echo "[*] 正在编译前端界面资源 (web/frontend)..."
  FE_STAGE="${BUILD_TMP}/frontend"
  cp -R "${REPO_ROOT}/web/frontend" "${FE_STAGE}"
  (
    cd "${FE_STAGE}"
    VITE_CACHE_DIR="${BUILD_TMP}/vite-cache" npm ci --no-audit --no-fund --silent
    VITE_CACHE_DIR="${BUILD_TMP}/vite-cache" npx vite build --outDir "${CORE_DST}/web/dist" --emptyOutDir
  )
else
  echo "[!] 提示：未检测到已构建的 web/dist 且当前 PATH 无 npm，应用将使用内置 web/static 界面；安装 Node.js 20+ 后重跑可打包完整 React 界面。" >&2
fi

find "${CORE_DST}" \( -name "__pycache__" -o -name "*.pyc" -o -name ".DS_Store" \) -exec rm -rf {} +
if [[ -e "${CORE_DST}/config.json" || -e "${CORE_DST}/decrypted" || -e "${CORE_DST}/exports" || -e "${CORE_DST}/accounts" ]]; then
  echo "[-] 安全阻断：打包目录中检测到个人数据文件，已中止！" >&2
  exit 1
fi

cat > "${CORE_DST}/.bundled_app_runtime" <<'JSON'
{"version": "2.2.3", "build": "7"}
JSON

cat > "${APP_BUNDLE}/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>wechat_workbench</string>
    <key>CFBundleIdentifier</key>
    <string>com.local.wechat.workbench</string>
    <key>CFBundleName</key>
    <string>微信数据工作台</string>
    <key>CFBundleDisplayName</key>
    <string>微信数据工作台</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>2.2.3</string>
    <key>CFBundleVersion</key>
    <string>7</string>
    <key>LSMinimumSystemVersion</key>
    <string>11.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsArbitraryLoads</key>
        <true/>
        <key>NSAllowsLocalNetworking</key>
        <true/>
    </dict>
</dict>
</plist>
PLIST

list_valid_identities() {
  if [[ -n "${SIGN_KEYCHAIN}" ]]; then
    /usr/bin/security find-identity -v -p codesigning "${SIGN_KEYCHAIN}" 2>/dev/null || true
  else
    /usr/bin/security find-identity -v -p codesigning 2>/dev/null || true
  fi
}

match_valid_identity() {
  local query="$1"
  local valid_lines="$2"
  /usr/bin/python3 - "${query}" "${valid_lines}" <<'PY'
import re
import sys

query = (sys.argv[1] or "").strip()
lines = (sys.argv[2] or "").splitlines()
entries = []
for line in lines:
    m = re.search(r'\b([0-9A-Fa-f]{40})\s+"([^"]+)"', line)
    if m:
        entries.append((m.group(1).upper(), m.group(2)))

if not query:
    sys.exit(1)

q_upper = query.upper()
for sha1, name in entries:
    if sha1 == q_upper or name == query:
        print(f"{sha1}|{name}")
        sys.exit(0)

q_lower = query.lower()
for sha1, name in entries:
    if q_lower in name.lower():
        print(f"{sha1}|{name}")
        sys.exit(0)

sys.exit(1)
PY
}

run_codesign() {
  if [[ -n "${SIGN_KEYCHAIN}" ]]; then
    /usr/bin/codesign --keychain "${SIGN_KEYCHAIN}" "$@"
  else
    /usr/bin/codesign "$@"
  fi
}

ACTIVE_SIGN="-"
ACTIVE_SIGN_LABEL="ad-hoc"

if [[ -z "${SIGN_IDENTITY}" || "${SIGN_IDENTITY}" == "-" ]]; then
  echo "[!] 提示：未设置 WECHAT_WORKBENCH_SIGN_IDENTITY（或指定为 \"-\"），本次使用 ad-hoc 签名 (Identifier=${BUNDLE_ID})。" >&2
  echo "    如需跨重编固定磁盘权限，可设置 WECHAT_WORKBENCH_SIGN_IDENTITY 为钥匙串中受信任的 Apple Development / Developer ID 证书。" >&2
else
  VALID_IDENTITIES="$(list_valid_identities)"
  if MATCHED="$(match_valid_identity "${SIGN_IDENTITY}" "${VALID_IDENTITIES}")"; then
    ACTIVE_SIGN="${MATCHED%%|*}"
    ACTIVE_SIGN_LABEL="${MATCHED#*|}"
  else
    echo "[!] 警告：未找到受系统信任的代码签名证书 \"${SIGN_IDENTITY}\"，本次回退使用 ad-hoc 签名 (Identifier=${BUNDLE_ID})。" >&2
  fi
fi

while IFS= read -r -d '' nested_macho; do
  run_codesign --force --sign "${ACTIVE_SIGN}" "${nested_macho}"
done < <(find "${CORE_DST}" -type f \( -name "*.so" -o -name "*.dylib" -o -name "wxkey_crypto_helper" \) -print0)

run_codesign --force --identifier "${BUNDLE_ID}" --sign "${ACTIVE_SIGN}" "${APP_BUNDLE}"
/usr/bin/codesign --verify --deep --strict "${APP_BUNDLE}"

if [[ "${ACTIVE_SIGN}" == "-" ]]; then
  echo "[+] 构建完成 (ad-hoc, Identifier=${BUNDLE_ID}): ${APP_BUNDLE}"
else
  echo "[+] 构建完成 (证书: \"${ACTIVE_SIGN_LABEL}\", Identifier=${BUNDLE_ID}): ${APP_BUNDLE}"
fi
