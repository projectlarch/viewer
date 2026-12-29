#!/usr/bin/env bash
# Packs Viewer as an AppImage in ./dist. Needs curl and file; no root, no container.
#
# The AppImage is "thin": it holds only Viewer and uses the system's Python, PyGObject, GTK 4,
# libadwaita, GStreamer and glycin, all part of Larch OS.
set -euo pipefail
cd "$(dirname "$0")/.."
for tool in curl file; do
    command -v "$tool" >/dev/null || { echo "$tool is needed to build the AppImage" >&2; exit 1; }
done

TOOL_URL=https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage
TOOL_SHA256=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
RUNTIME_URL=https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
RUNTIME_SHA256=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

id=org.larchos.Viewer
version=$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' larch_viewer/__init__.py)
[[ -n "$version" ]] || { echo "no VERSION in larch_viewer/__init__.py" >&2; exit 1; }
out="$PWD/dist/Viewer-$version-x86_64.AppImage"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/larch-viewer-build"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

fetch() { # url sha256 file
    if ! echo "$2  $3" | sha256sum -c --status 2>/dev/null; then
        curl -fsSL "$1" -o "$3"
        echo "$2  $3" | sha256sum -c --quiet
    fi
}
mkdir -p "$cache" dist
fetch "$TOOL_URL" "$TOOL_SHA256" "$cache/appimagetool"
fetch "$RUNTIME_URL" "$RUNTIME_SHA256" "$cache/runtime"
chmod +x "$cache/appimagetool"

app="$work/AppDir"
icons=usr/share/icons/hicolor/scalable/apps
mkdir -p "$app/usr/lib/larch-viewer" "$app/usr/share/applications" "$app/$icons"
cp -r larch_viewer "$app/usr/lib/larch-viewer/"
find "$app" -name __pycache__ -prune -exec rm -rf {} +
install -m 755 packaging/AppRun "$app/AppRun"
install -m 644 "data/$id.desktop" "$app/usr/share/applications/"
install -m 644 "larch_viewer/icons/hicolor/scalable/apps/$id.svg" "$app/$icons/"
# a real file, not a link: Sawmill 0.4.1 does not follow it and would lose the file types
install -m 644 "data/$id.desktop" "$app/"
ln -s "$icons/$id.svg" "$app/$id.svg"
ln -s "$id.svg" "$app/.DirIcon"

(cd "$work" && "$cache/appimagetool" --appimage-extract >/dev/null)   # works without FUSE
rm -f "$out"
ARCH=x86_64 "$work/squashfs-root/AppRun" --no-appstream --runtime-file "$cache/runtime" "$app" "$out"
(cd dist && sha256sum "${out##*/}" > SHA256SUMS)
ls -l dist
