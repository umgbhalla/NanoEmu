#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
binary="$PWD/../../emulator/vendor/qemu-9.1.2/build/qemu-system-arm"
test -x "$binary"
stage=$(mktemp -d "$PWD/.package.XXXXXX")
trap 'rm -rf "$stage"' EXIT
app="$stage/NanoEmu-fixed.app"
ditto NanoEmu.app "$app"
find "$app" -type f -name '*:com.apple.provenance' -delete
qemu="$app/Contents/MacOS/qemu-system-arm"
cp "$binary" "$qemu"
chmod u+w "$qemu"
bundle_deps() {
    local file=$1 dep leaf library
    while IFS= read -r dep; do
        leaf=${dep##*/}
        library="$app/Contents/Frameworks/$leaf"
        if [ ! -f "$library" ]; then
            cp -L "$dep" "$library"
            chmod u+w "$library"
            install_name_tool -id "@executable_path/../Frameworks/$leaf" "$library"
            bundle_deps "$library"
            codesign --force -s - "$library"
        fi
        install_name_tool -change "$dep" "@executable_path/../Frameworks/$leaf" "$file"
    done < <(otool -L "$file" | awk 'NR>1 && $1 ~ /^\/opt\/homebrew\// {print $1}')
}
bundle_deps "$qemu"
cat > "$app/Contents/MacOS/NanoEmu" <<'LAUNCHER'
#!/bin/bash
set -eu
cd "$(dirname "$0")/../../.."
exec ./run-window.sh
LAUNCHER
chmod +x "$app/Contents/MacOS/NanoEmu"
sed 's/@VERSION@/1.3.0/g' ../../emulator/macos/Info.plist.in > "$app/Contents/Info.plist"
codesign --force -s - "$qemu"
"$qemu" --version
codesign --verify "$qemu"
for library in "$app/Contents/Frameworks/"*.dylib; do
    codesign --force -s - "$library"
done
codesign --force -s - "$app"
codesign --verify "$app"
# Keep the last verified bundle if packaging fails.
if [ -d NanoEmu-fixed.app ]; then
    mv NanoEmu-fixed.app "$stage/previous.app"
fi
mv "$app" NanoEmu-fixed.app
