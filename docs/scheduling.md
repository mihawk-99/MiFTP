<!-- SPDX-FileCopyrightText: Copyright 2026 Mihawk <https://github.com/mihawk-99> -->
<!-- SPDX-License-Identifier: GPL-3.0-only -->

# Schedule transfers

## Start later

1. Connect to the site and open the destination folder in the opposite pane.
2. Select files or folders. Press **Ctrl+J**, right-click and choose **Schedule…**, or use **Transfer → Schedule selected files…**.
3. Choose **After a delay** for 1 to 43,200 minutes, or **Local time** for the next occurrence of a 24-hour time such as `22:30`. Leave out seconds.
4. Choose **Schedule** or press **Enter**. If MiFTP rejects the time, correct it and try again. The queue displays the date and time. Use the **Scheduled** filter to find timers.

For work already in the queue, select the rows and press **Ctrl+J** or choose **Schedule queued transfers…** from the context menu. Pause active transfers first. Scheduling a paused row lets it resume when the timer expires. Pauses applied afterward stay in effect. The global **Process queue** switch and individual pauses inside a folder still apply.

To change a time, select the same rows and open the dialog again. **Clear schedule and pause** removes their timers and leaves those transfers paused. Choose **Resume transfer** to release them. **Cancel** or Escape dismisses the dialog without changing the schedule.

## What happens at the start time

Keep MiFTP open and the site connected. The time is the earliest a transfer can start. The scheduler waits for available workers, site and direction limits, and other transfers using the same paths. Normal conflict checks and confirmation prompts still apply. Unrelated files can transfer while a timer is waiting.

MiFTP stores a one-time UTC timestamp with each scheduled transfer. The displayed local time follows the computer’s time zone. If a daylight saving change skips the requested minute, MiFTP uses the next occurrence. For a repeated minute it uses the first future occurrence. A delay uses elapsed wall-clock minutes from confirmation.

Timers survive a restart. Reconnect to the same account to continue the restored queue. An overdue transfer becomes eligible once the site reconnects and the queue is running. MiFTP does not wake a sleeping computer or launch itself.

## When the queue finishes

Open **Transfer → Queue completion…** or use the switches in the scheduling dialog. The settings persist for later queues. All three are off in a new profile.

- **Desktop notifications** uses the existing desktop notification setting. This needs a working Linux notification service and `notify-send`.
- **Show failures or successful transfers** opens the results tab when the queue drains. Failures take priority.
- **Disconnect the idle transfer tab** disconnects the current tab after a successful run only if it handled the last completed transfer. MiFTP skips this action while an editor is being watched, another operation needs the tab, or a prompt is active. Other tabs stay connected.

Pending work, including offline or paused jobs, postpones completion. Cancelling the entire active queue does not trigger these actions. The review and disconnect actions avoid interrupting text entry, dialogs and drag operations.

## Verify locally

Run `blood test -k schedul -k "Queue completion"` for the timer, persistence, controls and completion guards. With Python 3 and pyftpdlib installed, `MIFTP_BIN="$PWD/miftp" python3 tests/schedule_test.py` starts a temporary loopback server and two headless desktop sessions. The test checks actual upload and download request times after a restart, verifies the transferred bytes and checks that an unrelated transfer ran first and a manually paused transfer stayed paused.
