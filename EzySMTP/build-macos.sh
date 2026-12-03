#!/bin/bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT_DIR"
VENV_DIR="$ROOT_DIR/.venv"
APP_NAME="EzySMTP"
DIST_DIR="$ROOT_DIR/dist"
APP_BUNDLE="$DIST_DIR/$APP_NAME.app"
STAGING_DIR="$ROOT_DIR/packaging/macos-dmg"
DMG_NAME="$APP_NAME-macOS.dmg"
DMG_PATH="$DIST_DIR/$DMG_NAME"

export EZYM_MAILER_API_BASE_URL="${EZYM_MAILER_API_BASE_URL:-http://15.206.161.73:8765}"
export EZYM_MAILER_BOOTSTRAP_API="${EZYM_MAILER_BOOTSTRAP_API:-0}"
export PYINSTALLER_CONFIG_DIR="$ROOT_DIR/.pyinstaller"

cleanup_paths() {
  export DIST_DIR ROOT_DIR STAGING_DIR APP_NAME
python3 - <<'PY'
import os
from pathlib import Path
import subprocess

app_name = os.environ["APP_NAME"]
paths = [
    Path(os.environ["ROOT_DIR"]) / "build",
    Path(os.environ["DIST_DIR"]) / f"{app_name}.app",
    Path(os.environ["DIST_DIR"]) / f"{app_name}-macOS.dmg",
    Path(os.environ["STAGING_DIR"]),
]
for path in paths:
    if path.exists():
        if path.is_dir():
            subprocess.run(["/bin/rm", "-rf", str(path)], check=True)
        else:
            path.unlink()
PY
}

if [ ! -d "$VENV_DIR" ]; then
  python3 -m venv "$VENV_DIR"
fi

source "$VENV_DIR/bin/activate"
python -m pip install --upgrade pip
pip install -r "$ROOT_DIR/requirements.txt"
pip install pyinstaller

cleanup_paths
mkdir -p "$PYINSTALLER_CONFIG_DIR"

pyinstaller \
  --noconfirm \
  --clean \
  --windowed \
  --name "$APP_NAME" \
  --icon "$ROOT_DIR/packaging/assets/EazyMailer.icns" \
  --add-data "$ROOT_DIR/packaging/assets/dictionary.txt.gz:assets" \
  --add-data "$ROOT_DIR/packaging/assets/names.json.gz:assets" \
  --add-data "$ROOT_DIR/packaging/assets/cities.json.gz:assets" \
  --collect-all PIL \
  --hidden-import PIL.Image \
  --exclude-module fastapi \
  --exclude-module starlette \
  --exclude-module uvicorn \
  --exclude-module pydantic \
  --exclude-module pydantic_core \
  --exclude-module pymysql \
  --exclude-module jwt \
  "$ROOT_DIR/main.py"

# HTML-to-image attachment rendering uses native macOS WebKit (WKWebView via
# pyobjc), not a bundled/downloaded Chromium -- see _render_html_to_jpg and
# _WebKitHtmlRenderer in main.py. fastapi/starlette/uvicorn/pydantic/PyMySQL/
# PyJWT only back the embedded local dev API server (backend/
# local_api_server.py), imported lazily and only reached when
# EZYM_MAILER_API_BASE_URL points at localhost, which a shipped build never
# does; excluding them here keeps them (and their own transitive deps, e.g.
# pydantic's opentelemetry/click pulls) out of the bundle entirely. Seal the
# bundle so Gatekeeper sees a consistent package.
codesign --force --deep --sign - "$APP_BUNDLE"
codesign --verify --deep --strict "$APP_BUNDLE"

mkdir -p "$STAGING_DIR"
cp -cR "$APP_BUNDLE" "$STAGING_DIR/"
ln -s /Applications "$STAGING_DIR/Applications"

export DMG_PATH
python3 - <<'PY'
import os
from pathlib import Path

path = Path(os.environ["DMG_PATH"])
if path.exists():
    path.unlink()
PY
hdiutil create \
  -volname "$APP_NAME" \
  -srcfolder "$STAGING_DIR" \
  -ov \
  -format UDZO \
  "$DMG_PATH"

(cd "$DIST_DIR" && shasum -a 256 "$DMG_NAME" > "$DMG_NAME.sha256")
echo "Build complete: $DMG_PATH and $DMG_PATH.sha256"
