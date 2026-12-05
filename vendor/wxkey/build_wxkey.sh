#!/usr/bin/env bash
# 编译 vendor/wxkey 原生 arm64 CommonCrypto 校验助手（零第三方依赖）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT_BIN="${1:-${SCRIPT_DIR}/wxkey_crypto_helper}"
SDK_PATH="$(/usr/bin/xcrun --show-sdk-path)"

/usr/bin/clang \
  -O2 -Wall -Wextra -Werror \
  -isysroot "${SDK_PATH}" \
  -target arm64-apple-macos11.0 \
  "${SCRIPT_DIR}/wxkey_crypto_helper.c" \
  -o "${OUT_BIN}"

/usr/bin/codesign --force --sign - "${OUT_BIN}" >/dev/null 2>&1 || true
chmod 0755 "${OUT_BIN}"

echo "[+] arm64 构建完成: ${OUT_BIN}"
