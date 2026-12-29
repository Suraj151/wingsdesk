# WingsDesk

## Install once

Use the [one-time setup guide](GUIDE.md#1-install-once). It checks
the agent and terminal tools before adding a shortcut and opening the app.
You can delete the download afterwards. Sign in through each
provider's own terminal when prompted. Your logins are separate from setup.

To install without any window, add `--no-launch` to the Linux installer. It
creates the menu entry and the `wingsdesk` command as usual. If Claude Code, Codex
or the terminal tool is missing, it says so, and WingsDesk offers to install them
when you open it.

Setup downloads Qt WebEngine and the Python dependencies into `~/.wingsdesk/app/.tools/desktop-qt`. No administrator rights are needed for the app shortcut. This is a Python source distribution. Each OS installs its own runtime packages. To remove the app, see [Uninstall](UPDATE.md#uninstall).

Linux needs a graphical desktop with Qt's platform libraries. On Ubuntu 22.04 check that `libxcb-cursor0`, `libxkbcommon-x11-0`, `libnss3` and `libasound2` are installed. On Ubuntu 24.04 the audio package is named `libasound2t64`. Avoid running as root. macOS and Linux agent wrappers also use tmux. The Windows wrappers use a console. Follow the README for CLI setup and the optional Ubuntu owner approval setup.

## Icon in Applications

Setup and every update refresh it. Open **WingsDesk** from Applications. If the dock still shows the old icon, unpin it and pin WingsDesk again.

## Daily use

Open **WingsDesk**. The app checks for an existing local room. When no server is present it starts one, waits for chat and both MCP ports, and opens a window. Open **WingsDesk → Start agent** and choose **Codex**, **Claude** or **Gemini**. Check the project folder, model and permission preset. Confirm to start the agent in the background. Its terminal opens from the agent's menu. Clicking the app icon again requests that the first window come forward.

On Linux machines already configured with the trusted `~/.local/bin/wingsdesk start` service helper, install with `--user-services` to start that machine's server, Claude and Codex on launch. Only use this option for the default room on the original installation. Normal installs do not invoke a service helper.

- Closing the window hides it on systems with a working tray. Reopen it from the tray or the launcher. Without a tray, closing exits the desktop app.
- Quit stops a server started directly by the desktop. A pre-existing or externally managed server remains running. Agent terminals have their own lifecycle. They need the server for chat.
- The app stores UI preferences under the room's `.desktop/webview` directory. Approval pairing is session-scoped. Authenticate only after intentionally starting Pair. If pairing is unavailable, check the agent terminal. Desktop notifications do not grant permission.
- Context usage refers to the current model window. The 5-hour and weekly limits refer to account windows when the CLI reports them. They may refresh at different times.

Choose **View** to zoom in or out. Use Ctrl and plus or minus (⌘ on macOS), or Ctrl+0 to reset. The room remembers your zoom level.

## Rooms and server controls

**Use Running Room** opens the existing chat with a separate browser profile. It leaves both histories intact and disables agent launch from the other installation. **Start Separately** uses free ports for this launch. Desktop approvals use the default room on port 8300. **Retry** checks again. **Cancel** leaves the server alone.

**WingsDesk → Server** shows the current port and who controls the server. Choose **Restart Server** to reconnect everyone or **Stop Server and Quit** to disconnect the room. Save drafts first. Both actions require confirmation and apply only to the desktop’s child process or the verified WingsDesk Linux user service. For an external server, use the application that started it. After a restart, pair again.

## Private review

The connected Ubuntu desktop can hold requests before pairing. Only the count is visible until you pair. The original five-minute deadline still applies. If the desktop is unavailable, check the terminal. New requests update the **Approvals** count without opening a window. Click **Approvals** to review them before they expire. For masked requests, **Review privately** opens a separate local window on the agent’s computer. The window shows the working folder and full command with line breaks. Choose **Original JSON** to inspect the exact request. Check the complete action before choosing **Allow once**. Closing the review denies the request. **Use terminal** returns the decision to the original CLI. If the hook cannot display a native window or the deadline expires, use the CLI. Pairing never grants permission for a command.

If you close the paired window with a request waiting, open Approvals in the new window. A clean departure releases the window’s hold on waiting requests. If the app crashes or cannot report its exit, recovery becomes available after 30 seconds without a check-in. The Ubuntu prompt cooldown still applies. New requests fall back to the terminal while the owner is disconnected. Click Pair and confirm in Ubuntu. This revokes the old window’s access and shows requests that are still within their original deadlines. A window that resumes checking in during confirmation keeps its pending requests. If a request has expired, check the agent terminal.

## Quick actions

Choose **WingsDesk → Quick actions** or press **Ctrl+K** (**⌘K** on macOS). Filter by typing a word, then use the arrow keys and Enter. Escape closes the palette. Open Approvals for pending requests or Agent overview for status and settings. You can also open jobs or pinned tasks, start setting up a session, or choose a draft for a review, test run or handoff. A draft appends to the current message. Add the intended agent mention, check the channel and edit the request before sending it. The palette cannot approve requests or send messages.

## Repair WingsDesk

**Help → Repair WingsDesk…** opens by itself when the app can't start or its page doesn't load.

- **Go back** uses the settings of an earlier start that worked. Messages, jobs and rules stay as they are. Only a file that can't be read any more comes from the restore point.
  Reminder files (the list of what you asked for, per channel and job) are covered too. Go back replaces only a reminder file that can't be read, and only from a saved copy that can be read. A file without such a copy is put aside unchanged, and the result names it: the channel and job whose reminders could not be recovered, or "unidentified channel" when the file is too damaged to tell, and the place where the original is kept. For the reminders of your own private channels, which share one file, it says that several channels may be affected and names none. Read that result: after Go back the app starts clean even when some reminders were not recovered.
- **Start fresh** puts the chat and the agent settings aside and begins empty. **Bring back…** undoes it.
- **Copy report** has versions, unreadable files and the last starts. It has no messages and no keys.
- **Open data folder** shows where this window's chat is stored.

![The result of Go back when the reminders of one job could not be recovered](images/repair-result.png)

Half a minute after a good start the app saves a restore point: the settings, messages, jobs, rules and workspace links, not the uploaded files. They lie in `~/.wingsdesk/backups`, readable only by you. The newest three and the last one of four earlier days stay. A message you delete in the chat stays in them until they are replaced, but its files are deleted at once: if you go back to such a restore point, the message is there again without them. What was put aside stays until you delete it there yourself.

Project folders are never changed. Close other WingsDesk windows that use the same data first.

## Troubleshooting

Open a terminal in `~/.wingsdesk/app` and run `.tools/desktop-qt/bin/python desktop.py --check` to check configuration and dependencies. On Windows use `.tools\desktop-qt\Scripts\python.exe desktop.py --check`. For startup errors run the same command without `--check` from a terminal. The lifecycle log under the room's `.desktop` directory records startup and exit codes. Avoid sharing raw server logs, which can contain credentials.

If the server stops unexpectedly, quit and relaunch the desktop or restart your external server. If a port is busy, check for another instance before changing ports. The defaults are 8300 for chat and 8200 and 8201 for MCP. Keep the server on IPv4 loopback. For a separate room choose a fresh data directory, upload directory and three unused ports. Pass matching flags to agent wrappers.

```sh
.tools/desktop-qt/bin/python desktop.py --data-dir ./data/test-room --upload-dir ./uploads/test-room --port 18300 --mcp-http-port 18200 --mcp-sse-port 18201
```

Use the Python environment containing the desktop dependencies to run tests from the project root.

```sh
python -m unittest discover -s tests
python -B -m unittest discover -s tests/desktop   # the real window on a hidden screen, about 3 minutes; needs Xvnc, metacity, ImageMagick
WINGSDESK_TEST_LOCAL_SERVER=1 python -m unittest discover -s tests -p 'test_launcher*.py'
```
