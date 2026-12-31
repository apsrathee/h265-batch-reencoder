#!/usr/bin/env bash
# Adds the "h265er" command and a menu entry for this user. No root needed.
# To remove both: ./install.sh --remove
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
bin="$HOME/.local/bin/h265er"
entry="$HOME/.local/share/applications/h265er.desktop"
icon="$HOME/.local/share/icons/hicolor/scalable/apps/h265er.svg"

if [[ "${1:-}" == --remove ]]; then
    rm -f "$bin" "$entry" "$icon"
    echo "Removed."
    exit
fi
if [[ -e "$bin" && ! -L "$bin" ]]; then
    echo "$bin exists and isn't ours. Nothing was changed." >&2
    exit 1
fi
mkdir -p "$(dirname "$bin")" "$(dirname "$entry")" "$(dirname "$icon")"
ln -sfn "$here/h265er" "$bin"
cp "$here/app/icon.svg" "$icon"
# In a desktop entry, these characters need escaping inside quotes, and % is a code.
path="$(printf '%s' "$here/h265er" | sed 's/[\\"`$]/\\\\&/g; s/%/%%/g')"
cat > "$entry" <<EOF
[Desktop Entry]
Type=Application
Name=h265er
GenericName=Video converter
Comment=Make videos smaller. Originals stay safe.
Exec=python3 "$path" %f
Icon=h265er
Terminal=false
Categories=AudioVideo;Video;
Keywords=h265;hevc;video;convert;compress;
MimeType=inode/directory;
EOF
echo "Done. Open h265er from the menu, or type: h265er"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "Note: ~/.local/bin isn't in your PATH." ;; esac
