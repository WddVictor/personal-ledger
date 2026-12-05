#!/bin/bash
# Build the terminal-free macOS launcher apps into ~/Applications.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
APPS_DIR="${LEDGER_APPS_DIR:-$HOME/Applications}"
OPEN_APP="$APPS_DIR/个人账本.app"
STOP_APP="$APPS_DIR/停止个人账本.app"
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ledger-app.XXXXXX")"

mkdir -p "$APPS_DIR"

if ! command -v swift >/dev/null 2>&1; then
  echo "需要 Xcode Command Line Tools（swift）来生成 app 图标。" >&2
  exit 1
fi

backup_if_exists() {
  local app="$1"
  if [ -e "$app" ]; then
    local backup="$app.backup.$(date +%Y%m%d%H%M%S)"
    mv "$app" "$backup"
    echo "已备份旧版本：$backup"
  fi
}

set_plist() {
  local plist="$1"
  local key="$2"
  local type="$3"
  local value="$4"
  if /usr/libexec/PlistBuddy -c "Print :$key" "$plist" >/dev/null 2>&1; then
    /usr/libexec/PlistBuddy -c "Set :$key $value" "$plist"
  else
    /usr/libexec/PlistBuddy -c "Add :$key $type $value" "$plist"
  fi
}

make_icns() {
  local source="$1"
  local output="$2"
  local name="$3"
  local iconset="$TMP_DIR/$name.iconset"
  mkdir -p "$iconset"
  sips -z 16 16 "$source" --out "$iconset/icon_16x16.png" >/dev/null
  sips -z 32 32 "$source" --out "$iconset/icon_16x16@2x.png" >/dev/null
  sips -z 32 32 "$source" --out "$iconset/icon_32x32.png" >/dev/null
  sips -z 64 64 "$source" --out "$iconset/icon_32x32@2x.png" >/dev/null
  sips -z 128 128 "$source" --out "$iconset/icon_128x128.png" >/dev/null
  sips -z 256 256 "$source" --out "$iconset/icon_128x128@2x.png" >/dev/null
  sips -z 256 256 "$source" --out "$iconset/icon_256x256.png" >/dev/null
  sips -z 512 512 "$source" --out "$iconset/icon_256x256@2x.png" >/dev/null
  sips -z 512 512 "$source" --out "$iconset/icon_512x512.png" >/dev/null
  sips -z 1024 1024 "$source" --out "$iconset/icon_512x512@2x.png" >/dev/null
  iconutil -c icns "$iconset" -o "$output"
}

backup_if_exists "$OPEN_APP"
backup_if_exists "$STOP_APP"

swift "$SCRIPT_DIR/make-ledger-icon.swift" "$TMP_DIR/open-source.png" open
swift "$SCRIPT_DIR/make-ledger-icon.swift" "$TMP_DIR/stop-source.png" stop
make_icns "$TMP_DIR/open-source.png" "$TMP_DIR/open.icns" open
make_icns "$TMP_DIR/stop-source.png" "$TMP_DIR/stop.icns" stop

cat > "$TMP_DIR/open.applescript" <<APPLESCRIPT
on run
  try
    do shell script "/bin/bash " & quoted form of "$SCRIPT_DIR/start-ledger-ui-bg.sh"
  on error errMsg number errNum
    display alert "个人账本启动失败" message errMsg
  end try
end run
APPLESCRIPT

cat > "$TMP_DIR/stop.applescript" <<APPLESCRIPT
on run
  try
    set message to do shell script "/bin/bash " & quoted form of "$SCRIPT_DIR/stop-ledger-ui-bg.sh"
    display notification message with title "个人账本"
  on error errMsg number errNum
    display alert "停止个人账本失败" message errMsg
  end try
end run
APPLESCRIPT

osacompile -o "$OPEN_APP" "$TMP_DIR/open.applescript"
osacompile -o "$STOP_APP" "$TMP_DIR/stop.applescript"

cp "$TMP_DIR/open.icns" "$OPEN_APP/Contents/Resources/AppIcon.icns"
cp "$TMP_DIR/stop.icns" "$STOP_APP/Contents/Resources/AppIcon.icns"

OPEN_PLIST="$OPEN_APP/Contents/Info.plist"
set_plist "$OPEN_PLIST" CFBundleName string "个人账本"
set_plist "$OPEN_PLIST" CFBundleDisplayName string "个人账本"
set_plist "$OPEN_PLIST" CFBundleIdentifier string "com.victor.personal-ledger.open"
set_plist "$OPEN_PLIST" CFBundleShortVersionString string "1.0"
set_plist "$OPEN_PLIST" CFBundleVersion string "1"
set_plist "$OPEN_PLIST" CFBundleIconFile string "AppIcon"
set_plist "$OPEN_PLIST" LSMinimumSystemVersion string "13.0"
set_plist "$OPEN_PLIST" LSApplicationCategoryType string "public.app-category.finance"
set_plist "$OPEN_PLIST" NSHighResolutionCapable bool true

STOP_PLIST="$STOP_APP/Contents/Info.plist"
set_plist "$STOP_PLIST" CFBundleName string "停止个人账本"
set_plist "$STOP_PLIST" CFBundleDisplayName string "停止个人账本"
set_plist "$STOP_PLIST" CFBundleIdentifier string "com.victor.personal-ledger.stop"
set_plist "$STOP_PLIST" CFBundleShortVersionString string "1.0"
set_plist "$STOP_PLIST" CFBundleVersion string "1"
set_plist "$STOP_PLIST" CFBundleIconFile string "AppIcon"
set_plist "$STOP_PLIST" LSMinimumSystemVersion string "13.0"
set_plist "$STOP_PLIST" LSApplicationCategoryType string "public.app-category.finance"
set_plist "$STOP_PLIST" NSHighResolutionCapable bool true

codesign --force --deep --sign - "$OPEN_APP" >/dev/null 2>&1 || true
codesign --force --deep --sign - "$STOP_APP" >/dev/null 2>&1 || true

echo "已生成：$OPEN_APP"
echo "已生成：$STOP_APP"
