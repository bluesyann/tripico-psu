#!/usr/bin/env bash
#
# Build a standalone AppImage of the TriPico PSU host application.
#
#   ./build_appimage.sh
#
# Produces: dist/TriPico_PSU-<arch>.AppImage
#
# Requirements on the build machine:
#   sudo apt install python3-venv python3-tk python3-dev file wget
#
# Portability note: glibc is NOT bundled. Build on the *oldest* Debian you
# intend to support; a binary built on Debian 13 will not run on Debian 12.
#
set -euo pipefail

SOFTWARE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SOFTWARE_DIR"

APP_NAME="tripico-psu"
APP_DIR="$SOFTWARE_DIR/build/AppDir"
BUILD_VENV="$SOFTWARE_DIR/build/venv"
ARCH="$(uname -m)"
ICON_SOURCE="$SOFTWARE_DIR/../docs/pictures/gui.png"

log() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- checks ----
python3 -c 'import tkinter' 2>/dev/null \
    || die "python3-tk is missing. Run: sudo apt install python3-tk"

# ------------------------------------------------------- build virtualenv ----
# --system-site-packages is required so the system _tkinter is visible.
if [ ! -d "$BUILD_VENV" ]; then
    log "Creating build virtualenv"
    python3 -m venv --system-site-packages "$BUILD_VENV"
fi

log "Installing dependencies"
"$BUILD_VENV/bin/pip" install --upgrade pip >/dev/null
"$BUILD_VENV/bin/pip" install -r requirements.txt pyinstaller

# ------------------------------------------------------------ pyinstaller ----
log "Running PyInstaller (onedir)"
rm -rf "$SOFTWARE_DIR/dist/$APP_NAME"
"$BUILD_VENV/bin/pyinstaller" --noconfirm --clean "$APP_NAME.spec"

[ -x "$SOFTWARE_DIR/dist/$APP_NAME/$APP_NAME" ] \
    || die "PyInstaller did not produce dist/$APP_NAME/$APP_NAME"

# --------------------------------------------------------------- app dir ----
log "Assembling AppDir"
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR/usr/bin"

# The onedir output becomes usr/bin so the binary sits next to its libraries.
cp -a "$SOFTWARE_DIR/dist/$APP_NAME/." "$APP_DIR/usr/bin/"

install -m 755 "$SOFTWARE_DIR/packaging/AppRun" "$APP_DIR/AppRun"
install -m 644 "$SOFTWARE_DIR/packaging/$APP_NAME.desktop" "$APP_DIR/$APP_NAME.desktop"
mkdir -p "$APP_DIR/usr/share/applications"
cp "$APP_DIR/$APP_NAME.desktop" "$APP_DIR/usr/share/applications/"

# Icon: appimagetool requires a top-level icon matching the desktop entry.
mkdir -p "$APP_DIR/usr/share/icons/hicolor/256x256/apps"
if [ -f "$ICON_SOURCE" ]; then
    cp "$ICON_SOURCE" "$APP_DIR/$APP_NAME.png"
else
    log "No icon found at $ICON_SOURCE, generating a placeholder"
    # 1x1 transparent PNG keeps appimagetool happy without extra tooling.
    printf '\211PNG\r\n\032\n\000\000\000\rIHDR\000\000\000\001\000\000\000\001\010\006\000\000\000\037\025\304\211\000\000\000\nIDATx\234c\000\001\000\000\005\000\001\r\n-\264\000\000\000\000IEND\256B`\202' \
        > "$APP_DIR/$APP_NAME.png"
fi
cp "$APP_DIR/$APP_NAME.png" "$APP_DIR/usr/share/icons/hicolor/256x256/apps/"

# ----------------------------------------------------------- appimagetool ----
TOOL="$SOFTWARE_DIR/build/appimagetool-$ARCH.AppImage"
if [ ! -x "$TOOL" ]; then
    log "Downloading appimagetool"
    wget -q -O "$TOOL" \
        "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage"
    chmod +x "$TOOL"
fi

log "Building AppImage"
mkdir -p "$SOFTWARE_DIR/dist"
OUTPUT="$SOFTWARE_DIR/dist/TriPico_PSU-$ARCH.AppImage"

# ARCH is read by appimagetool; --appimage-extract-and-run avoids needing FUSE.
ARCH="$ARCH" "$TOOL" --appimage-extract-and-run "$APP_DIR" "$OUTPUT"

log "Done: $OUTPUT"
printf '\nRun it with:\n  %s\n  %s run-yaml examples/npn_output_characteristics.yaml\n' \
    "$OUTPUT" "$OUTPUT"
