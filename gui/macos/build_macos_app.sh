#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
OUT_APP="${1:-$ROOT_DIR/yigitzra1n.app}"
VER="7.5.6"
[[ -f "$ROOT_DIR/VERSION" ]] && VER="$(tr -d '[:space:]' < "$ROOT_DIR/VERSION" 2>/dev/null || echo 7.5.6)"

TMP_BUILD="$(mktemp -d /tmp/yg_macgui.XXXXXX)"
trap 'rm -rf "$TMP_BUILD"' EXIT
STAGE_APP="$TMP_BUILD/yigitzra1n.app"

mkdir -p "$STAGE_APP/Contents/MacOS" "$STAGE_APP/Contents/Resources"

python3 - "$ROOT_DIR" "$STAGE_APP/Contents/Resources" <<'PY'
import sys, tempfile, subprocess
from pathlib import Path

root = Path(sys.argv[1])
res_dir = Path(sys.argv[2])
sys.path.insert(0, str(root / "scripts"))
import build_yigitzra1n_app as bapp

with tempfile.TemporaryDirectory(prefix="yg_icon_") as td_s:
    td = Path(td_s)
    bapp.generate_logo_and_icons(root / "src/bootlogo_data.h", td)
    (root / "gui/ui/logo.png").write_bytes((td / "yigitzra1n_logo.png").read_bytes())
    icon1024 = td / "AppIcon1024x1024.png"
    iconset = td / "AppIcon.iconset"
    iconset.mkdir()
    for sz, name in (
        (16, "icon_16x16.png"),
        (32, "icon_16x16@2x.png"),
        (32, "icon_32x32.png"),
        (64, "icon_32x32@2x.png"),
        (128, "icon_128x128.png"),
        (256, "icon_128x128@2x.png"),
        (256, "icon_256x256.png"),
        (512, "icon_256x256@2x.png"),
        (512, "icon_512x512.png"),
        (1024, "icon_512x512@2x.png"),
    ):
        subprocess.run(
            ["sips", "-z", str(sz), str(sz), str(icon1024), "--out", str(iconset / name)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    (root / "gui/ui/icon.png").write_bytes((iconset / "icon_256x256.png").read_bytes())
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(res_dir / "AppIcon.icns")], check=True)
PY

cat > "$STAGE_APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>en</string>
  <key>CFBundleExecutable</key>
  <string>yigitzra1n</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>com.yigitz.yigitzra1n.desktop</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>yigitzra1n</string>
  <key>CFBundleDisplayName</key>
  <string>yigitzra1n</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${VER}</string>
  <key>CFBundleVersion</key>
  <string>${VER}</string>
  <key>LSMinimumSystemVersion</key>
  <string>11.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSDesktopFolderUsageDescription</key>
  <string>yigitzra1n may read IPA or boot block files you select from Desktop.</string>
  <key>NSDownloadsFolderUsageDescription</key>
  <string>yigitzra1n may read IPSW, IPA or boot block files you select from Downloads.</string>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
</dict>
</plist>
EOF

PAYLOAD_DIR="$STAGE_APP/Contents/Resources/payload"
rm -rf "$PAYLOAD_DIR"
mkdir -p "$PAYLOAD_DIR/tools/host_bin" "$PAYLOAD_DIR/gui"
for it in yigitzra1n.sh VERSION LICENSE README.md UPDATES.md config entitlements scripts src targets; do
  [[ -e "$ROOT_DIR/$it" ]] && ditto --norsrc "$ROOT_DIR/$it" "$PAYLOAD_DIR/$it"
done
ditto --norsrc "$ROOT_DIR/gui/ui" "$PAYLOAD_DIR/gui/ui"
for hb in Kernel64Patcher iBootpatch2 img4; do
  [[ -f "$ROOT_DIR/tools/host_bin/$hb" ]] && cp -p "$ROOT_DIR/tools/host_bin/$hb" "$PAYLOAD_DIR/tools/host_bin/$hb"
done
if [[ -d "$ROOT_DIR/tools/host_bin/macos-universal" ]]; then
  ditto --norsrc "$ROOT_DIR/tools/host_bin/macos-universal" "$PAYLOAD_DIR/tools/host_bin/macos-universal"
fi
find "$PAYLOAD_DIR" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "$PAYLOAD_DIR" -name "*.pyc" -delete 2>/dev/null || true
rm -rf "$PAYLOAD_DIR/targets/d111_ios26/build" "$PAYLOAD_DIR/targets/d111_ios18/build" 2>/dev/null || true

SDK_FLAGS=()
for cand in \
  /Library/Developer/CommandLineTools/SDKs/MacOSX26.5.sdk \
  /Library/Developer/CommandLineTools/SDKs/MacOSX26.sdk; do
  if [[ -d "$cand" ]]; then
    SDK_FLAGS=(-isysroot "$cand")
    break
  fi
done

clang -fobjc-arc -O2 -Wall -Wextra "${SDK_FLAGS[@]}" -target arm64-apple-macos11.0 \
  -framework Cocoa -framework WebKit \
  "$ROOT_DIR/gui/macos/main.m" -o "$TMP_BUILD/yigitzra1n_arm64"

clang -fobjc-arc -O2 -Wall -Wextra "${SDK_FLAGS[@]}" -target x86_64-apple-macos11.0 \
  -framework Cocoa -framework WebKit \
  "$ROOT_DIR/gui/macos/main.m" -o "$TMP_BUILD/yigitzra1n_x86_64"

lipo -create -output "$STAGE_APP/Contents/MacOS/yigitzra1n" \
  "$TMP_BUILD/yigitzra1n_arm64" "$TMP_BUILD/yigitzra1n_x86_64"
chmod 755 "$STAGE_APP/Contents/MacOS/yigitzra1n"
SIGN_ID="${YIGITZRA1N_CODESIGN_ID:--}"
xattr -cr "$STAGE_APP" 2>/dev/null || true
codesign --force --deep --sign "$SIGN_ID" "$STAGE_APP"
codesign --verify --deep --strict "$STAGE_APP"

rm -rf "$OUT_APP"
ditto --norsrc --noextattr --noqtn --noacl "$STAGE_APP" "$OUT_APP"
xattr -cr "$OUT_APP" 2>/dev/null || true
codesign --force --deep --sign "$SIGN_ID" "$OUT_APP"
codesign --verify --deep --strict "$OUT_APP"

echo "[+] Built universal macOS yigitzra1n.app -> $OUT_APP"
du -sh "$OUT_APP"
