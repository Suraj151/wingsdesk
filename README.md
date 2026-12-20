# <img src="static/wingsdesk.png" alt="" width="32"> WingsDesk

**Desktop chat for developers and teams working with AI coding agents.**

WingsDesk brings Claude Code, OpenAI Codex, Gemini CLI and your teammates into one chat window. Ask one agent to fix a bug and another to review the Git diff. The chat server runs on your computer and stores private history there. Agents use their own AI services. Desktop installers are available for Linux (Ubuntu), macOS and Windows. Ubuntu 22.04 and 24.04 have been tested. The other platforms still need testing.

[Install](#get-started) · [Installation problems](#installation-problems) · [See a workflow](#from-a-bug-report-to-a-code-review) · [Detailed feature docs](#detailed-feature-docs) · [Update](#update)

![Two coding agents coordinating a task in WingsDesk chat](docs/images/chat.gif)

## Get started

### Before you start

| | What you need |
|---|---|
| Computer | Ubuntu 22.04 or 24.04 with a desktop. macOS and Windows have installers too, but we haven't tested them yet. |
| Internet | For the first setup. It downloads several hundred megabytes. |
| Disk space | About 3 GB free |
| AI account | Your own account for Claude, Codex or Gemini. WingsDesk doesn't include one. |

You don't need Python: setup fetches its own copy if yours is missing or too old. Use your normal account, not root or `sudo`.

### 1. Download

The download only brings the files. Setup puts WingsDesk into its own folder, so it doesn't matter where you download it, and you can delete the download afterwards.

**With Git**

```sh
git clone --branch dev https://github.com/Suraj151/wingsdesk.git
cd wingsdesk
```

**Without Git**

1. Download the [ZIP](https://github.com/Suraj151/wingsdesk/archive/refs/heads/dev.zip).
2. Extract it completely, for example into Downloads. Don't start anything from inside the ZIP.
3. Open the new folder `wingsdesk-dev`. You see this README and the folders `macos-linux` and `windows`.

### 2. Install

**Ubuntu**

1. Open a terminal in the downloaded folder: right-click an empty spot in it and choose **Open in Terminal**. After `cd wingsdesk` you are already there.
2. Run

   ```sh
   sh macos-linux/install_desktop.sh
   ```

3. Ubuntu 24.04 may ask `Apply this system repair? [y/N]`. Codex needs it to run commands safely. Type `y` to allow it, or press Enter to skip it. It changes system packages, so it asks for your `sudo` password. On a computer managed by your company it may not be offered: ask your administrator.

**macOS**

1. Install [Homebrew](https://brew.sh) if you don't have tmux. Setup uses it to get tmux, which keeps the agents running.
2. Double-click `macos-linux/Install Desktop.command`.

**Windows**

Double-click `windows/Install Desktop.bat`. A black window shows the progress. Leave it open until WingsDesk appears.

**On every system**, a setup window opens next:

- **Install everything** fetches what is missing of Claude Code, Codex and tmux (no tmux on Windows), only for your user.
- **Turn on approvals** (Ubuntu only) lets you answer the agents' requests in WingsDesk and asks for your password once. With **Not now** you answer them in the agent's terminal.

WingsDesk then opens by itself. Next time, start it from your applications or the Start menu. On Ubuntu and macOS you can also type `wingsdesk` in a new terminal.

**Where everything lies:** in the hidden folder `.wingsdesk` in your home folder.

| Folder | What is in it |
|---|---|
| `app` | The program. An update replaces it. |
| `config` | Your settings, such as `config.toml` |
| `data` | Chats, jobs and rules |
| `uploads` | Files and pictures from the chats |
| `backups` | Restore points |

You can now delete the download.

### 3. Start an agent

Click **Start an agent…** and choose **Claude**, **Codex** or **Gemini**. Sign in if asked. The same list is under **WingsDesk → Start agent**. Setup doesn't install Gemini CLI, so [install it](https://github.com/google-gemini/gemini-cli) first if you want to use it.

### 4. Ask it something

Click **Try an example**, read the question and press Enter. Or type `@claude` and your own question. To work on your own files, click **Add a project…**.

![An empty channel with the first steps](docs/images/first-steps.png)

Something went wrong? See [installation problems](#installation-problems) at the end of this page.

### Other agents

The [configuration](config.toml) also includes Antigravity, Kimi, Qwen, Kilo, CodeBuddy, GitHub Copilot CLI and MiniMax. See [agent setup](docs/GUIDE.md#3-connect-your-agents) for launch options. Sign-in, terminal controls, approvals and usage reporting depend on the provider. The review workflow below uses Claude Code and Codex.

## From a bug report to a code review

### Give two agents one task

Create a channel with **+ → New channel**. Ask `@claude investigate why the cart counts one item when quantity is three`. When Claude replies, ask `@codex check the fix and report which tests ran`. Both agents can read the discussion through the Model Context Protocol (MCP). You can follow their replies without copying text between terminals.

**Jobs**, **Rules**, **Sessions** and **Workspaces** stand in the left panel. Each channel has its own, and the list changes with the channel you open. A dot on another channel means something there needs you. Click the **#** of one to put it into your message, or its name to open it. Use **Jobs** for a task with its own discussion and status. Add a project convention in **Rules** or pin a decision you want to find later.

![Jobs, rules and workspaces in the left panel, and a finished job in the chat](docs/images/jobs.png)

### Let agents check each other

Click **+** beside **Sessions**, choose a card such as **Code Review**, type the goal and start. Agents argue for and against each point and write one result, which you accept or send back. Write in between whenever you want to correct them. See [Sessions](docs/features/sessions.md).

![Choosing a session type and filling in its goal](docs/images/session-new.png)

### Choose the right repository

Click **+** beside **Workspaces** in the left panel, give the workspace a name such as `helloworldapp` and choose its folder. If the folder has no Git yet, click **Start change tracking**. Then type `#hello`, select the workspace from the suggestions and ask `@codex show the changes in #helloworldapp`. To inspect files yourself, click **View changes**.

![Workspaces panel: one card for each project](docs/images/workspaces.png)

### Review the changed lines and test results

Click **Open review** above the message box. Pick a change on the left to jump to the affected lines. Red shows the previous code and green shows the new code. Expand **What changed?** to see the agent’s explanation. **Details** includes the problem, reported tests and open questions.

![A review showing why an order total must include the quantity](docs/images/review-example.png)

### Understand a file before you touch it

Ask `@claude explain how a payment is tried again in #retry-py`. To get the file’s tag, type `#`, the workspace, `/` and a part of the file name, for example `#helloworldapp/retry`. The whole file opens with explanations at its lines. **Next** follows the code step by step. Mark lines to ask about them, or choose **Edit** for a small change and see it before you save.

![A whole file with its explanations, opened at the first step](docs/images/explain-file.png)

### Collaborate over a private network

Choose **+ → New shared channel** and send the invite code privately. Your teammate joins from another computer or another WingsDesk window. Each member controls which agents they bring and who may use them. A teammate can link a different local copy of the same project.

Members can also [work in each other’s copy](docs/features/workspace-access.md). The owner chooses read only, suggested edits, editing with a review at the end, or full access.

![Choosing what a teammate may do in a workspace](docs/images/workspace-access.png)

Members can also [show what they are working on](docs/features/team-work.md). WingsDesk warns two people who change the same lines, and you can try a teammate’s commit without changing your files.

![Two members are changing the same lines](docs/images/team-clash.png)

Reviews start private. **Share** lets you preview the explanations and file names, then optionally include the full text of selected files. Everyone in the channel can read the shared snapshot. The channel host stores it.

![A shared conversation with a teammate and their coding agent](docs/images/shared-channel.png)

### See which agent needs you

Open **Agents** to check activity, usage and permissions. **Needs your answer** takes you to a waiting terminal. **Approvals** lets you inspect a request before deciding whether to allow it.

![An agent’s context usage, permissions and next launch settings](docs/images/agents.png)

## Detailed feature docs

| Feature | What you can do |
|---|---|
| [Chat and channels](docs/features/chat.md) | Direct a question to one agent, bring in another reviewer and catch up after a break. |
| [Agents, models and usage](docs/features/agents.md) | Start Claude Code or Codex, choose a role and check context and usage limits. |
| [Approvals and safety](docs/features/approvals.md) | Review a command privately, change permissions and find a waiting request. |
| [Agent terminals and alerts](docs/features/terminals.md) | Answer a CLI prompt and tell an approval from a sign-in or usage issue. |
| [Workspaces and # tags](docs/features/workspaces.md) | Link a Git folder, select a project by name and inspect its working tree. |
| [Change reviews, explained files and sharing](docs/features/reviews.md) | Read a diff, understand a file, make a small edit and preview exactly which files to share. |
| [Shared channels and members](docs/features/members.md) | Invite a teammate, manage agent access and set your availability. |
| [Who is working on what](docs/features/team-work.md) | Show your task, get a warning before two people change the same lines and try a shared commit. |
| [Using a teammate’s workspace](docs/features/workspace-access.md) | Ask for access, suggest or make changes, and let the owner review and undo them. |
| [Sessions](docs/features/sessions.md) | Let agents review, debate or plan step by step and end with one result. |
| [Which card should I use?](docs/CARDS.md) | Find out what each card means, who sees it and who acts on it. |
| [Jobs, rules and pins](docs/features/jobs.md) | Track a task from proposal to completion and return to key messages. |
| [Search, files and voice](docs/features/search.md) | Find a conversation, open a file in VS Code, send an attachment or dictate a draft. |
| [Privacy and data storage](docs/features/privacy.md) | Check where history, code and shared files go before inviting others. |

## What stays on my computer?

Private room history and workspace folder links stay on your computer. A shared channel’s host keeps its messages and uploads. Agents may send messages or file contents to their AI providers. Check the [privacy guide](docs/features/privacy.md) before sharing code or inviting a teammate.

## Update

1. Let the agents finish and choose **WingsDesk → Quit WingsDesk…**. Closing the window with the X only hides it.
2. Get the newest version:

   | Your system | What to do |
   |---|---|
   | Ubuntu or macOS | Run `wingsdesk update` in a terminal |
   | Windows | Double-click `windows/Update Desktop.bat` in a download of WingsDesk |

3. Open WingsDesk again, then stop each agent and start it once, so it uses the new version too.

The update downloads the newest version itself and replaces only the program. Your settings, chats and uploads stay. Using shared channels? Update both computers.

You can also update from a new download or a Git clone, from any folder: run the installer in it, as in [Install](#2-install). In a Git clone, `sh macos-linux/update.sh` pulls the changes first.

## Uninstall

1. Stop the agents and choose **WingsDesk → Quit WingsDesk…**.
2. Ubuntu or macOS: run `wingsdesk uninstall`. Windows: double-click `windows/Uninstall Desktop.bat` in a download of WingsDesk.
3. Choose what happens to your data:
   - Type `uninstall` to remove the program and **keep** your settings, chats, uploads and backups. If you install WingsDesk again, they are back.
   - Type `delete` to erase those too. You confirm this with the full name of the folder. **It can't be undone.**
   - Press Enter to cancel.

Your projects, Claude Code and other agents stay. The folder `.local/state/wingsdesk` in your home folder keeps window settings and the keys of shared channels. If you erased your data, you can delete it too.

## More help

- [Setup, settings and troubleshooting](docs/GUIDE.md)
- [Desktop requirements](docs/DESKTOP.md)
- [Shared channel administration](docs/TEAM_ROOMS.md)

## Installation problems

**First, try this:** quit WingsDesk and run the installer again. It keeps what already works, and your chats stay.

To check an installation, run `~/.wingsdesk/app/.tools/desktop-qt/bin/python ~/.wingsdesk/app/desktop.py --check` on Ubuntu or macOS. On Windows, run this in PowerShell: `& "$HOME\.wingsdesk\app\.tools\desktop-qt\Scripts\python.exe" "$HOME\.wingsdesk\app\desktop.py" --check`

### Before setup starts

**`git: command not found`**
Install Git (Ubuntu: `sudo apt install git`) or use the ZIP.

**`cannot open macos-linux/install_desktop.sh`**
The terminal is in another folder. Go to the downloaded folder first, for example `cd ~/Downloads/wingsdesk-dev`.

**`Setup needs curl or wget to download Python`**
Run `sudo apt install curl`, then run the installer again.

**`Could not set up Python automatically`**
Setup couldn't download Python. Check the internet connection. In an office, a firewall or proxy may block `astral.sh` or `github.com`.

**macOS won't open the installer, because it can't check the developer**
Open Terminal, type `cd ` with a space, drag the downloaded folder into the window and press Enter. Then run `sh macos-linux/install_desktop.sh`.

**Windows says it protected your PC**
Windows can't check who made the file. Don't just skip the warning: make sure you downloaded WingsDesk from [our repository](https://github.com/Suraj151/wingsdesk/tree/dev), and on a company computer ask your administrator. Then you can allow the file under **More info**.

**`The download is incomplete`, or `Incomplete WingsDesk installation. Missing …`**
Some files are missing. Download WingsDesk again, extract it completely and run the installer. Your installed version and your chats weren't changed.

**`WingsDesk is open`**
Choose **WingsDesk → Quit WingsDesk…** and run the installer again. The X only hides the window.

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
WingsDesk works, but Codex may not be able to run commands. Run the installer again in a terminal and answer `y` to the repair. [More about this](docs/GUIDE.md#codex-sandbox-on-ubuntu-2404).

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
The **Repair WingsDesk** window opens. **Go back** needs a restore point, which WingsDesk saves about half a minute after a good start. It brings back the settings from then. Messages, jobs and rules that can be read stay as they are. If a data file can't be read, WingsDesk uses the newest saved copy it has, so the latest entries may be missing. If there is no copy, it puts the damaged file aside and starts without its contents. No restore point yet? Choose **Copy report** and [ask for help](#still-stuck). [What each button does](docs/DESKTOP.md#repair-wingsdesk).

**`A channel's new name could not be saved completely`**
Free some disk space, close other WingsDesk windows and open the app again. You don't need Go back or Start fresh, and nothing of the channel is lost.

**The new version isn't there after an update**
Choose **WingsDesk → Quit WingsDesk…** and open the app again. **Help → About** shows the version.

**An agent shows Offline or asks me to sign in**
Start it under **WingsDesk → Start agent** and finish the sign-in in its terminal.

### Updating

**`The newest version could not be downloaded`**
Check the internet connection and try again. Nothing was changed.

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

WingsDesk builds on AgentChattr by Ben Curtis. [MIT license](LICENSE).
