#!/usr/bin/env bash
# SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99>
# SPDX-License-Identifier: GPL-3.0-only

# Register this specific build with the current user's desktop, without root.
set -euo pipefail
root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
data=${XDG_DATA_HOME:-"$HOME/.local/share"}
id=io.github.mihawk99.MiFTP
icon="$data/icons/hicolor/256x256/apps/$id.png"
scalable="$data/icons/hicolor/scalable/apps/$id.svg"
entry="$data/applications/$id.desktop"

if [[ ! -f "$root/miftp" || ! -s "$root/miftp" || ! -x "$root/miftp" ]]; then
    printf '%s\n' 'Build MiFTP first with blood build --opt 3 -o miftp' >&2
    exit 1
fi
if [[ $data != /* || $data == *$'\n'* || $root == *$'\n'* ]]; then
    printf '%s\n' 'An absolute data directory and a single-line project path are required.' >&2
    exit 1
fi
# A directory at a file destination would silently nest the new file.
for target in "$icon" "$scalable" "$entry" "$root/MiFTP.desktop"; do
    if [[ -d "$target" ]]; then
        printf 'Expected a file, found a directory: %s\n' "$target" >&2
        exit 1
    fi
done
for asset in butterfly.png tide.png miftp.png miftp.svg; do
    if [[ ! -f "$root/assets/sol/$asset" || ! -r "$root/assets/sol/$asset" || ! -s "$root/assets/sol/$asset" ]]; then
        printf 'Missing or unreadable artwork: assets/sol/%s\n' "$asset" >&2
        exit 1
    fi
done

# A desktop entry parses backslashes twice and uses percent for field codes.
path=$(printf '%s' "$root/miftp" | sed -e 's/\\/\\\\\\\\/g' -e 's/["$`]/\\\\&/g' -e 's/%/%%/g')
command="\"$path\" gui"
if [[ $root == *%* ]]; then
    # GIO checks the executable before expanding %% to %. Keep the path as
    # a separate argument to a fixed command, never part of the shell code.
    prefix='/bin/sh -c "exec \\"\\$0\\" gui" '
    command="$prefix\"$path\""
fi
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
GenericName[fr]=Client FTP
Comment=Browse and transfer files over FTP, FTPS and SFTP
Comment[fr]=Parcourir et transférer des fichiers via FTP, FTPS et SFTP
Exec=$command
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
