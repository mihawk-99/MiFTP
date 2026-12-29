<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

<h1 align="center">
  <img src="docs/artwork/miftp.webp" width="100%" alt="MiFTP">
</h1>

<p align="center">
  <strong>A free, open-source desktop client for FTP, FTPS and SFTP</strong><br>
  Manage multiple servers, transfer entire folders and pick up where you left off.
</p>

<p align="center">
  <a href="https://github.com/anomalyco/blood"><img src="docs/artwork/badges/blood.svg" alt="Written in Blood"></a>
  <a href="#your-first-transfer"><img src="docs/artwork/badges/controls.svg" alt="Drag and drop"></a>
  <a href="#the-transfer-queue"><img src="docs/artwork/badges/transfers.svg" alt="1 to 128 simultaneous transfers"></a>
  <a href="LICENSE"><img src="docs/artwork/badges/license.svg" alt="GNU GPL version 3 only"></a>
</p>

<p align="center">
  <a href="https://github.com/mihawk-99/MiFTP/releases"><strong>Download&nbsp;MiFTP</strong></a> &nbsp;·&nbsp;
  <a href="docs/packaging.md#choose-your-download">Choose&nbsp;your&nbsp;file</a> &nbsp;·&nbsp;
  <a href="#your-first-transfer">Quick&nbsp;start</a> &nbsp;·&nbsp;
  <a href="docs/desktop.md">User&nbsp;guide</a> &nbsp;·&nbsp;
  <a href="docs/benchmarks.md">Benchmarks</a> &nbsp;·&nbsp;
  <a href="README.fr.md" lang="fr">Français</a> &nbsp;·&nbsp;
  <a href="README.es.md" lang="es">Español</a>
</p>

<a href="docs/progress.png">
  <img src="docs/progress.png" width="100%" alt="MiFTP uploading a backup. The computer is on the left, the server is on the right, and three files in the queue show individual speeds and time remaining.">
</a>

<p align="center">
  <a href="docs/sol.png">Sol&nbsp;blue</a> &nbsp;·&nbsp;
  <a href="docs/classic.png">Classic&nbsp;light</a> &nbsp;·&nbsp;
  <a href="docs/manager.png">Site&nbsp;Manager</a> &nbsp;·&nbsp;
  <a href="docs/synchronize.png">Folder&nbsp;comparison</a> &nbsp;·&nbsp;
  <a href="docs/server-transfers.png">Server&nbsp;transfers</a> &nbsp;·&nbsp;
  <a href="docs/file-rules.png">File&nbsp;rules</a>
</p>

## Your first transfer

MiFTP puts **your computer on the left** and **the server on the right**. You can browse both sides while files transfer in the background.

Choose **View** to switch between English, French and Spanish. You can also enable [screen reader support](docs/desktop.md#screen-readers) there.

1. **Connect to a server.** Choose FTP, FTPS or SFTP beside **Quickconnect**. Enter the address, port and sign-in details from your provider, then click **Quickconnect**.
2. **Open your folders.** Choose a folder under **Local site** and another under **Remote site**. Hold <kbd>Ctrl</kbd> to select individual files or <kbd>Shift</kbd> to select a range.
3. **Drag to copy.** Drag right to upload or left to download. You can also [drag files from your file manager](docs/desktop.md#move-copy-and-delete) into **Remote site**. The originals stay in place. Choose [**Keep both**](docs/server-transfers.png) to give incoming files and folders a number when the name is taken.

MiFTP remembers your last successful connection. Use [Site Manager](docs/desktop.md#site-manager) to save more servers, choose a starting folder for each one and open them in [separate tabs](docs/tabs.png).

For FTP and FTPS, **Transfer → [Transfer type](docs/desktop.md#transfer-type)** lets you choose **Binary**, **Auto** or **ASCII**. Binary is the default and keeps every byte unchanged. Choose Auto to adapt line endings for common text files.

## Copy between servers

Open each server in its own tab. Select the files on the first server, drag them onto the other tab and choose **Copy**. MiFTP can [send files directly between compatible FTP servers](docs/desktop.md#copy-between-servers) or pass them through your computer without saving a second copy on disk. The originals stay in place.

For large text files on slower connections, try [Compression](docs/desktop.md#compression) in Site Manager. MiFTP uses it when the server offers it.

## The transfer queue

Track each file’s progress, speed and time remaining. Finished copies appear under **Successful transfers**.

| What you want to do | How to do it |
| --- | --- |
| Find one file in a large batch | Enter part of its name in [Search transfers](docs/queue-filter.png). |
| Pause a file while the others continue | [Expand its folder](docs/child-controls.png) and pause that file’s row. |
| Continue after an interruption | Reopen MiFTP and reconnect to the same account to [restore unfinished transfers](docs/desktop.md#recover-unfinished-transfers). |
| Retry only the files that failed | Open **Failed transfers** and choose **Retry all**. |

### Large uploads

MiFTP starts with a limit of **16 simultaneous transfers**. Open **Transfer → [Transfer settings](docs/settings.png)** to choose a limit from 1 to 128. With a server connected, [Find optimized settings](docs/desktop.md#find-optimized-settings) tests your connection and saves separate recommendations for uploads and downloads.

With **Turbo transfers**, MiFTP can send several parts of one large file to a distant SFTP server at once. In a test simulating a 1 Gbit/s connection with a 100 ms round trip, a 1 GiB upload took **25 seconds**. [See how it works](docs/desktop.md#faster-sftp-uploads) · [Compare transfer times](docs/sftp-benchmarks.md)

> **One million files in under ten minutes.** In two local FTP tests, MiFTP uploaded a folder of one million small files in **9 min 37 s** and **9 min 30 s**. Each test used eight simultaneous transfers with 1 KiB files, then checked every name, byte and modification date. [See the test setup and full results](docs/benchmarks.md#sustained-speed).

## Keep folders in sync

[Compare two folders](docs/sync.md) before copying. Review which files are new, which have changed and which would be replaced. Choose **New only** to leave existing files untouched, or [exclude files and folders](docs/desktop.md#exclusion-filters) you never want to transfer.

[Schedule a transfer](docs/scheduling.md) for later or set up a [recurring sync](docs/sync.md#repeat-a-sync) for regular updates. Keep MiFTP open with the server connected in the active tab.

## Common questions

<details>
<summary><strong>Can I bring over my saved sites?</strong></summary>

Yes. **Site Manager → Import** accepts profiles from MiFTP, FileZilla, RustFXP, Total Commander and plain-text FlashFXP files. [Check the sites you want](docs/import-sites.png), then choose **Import**. MiFTP leaves passwords out of the import. [Import and export guide](docs/desktop.md#import-and-export-sites)

</details>

<details>
<summary><strong>What happens if a file already exists?</strong></summary>

Choose **Rename / keep both** to save a numbered copy or **Skip existing** to leave the destination untouched. Choose **Replace** only when you want to overwrite it. [Compare all conflict options](docs/desktop.md#when-a-file-already-exists)

Often make the same choice? Use **Transfer settings → [Rules](docs/desktop.md#rules-for-existing-files)** to keep both copies of photos, for example, while asking about other files.

</details>

<details>
<summary><strong>How can I check that the copy matches the original?</strong></summary>

Turn on **Verify SHA-256** in [Transfer settings](docs/desktop.md#transfer-settings). MiFTP compares the contents before putting the copy in place. If the server cannot calculate the checksum, MiFTP reads the remote file back, which uses extra bandwidth.

</details>

<details>
<summary><strong>How do I connect with an SSH key?</strong></summary>

Select **SFTP** in Site Manager. Choose a private key or [use your SSH agent](docs/agent.png). Check the server fingerprint with your provider before accepting it. [Connection guide](docs/desktop.md#connect)

</details>

<p align="center"><img src="docs/artwork/butterfly-line.svg" width="100%" alt=""></p>

<p align="center">
  <a href="docs/desktop.md#work-with-files">Keyboard shortcuts</a> &nbsp;·&nbsp;
  <a href="https://github.com/mihawk-99/MiFTP/issues">Report an issue</a> &nbsp;·&nbsp;
  <a href="assets/sol/README.md">Artwork</a> &nbsp;·&nbsp;
  <a href="LICENSE">GNU GPL v3</a><br>
  © 2026 <a href="https://github.com/mihawk-99">Mihawk</a> &nbsp;·&nbsp; <a href="https://x.com/Mihawk9_9">@Mihawk9_9</a>
</p>
