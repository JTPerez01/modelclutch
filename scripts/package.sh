#!/bin/bash
# Run via make dmg. All build tools stay in the local, ignored packaging environment.
set -euo pipefail
python=.build/packaging/bin/python
if [[ ! -x "$python" ]]; then
    echo "Create .build/packaging and install the packaging requirements. See README.md." >&2
    exit 1
fi
identity=${SIGN_IDENTITY:--}
work=$(mktemp -d "$PWD/.build/package.XXXXXX")
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/image"
app="$work/image/ModelClutch.app"
ditto .build/ModelClutch.app "$app"
contents="$app/Contents"
mkdir -p "$contents/Helpers"
rm "$contents"/Resources/*.py

pyflags=()
signflags=(--force --sign "$identity")
if [[ "$identity" != "-" ]]; then
    pyflags+=(--codesign-identity "$identity")
    signflags+=(--options runtime --timestamp)
fi
"$python" -m PyInstaller --clean --noconfirm --log-level WARN --onedir --windowed \
    --name ModelClutchHelper --osx-bundle-identifier com.jtperez.modelclutch.helper \
    --distpath "$work/dist" --workpath "$work/work" --specpath "$work" \
    ${pyflags[@]+"${pyflags[@]}"} "$PWD/control.py"
helper="$contents/Helpers/ModelClutchHelper.app"
ditto "$work/dist/ModelClutchHelper.app" "$helper"
plutil -replace LSBackgroundOnly -bool YES "$helper/Contents/Info.plist"
codesign "${signflags[@]}" "$helper"
license=$("$python" -c 'import sysconfig; print(sysconfig.get_path("stdlib") + "/LICENSE.txt")')
cp "$license" "$contents/Resources/Python-LICENSE.txt"
bootloader_license=$("$python" -c 'from importlib.metadata import files; print(next(f.locate() for f in files("PyInstaller") if f.name == "COPYING.txt"))')
cp "$bootloader_license" "$contents/Resources/PyInstaller-COPYING.txt"
codesign "${signflags[@]}" "$app"
codesign --verify --deep --strict "$app"
ln -s /Applications "$work/image/Applications"
dmg=".build/ModelClutch-$(uname -m).dmg"
hdiutil create -ov -format UDZO -volname ModelClutch -srcfolder "$work/image" "$dmg"
if [[ "$identity" != "-" ]]; then
    codesign --force --timestamp --sign "$identity" "$dmg"
fi
hdiutil verify "$dmg"
(cd .build && shasum -a 256 "${dmg##*/}" > "${dmg##*/}.sha256")
echo "Built $dmg and $dmg.sha256"
