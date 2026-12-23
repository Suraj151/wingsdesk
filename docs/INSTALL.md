# Installation details and problems

Back to the [README](../README.md).

## Setup

- Use your regular account. Setup downloads Python if needed.
- On macOS, install [Homebrew](https://brew.sh) if you need tmux.
- For Gemini, [install Gemini CLI](https://github.com/google-gemini/gemini-cli) separately.
- On Ubuntu, **Turn on approvals** lets you review requests in the app. Choose **Not now** to answer in the agent terminal.

## Installation folder

WingsDesk stores these folders under `~/.wingsdesk`.

| Folder | What is in it |
|---|---|
| `app` | The program. An update replaces it. |
| `config` | Your settings, such as `config.toml` |
| `data` | Chats, jobs and rules |
| `uploads` | Files and pictures from the chats |
| `backups` | Restore points |


## Other agents

The [configuration](../config.toml) also includes Antigravity, Kimi, Qwen, Kilo, CodeBuddy, GitHub Copilot CLI and MiniMax. See [agent setup](features/agents.md) for launch options. Sign-in, terminal controls, approvals and usage reporting depend on the provider. The review workflow below uses Claude Code and Codex.


## Installation problems

**First, try this:** quit WingsDesk and run the installer again. It keeps what already works, and your chats stay.

To check an installation, run `~/.wingsdesk/app/.tools/desktop-qt/bin/python ~/.wingsdesk/app/desktop.py --check` on Ubuntu or macOS. On Windows, run this in PowerShell: `& "$HOME\.wingsdesk\app\.tools\desktop-qt\Scripts\python.exe" "$HOME\.wingsdesk\app\desktop.py" --check`

### Before setup starts

**`git: command not found`**
Install Git (Ubuntu: `sudo apt install git`) or use the ZIP.

**`cannot open macos-linux/install_desktop.sh`**
The terminal is in another folder. Go to the downloaded folder first, for example `cd ~/Downloads/wingsdesk-main`.

**`Setup needs curl or wget to download Python`**
Run `sudo apt install curl`, then run the installer again.

**`Could not set up Python automatically`**
Setup couldn't download Python. Check the internet connection. In an office, a firewall or proxy may block `astral.sh` or `github.com`.

**macOS won't open the installer, because it can't check the developer**
Open Terminal, type `cd ` with a space, drag the downloaded folder into the window and press Enter. Then run `sh macos-linux/install_desktop.sh`.

**Windows says it protected your PC**
Windows can't check who made the file. Don't just skip the warning: make sure you downloaded WingsDesk from [our repository](https://github.com/Suraj151/wingsdesk/tree/main), and on a company computer ask your administrator. Then you can allow the file under **More info**.

**`The download is incomplete`, or `Incomplete WingsDesk installation. Missing …`**
Some files are missing. Download WingsDesk again, extract it completely and run the installer. Your installed version and your chats weren't changed.

**`WingsDesk stayed open`**
A file in the window isn't saved yet, or a question there wasn't answered. Save the file and update again. With a tray, the X only hides the window.

**`Not every agent could be stopped`, or `This is still starting, or can only be ended where it was started`**
Stop the agent it names under **WingsDesk → Stop agent**, or in the terminal where you started it. Then update again.

**`WingsDesk found your earlier installation`**
You have an older WingsDesk in another folder. The new one starts empty, and the old one stays as it is. Type `y` to go on. To keep working with the old chats, press Enter.

**`.wingsdesk already has folders that WingsDesk did not make`**
The installer doesn't touch folders it doesn't know. Rename the folder `.wingsdesk` in your home folder and run the installer again.

**`This download lies inside …`**
Move the download out of the folder `.wingsdesk`, for example to Documents, and run the installer again.

### During setup

**`Download failed`, or an error from `pip`**
Check the internet connection and free disk space, then choose **Retry** or run the installer again.

**`Could not load the Qt platform plugin "xcb"`, or no window appears on Ubuntu**
Some system libraries are missing. Then run the installer again.

- Ubuntu 22.04: `sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libnss3 libasound2`
- Ubuntu 24.04: `sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libnss3 libasound2t64`

**`tmux is missing`**
Install it, then choose **Retry**. macOS: `brew install tmux`. Fedora: `sudo dnf install tmux`. Arch: `sudo pacman -S tmux`.

**`apt could not download tmux`**
Run `sudo apt update && sudo apt install tmux`, then choose **Retry**.

**`The Claude Code installer failed`, or Codex can't be downloaded**
Install [Claude Code](https://code.claude.com/docs/en/setup) or [Codex](https://developers.openai.com/codex/cli) yourself, then choose **Retry**. Setup finds it.

**`Codex sandbox commands may fail` (Ubuntu 24.04)**
WingsDesk works, but Codex may not be able to run commands. Run the installer again in a terminal and answer `y` to the repair. [More about this](REFERENCE.md#codex-sandbox-on-ubuntu-2404).

**Approvals were not turned on**
Choose **Continue**. Everything works, and you answer requests in the agent's terminal.

### Starting WingsDesk

**Nothing happens when I click the icon**
Run the installer again. If that doesn't help, type `wingsdesk` in a terminal to see the error.

**`wingsdesk: command not found`**
Open a new terminal. If it still isn't found, log out and in again: Ubuntu adds the folder `~/.local/bin` only when you log in. On macOS, run `~/.local/bin/wingsdesk`.

**`WingsDesk did not start, so that no chat is lost`**
The folder `.wingsdesk` isn't complete, so WingsDesk stopped before showing an empty chat. Don't delete anything. Run the installer again. If the message stays, [ask for help](#still-stuck).

**`Required tools are not ready`**
Claude Code, Codex or tmux was removed. Open WingsDesk again and choose **Install everything**.

**WingsDesk asks whether to use the running room**
Another WingsDesk already runs on this computer. **Use Running Room** opens the same chat. **Start Separately** opens this installation with its own chat.

**`Another WingsDesk server is using the same messages and settings`**
Close the other WingsDesk windows with **WingsDesk → Quit WingsDesk…** and open the app again.

**`Server exited with code …`**
The **Repair WingsDesk** window opens. **Go back** needs a restore point, which WingsDesk saves about half a minute after a good start. It brings back the settings from then. Messages, jobs and rules that can be read stay as they are. If a data file can't be read, WingsDesk uses the newest saved copy it has, so the latest entries may be missing. If there is no copy, it puts the damaged file aside and starts without its contents. No restore point yet? Choose **Copy report** and [ask for help](#still-stuck). [What each button does](DESKTOP.md#repair-wingsdesk).

**`A channel's new name could not be saved completely`**
Free some disk space, close other WingsDesk windows and open the app again. You don't need Go back or Start fresh, and nothing of the channel is lost.

**The new version isn't there after an update**
Choose **WingsDesk → Quit WingsDesk…** and open the app again. **Help → About** shows the version.

**An agent shows Offline or asks me to sign in**
Start it under **WingsDesk → Start agent** and finish the sign-in in its terminal.

### Updating

**`The newest version could not be downloaded`**
Check the internet connection and try again. Nothing was changed.

**`Your installed version is not part of the releases`**
You have a development version, or one with changes of its own. The update can't tell which one is newer. Press Enter to keep yours, or type `y` to change to the newest release.

**`Both are copies of … with changes that are in no commit, and their files differ`**
You install from your own Git folder with uncommitted work, and the installed copy holds other changes. Type `y` if the new copy has the work you want; the old one stays in `~/.wingsdesk/app.previous` until the next update. If both copies hold the same files, the installer repairs without asking.

**`It is the same version, but files in your installed copy were changed`**
Someone edited files inside `~/.wingsdesk/app`. Type `y` to undo those edits, or press Enter to keep them.

**`The new version could not be set up`**
The version you had is back. Check the internet connection and update again. **Update now** keeps a record in `.wingsdesk/data/.desktop/update.log` in your home folder.

**The computer was switched off during an update**
Open WingsDesk as usual. It uses the version that is complete. If it can't, it tells you to run the installer again.

**`git pull` stops because of my own changes**
This concerns only your Git clone, not the installed app. Run `wingsdesk update` instead, or save your changes in the clone first.

**My settings aren't in the program folder**
They are in `.wingsdesk/config/config.toml`. The `config.toml` in `app` is only the original, and an update replaces it.

### Uninstalling

**`Quit WingsDesk and stop the agents first`**
Stop each agent under **WingsDesk → Stop agent**, then choose **WingsDesk → Quit WingsDesk…** and try again.

### Still stuck?

[Open an issue](https://github.com/Suraj151/wingsdesk/issues) with your system, what you did and the exact message. In WingsDesk, **Help → Repair WingsDesk… → Copy report** collects the versions without your messages or keys. Don't post `config.toml` or server logs: they can contain keys.

---

WingsDesk builds on AgentChattr by Ben Curtis. [MIT license](../LICENSE).
