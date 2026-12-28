# Frequently asked questions

## How do I keep settings when upgrading?

Close OK-SP and back up `settings-standard.json`. For v0.1.x, copy the file from `data/config/` to `data/apps/ok-sp/working/` in the new installation. More recent editions use the latter folder for both the old and new copies.

A rollback automatically backs up each session's settings file. Back up plans, scripts, ledgers and session folders separately if you need them. Keep those backups private.

## How do I roll back or change the download source?

For the full installer, manage versions in the native launcher. For HTTP and portable editions, stop all tasks, go to **About**, choose a compatible release from v0.2.15 onward and select **Roll Back**. OK-SP downloads and verifies the full package from GitHub and backs up settings under `runtime/rollback-backups/` in the working directory. Older versions may ignore newer preferences.

Go to **Settings → App Launcher → Version Management → Update Settings**. MirrorChyan can check for releases without a key. Downloads require a valid key. Leave the field blank to retain the stored key. If a download fails, you can select **Use GitHub Once**. **Manual HTTP proxy** requires an address and port, such as `http://127.0.0.1:7890`, without credentials or a path. It applies only to GitHub update checks and downloads.

## Why is the window preview misaligned?

Use Simplified Chinese in the game, keep the game window open and check that its client area is at least 1280 × 720. Try a 16∶9 window and select **Capture → Recognize Once** again. If the preview still differs, stop the task and report the issue.

## Can I switch to another window?

**Capture → Background Mode** is on by default. The game may ignore some background messages. Background clicks may briefly move and restore your physical cursor.

For mouse isolation, switch to the default profile, exit the game and its official launcher on your main desktop, then select **Window Settings → Input Mode → Child Session (Isolated Mouse)**. First use requires Windows permissions and your confirmation. You can minimize the preview. Keep the game inside the isolated desktop open and restored.

The **Child Sessions** page also lets you create profiles and bind them to different game windows. Switching a profile does not change the signed-in account. Automatic phone-number rotation is disabled on the global client and for profiles with a bound UID.

## How can I open OK-SP from OK-Manager?

Extract the entire portable ZIP. In [OK-Manager](https://github.com/ok-oldking/ok-manager/releases/latest), select **白银之城 ok-sp（Els00Qan）** and link the folder containing `ok-sp.exe`. Save your settings in that copy of OK-SP and exit before launching the task in Manager.

- A standalone daily task skips Training by default. Enable both **Spend Energy by Budget** and **Use assistant energy settings in Manager** to use the saved cap when no budget is supplied. An explicit `--budget 0` always skips Training.
- When OK-Manager runs Daily or Hilbert Hotel on its own, OK-SP closes the game and its official launcher after a successful run. Press F8 during the three-second countdown to cancel shutdown. Paused runs and unresolved charges leave the game open. This setting does not affect Coffee, Vine, saved queues or tasks started manually.
- In that folder, run `.\ok-sp.exe -t 1 --check-config` in PowerShell to check the budget source without starting a task or changing the queue. Replace `1` with `3` for Hilbert Hotel or `5` for the saved queue.
- Crimson Vine can spend Secret Clues even with a zero reward budget. Add `--no-shop` to a Crimson Vine or queue command to skip purchases and refreshes. This restriction survives restarts and manual recovery. Older queues without a saved shop setting also skip purchases and refreshes on resume. New runs and account rotations are unaffected.
- Manager may report `-1` after a cancellation or launch failure. Check the logs before retrying. Automatic recovery requires the same single task recorded by v0.2.28 or later, a zero budget on both attempts and a complete ledger with no authorized spending, deductions or pending charges. Keep the queue record for review.

Scripts that need a result from the new `ok-sp.exe` launcher should use `-e`, `--exit`, `--headless` or `--check-config`. A completed task or successful configuration check returns `0`. Check the log for any nonzero result. Invalid arguments normally return `2`. Passing just `-t 1` opens the interactive interface. Wait for tasks to exit before updating or repairing files.

## Why does OK-Manager report an unfinished queue when scheduling is disabled?

**Disabled** turns off timed starts. OK-Manager can still request a task, and OK-SP keeps unfinished work. If you see exit code `1`, check the last log lines for an unfinished queue. The code alone does not identify the cause.

1. Open the same installation from OK-Manager and scroll down in **Scheduled Tasks**. Newer builds also provide a shortcut at the top of the page.
2. If **Resources & Ledger** shows a pending charge, review it as described below.
3. Under **Run & Recovery**, select **Resume Queue** to continue without spending. Use **Skip Current After Review** to drop the current task and keep the others. Choose **Clear Pending** only to discard the entire remaining run.

Progress saved in v0.2.27 needs a one-time manual review. A zero budget in the log means this request skips Training. Finish reviewing the queue before enabling the saved energy budget as described above.

## How do I review a charge after an interruption?

Open **Scheduled Tasks → Resources & Ledger**. Compare the in-game balance, inventory and rewards before choosing **Confirm Deducted** or **Confirm Not Deducted**. Both only update the local ledger. Return to the overworld and use **Run & Recovery** to resume without spending or skip the reviewed task.

If Crimson Vine defeat rewards were kept, automatic recovery stops even with a zero budget. Resolve the result in the game, then select **Skip Current After Review** under **Run & Recovery**. If other tasks remain, select **Resume Queue**.

## Why did Daily Tasks skip my property income?

Enable **Quick Dispatch** under **Daily Tasks**. It defaults to off. **Claim Daily Rewards** alone does not open City Property. Income becomes available when the top-left timer expires. Assistance rewards on the right and milestones below the timer are separate.

If the badge still says **Available** after the run, include a screenshot of City Property, the log lines around **Quick Dispatch**, your OK-SP version and game resolution in your report. Hide your UID first.

## Why did the hotel stop repeating runs?

- **First room weekly run** ends after combat and card selection in room one. **Elite run** requires the 12-room route and ends after the confirmed elite victory at 5/12. Both stop on an existing save.
- The default limits are 90 runs and three hours. Each run must increase weekly progress in the lobby before another stay can begin. Runs stop at the cap, when progress stalls, when the week changes or when settlement is unclear. The hotel checks for a new week at 04:00 Monday, UTC+8.
- **Free weekly rewards** defaults to manual collection. Automatic collection supports only the six-tier panel with a cap of 3,000. The full-cap check has been verified in the game. Repeated increases below the cap and delivery of unclaimed tiers still need live verification.

## Where can I report a problem?

[Open an issue](https://github.com/Els00Qan/ok-sp/issues/new) or join the [QQ feedback group 837651926](https://qm.qq.com/q/58wjnODNQI). Include your version, resolution, task and steps to reproduce. Hide account IDs, character names and personal paths in screenshots.
