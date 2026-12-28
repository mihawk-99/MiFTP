<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

<h1 align="center">
  <img src="docs/artwork/miftp.webp" width="100%" alt="MiFTP">
</h1>

<p align="center">
  <a href="https://github.com/anomalyco/blood"><img src="docs/artwork/badges/blood.svg" alt="Programming language — Blood"></a>
  <a href="docs/linux.md#build-and-install"><img src="docs/artwork/badges/platform.svg" alt="Platform — Linux"></a>
  <a href="#your-first-transfer"><img src="docs/artwork/badges/controls.svg" alt="Controls — Drag and drop"></a>
  <a href="#the-transfer-queue"><img src="docs/artwork/badges/transfers.svg" alt="Transfer 1 to 128 files at once"></a>
  <a href="LICENSE"><img src="docs/artwork/badges/license.svg" alt="License — GNU GPL v3 only"></a>
</p>

<p align="center">
  <strong>A free, open-source FTP, FTPS and SFTP client for Linux</strong><br>
  Created by <a href="https://github.com/mihawk-99">mihawk-99</a> &nbsp;·&nbsp; <a href="https://x.com/Mihawk9_9">@Mihawk9_9 on X</a>
</p>

<p align="center">
  <a href="README.fr.md" lang="fr">Français</a> &nbsp;·&nbsp;
  <a href="docs/linux.md#build-and-install">Linux setup</a> &nbsp;·&nbsp;
  <a href="#your-first-transfer">First transfer</a> &nbsp;·&nbsp;
  <a href="#the-transfer-queue">Transfer queue</a> &nbsp;·&nbsp;
  <a href="#common-questions">Common questions</a> &nbsp;·&nbsp;
  <a href="docs/desktop.md">Desktop guide</a>
</p>

MiFTP puts **your local files on the left** and **the server’s files on the right**. Drag the selected `backup.zip` into **Downloads** to save a copy on your computer. The original stays on the server.

<a href="docs/sol.png">
  <img src="docs/sol.png" width="100%" alt="MiFTP with the local Downloads folder on the left, backup.zip selected on the server on the right, and the transfer queue below.">
</a>

<p align="center">
  <a href="docs/sol.png">Sol blue</a> &nbsp;·&nbsp;
  <a href="docs/classic.png">Classic light</a> &nbsp;·&nbsp;
  <a href="docs/progress.png">Transfers in progress</a>
</p>

## Your first transfer

Follow the [Linux setup guide](docs/linux.md#build-and-install), then open **MiFTP** from your applications menu.

1. **Connect.** Choose **FTP**, **FTPS** or **SFTP** from the protocol menu to the right of **Quickconnect**. Enter the host, login details and port your provider gave you, then click **Quickconnect**. [Connection help](docs/desktop.md#connect)
2. **Open a folder on each side.** Double-click a folder under **Local site** on your computer and another under **Remote site** on the server.
3. **Drag a file or folder.** Drag left to right to **upload**, or right to left to **download**. Finished copies appear under **Successful transfers**.

> [!TIP]
> MiFTP remembers your last connection. Click **Quickconnect** to return and enter your password if asked. To save several servers, open [Site Manager](docs/manager.png) with <kbd>Ctrl</kbd> + <kbd>S</kbd>.

## The transfer queue

Keep browsing while files copy. The queue at the bottom shows [progress and speed for each file](docs/progress.png).

| Task | What to do |
|---|---|
| Copy several files | <kbd>Ctrl</kbd> + click to pick files or <kbd>Shift</kbd> + click for a range. Drag the selection. |
| Select a range with the mouse | Drag down the **Filesize** column. Then drag a selected **filename** to the other side. |
| Find a file | Click inside a file list and type the first letters of its name. Repeat one letter to cycle through matches. |
| Find a transfer | Type part of its name in [Search transfers](docs/queue-filter.png). |
| Pause one file | Click pause on its row. If you started a folder transfer, [expand the folder](docs/child-controls.png) first. Other files keep moving. |
| Resume after closing | Reopen MiFTP and reconnect to the same account. |
| Retry failed files | Open **Failed transfers** and choose **Retry all**. |

**Copying thousands of small files?** MiFTP copies up to 16 files at once by default. Before starting, connect and open **Transfer → [Transfer settings](docs/settings.png)**. Choose **[Find optimized settings](docs/desktop.md#find-optimized-settings)** or set **Maximum simultaneous transfers** to a number from 1 to 128.

**Need more room for long names?** Drag the middle divider. Double-click it to give both sides the same width. Hover over a shortened name to read it in full.

## Schedule a copy

To start later, select the files and press <kbd>Ctrl</kbd> + <kbd>J</kbd>. [Pick a time or a delay](docs/schedule.png), then click **Schedule**.

To copy new files regularly, open both folders and choose **Transfer → [Recurring sync…](docs/repeat.png)**. Pick a direction and interval, leave **New only** on to keep existing copies, then choose **Save and run**.

Keep MiFTP open with the server connected in the active tab. To review differences before copying, open the [folder comparison](docs/sync.md) with <kbd>Ctrl</kbd> + <kbd>Shift</kbd> + <kbd>S</kbd>.

## Common questions

<details>
<summary><strong>What if the file already exists?</strong></summary>

Choose **Rename / keep both** to give the incoming copy a numbered name. **Skip existing** leaves the destination untouched. Choose **Replace** only if you want to overwrite the existing file.

</details>

<details>
<summary><strong>Can I import my FileZilla sites?</strong></summary>

Yes. Open **Site Manager → Import**, choose your FileZilla XML file and [review the list](docs/import-sites.png). Passwords stay out of the import. [See which connections are supported](docs/desktop.md#import-and-export-sites).

</details>

<details>
<summary><strong>Can I drag files into Dolphin?</strong></summary>

Yes. Drag files from **Remote site** into a local Dolphin folder. For other file managers, right-click the selection, choose **Prepare desktop copy** and wait for **Desktop copy ready** before dragging. [More about desktop drops](docs/desktop.md#move-copy-and-delete).

</details>

<details>
<summary><strong>Why can’t I connect to the server?</strong></summary>

Check the server address, port and connection type against the details your provider or administrator gave you. The message log above the folders shows what went wrong. [Check your connection settings](docs/desktop.md#connect).

</details>

<p align="center"><img src="docs/artwork/butterfly-line.svg" width="100%" alt=""></p>

<p align="center">
  <a href="docs/desktop.md#work-with-files">Shortcuts</a> &nbsp;·&nbsp;
  <a href="https://github.com/mihawk-99/MiFTP/issues">Report a problem</a> &nbsp;·&nbsp;
  <a href="assets/sol/README.md">Artwork</a> &nbsp;·&nbsp;
  <a href="LICENSE">GNU GPL v3</a><br>
  © 2026 <a href="https://github.com/mihawk-99">Mihawk</a>
</p>
