#!/bin/bash
# Build SSTVMax.app and SSTVMax-<version>-mac-<arch>.dmg into dist/.
# Run from the repo root with the venv active:  packaging/build-mac.sh
set -euo pipefail
cd "$(dirname "$0")/.."

V=$(python -c "import sstvmax; print(sstvmax.__version__)")
ARCH=$(python -c "import platform; print(platform.machine())")      # arm64 or x86_64
echo "Building SSTVMax $V for $ARCH"

rm -rf build/SSTVMax dist/SSTVMax dist/SSTVMax.app
pyinstaller --noconfirm --clean --distpath dist --workpath build packaging/sstvmax-mac.spec

APP=dist/SSTVMax.app
codesign --verify --deep --strict "$APP"
plutil -extract NSMicrophoneUsageDescription raw "$APP/Contents/Info.plist" >/dev/null

echo "Self-test"
QT_QPA_PLATFORM=offscreen "$APP/Contents/MacOS/SSTVMax" --self-test
echo "Self-test passed"

# Disk image: the app plus a shortcut to Applications to drag it onto.
STAGE=build/dmg
rm -rf "$STAGE" && mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
cp LICENSE "$STAGE/LICENSE.txt"
ln -s /Applications "$STAGE/Applications"
DMG="dist/SSTVMax-$V-mac-$ARCH.dmg"
rm -f "$DMG"
hdiutil create -quiet -volname "SSTVMax $V" -srcfolder "$STAGE" -fs HFS+ -format UDZO "$DMG"
echo "Built $DMG"
