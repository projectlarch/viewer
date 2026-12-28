#!/usr/bin/env bash
# Installs Viewer for the current user.
#   ./install.sh              install
#   ./install.sh --uninstall  remove
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
share="${XDG_DATA_HOME:-$HOME/.local/share}"
lib="$share/larch-viewer"
bin="$HOME/.local/bin/larch-viewer"
desktop="$share/applications/org.larchos.Viewer.desktop"
icon="$share/icons/hicolor/scalable/apps/org.larchos.Viewer.svg"

if [[ "${1:-}" == "--uninstall" ]]; then
    rm -rf "$lib" "$bin" "$desktop" "$icon"
    update-desktop-database "$share/applications" 2>/dev/null || true
    echo "Removed Viewer."
    exit 0
fi

mkdir -p "$lib" "$(dirname "$bin")" "$(dirname "$desktop")" "$(dirname "$icon")"
rm -rf "$lib/larch_viewer"
cp -r "$here/larch_viewer" "$lib/"
find "$lib" -name __pycache__ -prune -exec rm -rf {} +
cat > "$bin" <<SH
#!/bin/sh
exec python3 -I -c 'import sys; sys.path.insert(0, "$lib"); from larch_viewer.app import main; sys.exit(main())' "\$@"
SH
chmod +x "$bin"
sed "s|^Exec=larch-viewer|Exec=\"$bin\"|" "$here/data/org.larchos.Viewer.desktop" > "$desktop"
install -m 644 "$here/larch_viewer/icons/hicolor/scalable/apps/org.larchos.Viewer.svg" "$icon"
update-desktop-database "$share/applications" 2>/dev/null || true
echo "Installed. Launch \"Viewer\" from the app grid, or run: larch-viewer FILE"
