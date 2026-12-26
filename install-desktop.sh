#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

# Register this specific build with the current user's desktop, without root.
set -euo pipefail
root=$(cd -- "$(dirname -- "$0")" && pwd -P)
data=${XDG_DATA_HOME:-"$HOME/.local/share"}
id=io.github.mihawk99.MiFTP
icon="$data/icons/hicolor/256x256/apps/$id.png"
scalable="$data/icons/hicolor/scalable/apps/$id.svg"
entry="$data/applications/$id.desktop"

if [[ ! -x "$root/miftp" ]]; then
    printf '%s\n' 'Build MiFTP first with blood build --opt 3 -o miftp' >&2
    exit 1
fi
if [[ $data != /* || $data == *$'\n'* || $root == *$'\n'* ]]; then
    printf '%s\n' 'An absolute data directory and a single-line project path are required.' >&2
    exit 1
fi

# A desktop entry parses backslashes twice and uses percent for field codes.
path=$(printf '%s' "$root/miftp" | sed -e 's/\\/\\\\\\\\/g' -e 's/["$`]/\\\\&/g' -e 's/%/%%/g')
# Absolute PNG paths work even in a running Plasma process that cached
# a missing themed icon before this build was installed.
icon_path=$(printf '%s' "$icon" | sed -e 's/\\/\\\\/g')
launcher=$(mktemp -d)
trap 'rm -f -- "$launcher/$id.desktop" && rmdir -- "$launcher"' EXIT
cat > "$launcher/$id.desktop" <<EOF
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only
[Desktop Entry]
Type=Application
Name=MiFTP
GenericName=FTP client
Comment=Browse local and remote files and transfer them over FTP
Exec="$path" gui
Icon=$icon_path
StartupWMClass=$id
Terminal=false
Categories=Network;FileTransfer;
EOF

if command -v desktop-file-validate >/dev/null; then
    desktop-file-validate "$launcher/$id.desktop"
fi
install -Dm644 "$root/assets/sol/miftp.svg" "$scalable"
install -Dm644 "$root/assets/sol/miftp.png" "$icon"
install -Dm644 "$launcher/$id.desktop" "$entry"
install -m755 "$launcher/$id.desktop" "$root/MiFTP.desktop"
touch "$data/icons/hicolor"
if [[ ${XDG_CURRENT_DESKTOP:-} == *KDE* ]] && command -v kbuildsycoca6 >/dev/null; then
    kbuildsycoca6 >/dev/null
fi
printf 'Installed %s\n' "$entry"
