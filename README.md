<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

<h1 align="center">
  <img src="docs/artwork/miftp.webp" width="100%" alt="MiFTP">
</h1>

<p align="center">
  <a href="docs/linux.md#build-and-install"><img src="docs/artwork/badges/platform.svg" alt="Platform — Linux"></a>
  <a href="#your-first-transfer"><img src="docs/artwork/badges/controls.svg" alt="Controls — Drag and drop"></a>
  <a href="#the-transfer-queue"><img src="docs/artwork/badges/transfers.svg" alt="Transfer 1 to 128 files at once"></a>
  <a href="LICENSE"><img src="docs/artwork/badges/license.svg" alt="License — GNU GPL v3 only"></a>
</p>

<p align="center">
  <strong>A free, open-source FTP app for Linux</strong><br>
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

MiFTP shows **your PC on the left** and **your PS5 or server on the right**. To save a copy of the backup shown below, drag `backup.zip` into **Downloads** on the left. The original stays on your PS5.

<a href="docs/sol.png">
  <img src="docs/sol.png" width="100%" alt="MiFTP connected to a PS5. Local site on the left shows three selected files. Remote site on the right shows the folders in /data. The transfer queue sits below both.">
</a>

<p align="center">
  <a href="docs/sol.png">Sol blue</a> &nbsp;·&nbsp;
  <a href="docs/classic.png">Classic light</a> &nbsp;·&nbsp;
  <a href="docs/progress.png">Transfers in progress</a>
</p>

## Your first transfer

Follow the [Linux setup guide](docs/linux.md#build-and-install), then open **MiFTP** from your applications menu.

1. **Connect.** Enter the server address in **Host**. Add the port, username and password if required, then click **Quickconnect**.
2. **Open a folder on each side.** Double-click folders under **Local site** on your PC and **Remote site** on the other device.
3. **Drag a file or folder.** Drag left to right to **upload**, or right to left to **download**. Finished copies appear under **Successful transfers**.

> [!TIP]
> **Connecting to a PS5?** Start `ftpsrv` on the console and connect your PC to the same trusted network. With the default settings, enter just the console’s IP address in **Host** and click **Quickconnect**. MiFTP signs in anonymously on port `2121` and opens `/data`.

MiFTP remembers your last connection. Next time, click **Quickconnect** and enter your password if asked. For [FTPS or SFTP](docs/desktop.md#connect), open **Site Manager** with <kbd>Ctrl</kbd> + <kbd>S</kbd>.

## The transfer queue

Keep browsing while files copy. The queue at the bottom shows [progress and speed for each file](docs/progress.png).

| Task | What to do |
|---|---|
| Copy several files | <kbd>Ctrl</kbd> + click to pick files or <kbd>Shift</kbd> + click for a range. Drag the selection. |
| Find a transfer | Type part of its name in [Search transfers](docs/queue-filter.png). |
| Pause one file | [Expand the folder](docs/child-controls.png) and click pause beside the file. The others keep going. |
| Resume after closing | Reopen MiFTP and reconnect to the same account. |
| Retry failed files | Open **Failed transfers** and choose **Retry all**. |

**Copying thousands of small files?** MiFTP copies up to 16 files at once by default. Before starting, connect and open **Transfer → [Transfer settings](docs/settings.png)**. Choose **[Find optimized settings](docs/desktop.md#find-optimized-settings)** or set **Maximum simultaneous transfers** to a number from 1 to 128.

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

Yes. Drag it from **Remote site** into a local Dolphin folder. For other file managers, right-click the selection, choose **Prepare desktop copy** and wait for **Desktop copy ready** before dragging. [More about desktop drops](docs/desktop.md#move-copy-and-delete).

</details>

<details>
<summary><strong>Why won’t my device connect?</strong></summary>

Check that the server is running and that **Host** and **Port** match what it shows. For a PS5, check that both devices are on the same network. The message log above the folders shows what went wrong. [Check your connection settings](docs/desktop.md#connect).

</details>

<p align="center"><img src="docs/artwork/butterfly-line.svg" width="100%" alt=""></p>

<p align="center">
  <a href="docs/desktop.md#work-with-files">Shortcuts</a> &nbsp;·&nbsp;
  <a href="https://github.com/mihawk-99/MiFTP/issues">Report a problem</a> &nbsp;·&nbsp;
  <a href="assets/sol/README.md">Artwork</a> &nbsp;·&nbsp;
  <a href="LICENSE">GNU GPL v3</a><br>
  © 2026 <a href="https://github.com/mihawk-99">Mihawk</a>
</p>
