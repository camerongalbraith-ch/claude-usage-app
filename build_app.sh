#!/bin/bash
# Builds "Claude Usage.app" and optionally installs it to /Applications.
set -euo pipefail

APP_NAME="Claude Usage"
DIST_APP="dist/${APP_NAME}.app"
INSTALL_PATH="/Applications/${APP_NAME}.app"
VENV_DIR=".venv-build"

echo "==> Creating build virtual environment…"
python3 -m venv "${VENV_DIR}"
source "${VENV_DIR}/bin/activate"

echo "==> Installing build dependencies…"
pip install --quiet setuptools py2app rumps requests

echo "==> Cleaning previous build…"
rm -rf build dist

echo "==> Building ${APP_NAME}.app…"
python3 setup.py py2app --quiet

deactivate

echo ""
echo "✓ Built: ${DIST_APP}"
echo ""

read -rp "Install to /Applications? [y/N] " answer
if [[ "${answer}" =~ ^[Yy]$ ]]; then
    if [ -d "${INSTALL_PATH}" ]; then
        echo "==> Removing existing installation…"
        rm -rf "${INSTALL_PATH}"
    fi
    cp -r "${DIST_APP}" /Applications/
    echo "✓ Installed to ${INSTALL_PATH}"
    echo ""
    echo "Launch it from Spotlight (Cmd+Space → 'Claude Usage') or:"
    echo "  open '${INSTALL_PATH}'"
else
    echo "Skipped install. To install manually:"
    echo "  cp -r '${DIST_APP}' /Applications/"
    echo ""
    echo "To run directly from the build folder:"
    echo "  open '${DIST_APP}'"
fi
