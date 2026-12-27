<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# Synchronize folders

Open the two folders to compare. Press **Ctrl+Shift+S**, choose a direction, and press **Enter** to compare. The preview includes subfolders and applies the same transfer exclusions to both sides. Hidden entries follow **Show hidden**. Changing that setting or the SHA-256 option clears the preview.

| Control | Files selected |
| --- | --- |
| **Two-way** or **1** | Files missing on either side and the newer version of a pair |
| **Update remote** or **2** | Local-only items and newer local files |
| **Update local** or **3** | Remote-only items and newer remote files |
| **New only** or **4** | Restrict the chosen direction to missing items. Existing files stay untouched. |

The preview never queues deletions. An empty selected folder creates a directory. A selected folder never grants permission to copy unselected children. Required parent directories are created for selected files.

## Review changes

**New**, **Updates** and **Conflicts** filter the rows in view. They leave the selection intact. The footer counts the entire selection, including rows outside the current view. It shows upload and download file counts and bytes, folders and replacements. The byte counts describe the selected files. Verification reads, retries and protocol overhead add network traffic.

Hover over a row or use the arrow keys to see the exact sizes and UTC timestamps. Click the row or press **Space** to cycle through available actions. This creates a custom selection. **Clear all** resets every row to Skip. Choosing a direction again rebuilds the suggestions.

**Upload all** and **Download all** explicitly choose one side for every eligible row, including conflicts and newer files on the other side. These commands clear **New only** and apply across all views. Check the replacement count before pressing **Queue selected** or **Ctrl+Enter**.

MiFTP blocks type conflicts, links and conflicting subtrees. Ambiguous timestamps or conflicting contents with no clear newer version require a manual decision. Two-way comparison uses current timestamps and has no previous version history. If both copies have changed since the last run, review proposed replacements. Use **New only** if clocks may disagree.

## Checks and limitations

With metadata comparison, files with equal sizes and equal valid UTC timestamps are treated as matches. FTP LIST servers can omit a trustworthy timestamp. Equal-size edits that preserve the reported timestamp may be invisible. For important work enable **Compare SHA-256**. It records hashes for each comparable regular file, including files present only on one side. Without XSHA256 the client must read remote files to hash them. This can be expensive over slow links.

The queue saves the preview evidence with each selected path. At batch start, MiFTP checks both directories. Before copying a file and again before publishing its staged replacement, it checks current file types, sizes, timestamps and local file identity. SHA-256 comparison adds content checks and transfer verification. A changed file, unexpected new destination or replaced folder stops the affected work. Compare again to review the current state. Other files may already have finished.

FTP provides no portable atomic compare-and-swap operation. A concurrent server writer can still change a name between the last check and the final rename. Avoid simultaneous writers on shared targets. These checks also depend on accurate server listings and timestamps.

## Recover an edited file

If the server copy changes or disappears during editing, MiFTP keeps the private local working copy and stops automatic uploads. **Copy local path** locates the working file. **Save a copy on server** writes a verified numbered sibling such as `notes (2).txt` without choosing the original for replacement. If another writer takes the new name during transfer, try again. The editor still tracks the original path and automatic uploads remain off. **Stop watching** retains the local file.

## Run the regression checks

Install Python with pyftpdlib. The graphical test also uses Xvfb, xauth and xdotool. Both tests run a private loopback FTP server with disposable files. The graphical run uses a temporary home and private X display.

```sh
python tests/sync_test.py
mkdir -p build
blood build --opt 2 -o build/sync-miftp
MIFTP_BIN=build/sync-miftp python tests/sync_test.py --gui
```

The tests cover queue restoration, changes after batch approval, same-size edits with restored timestamps, a file becoming a directory, late name collisions, conflict recovery and keyboard-driven previews. Set `MIFTP_SYNC_SCREEN` to a PNG path to capture the private preview with ImageMagick.
