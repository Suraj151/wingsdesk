# <img src="../static/wingsdesk.png" alt="" width="32"> WingsDesk guide

The full reference. New here? Start with the short [README](../README.md).

## Desktop setup

### 1. Install once

#### Choose how to get WingsDesk

Keep the folder in a permanent location such as **Documents**. The desktop shortcut opens the app from that folder.

- **Clone with Git** for easy updates. With Git installed, open a terminal in Documents and run the commands below. They download the desktop branch (`dev`) and open its folder. You only clone once.

  ```sh
  git clone --branch dev https://github.com/Suraj151/wingsdesk.git
  cd wingsdesk
  ```

- **Download a ZIP** if you prefer to skip Git. Download the desktop ZIP or select **dev → Code → Download ZIP** on the [repository page](https://github.com/Suraj151/wingsdesk/tree/dev). Extract it into Documents. Open the extracted folder containing this README and the `macos-linux` and `windows` folders. You can delete the ZIP after extraction.

#### Run setup from that folder

**Ubuntu**

1. Connect to the internet. If you used the ZIP, right-click an empty space in the extracted folder and choose **Open in Terminal**. If you cloned, keep using the terminal from the previous step.
2. Run the installer.

   ```sh
   sh macos-linux/install_desktop.sh
   ```

3. On Ubuntu 24.04, setup tests whether Bubblewrap can start an isolated network for Codex. If prompted, review the [optional system repair](#codex-sandbox-on-ubuntu-2404).
4. **Finish setup.** If asked, choose **Install everything** (only Claude Code, Codex and tmux, installed for your user without sudo). To review agent requests in the app, choose **Turn on** and confirm in the Ubuntu password window. Choose **Not now** to answer them in the agent's terminal instead. The app opens automatically.

Next time, open **WingsDesk** from Applications.

**On macOS or Windows**, double-click the installer for your system.

| System | Installer |
|---|---|
| macOS | `macos-linux/Install Desktop.command` |
| Windows | `windows/Install Desktop.bat` |

Ubuntu 22.04 and 24.04 have been tested. The macOS and Windows installers still need testing on those systems. On both, review requests in the agent's terminal. On macOS, installing tmux automatically requires Homebrew.

If setup stops, check your connection and choose **Retry** or run the installer again. See the [desktop guide](DESKTOP.md) for system requirements.

**Every launch checks the tools.** When the app starts it checks that Claude Code, Codex and tmux are still installed. If one is missing it opens setup again, asks before installing, and shows a clear error if it cannot install.

#### Update an existing installation

Save drafts and let active tasks finish. For a complete update, choose **Workspace → Server → Stop Server and Quit…** before replacing files. This disconnects everyone in the room. If the server is managed externally, stop it where you started it and choose **Workspace → Quit WingsDesk…**.

**Git clone on Ubuntu or macOS**

From the original installation folder, run the following as your normal desktop user. For the first update from a version without this script, run `git pull --ff-only` first to get it.

```sh
sh macos-linux/update.sh
```

The script pulls the current branch with fast-forward only, then runs `macos-linux/install_desktop.sh` to refresh dependencies and the shortcut and open the app. Use `--user-services` if you originally installed with that flag. A failed pull stops setup. Resolve local conflicts first. If setup fails after the pull, rerun the installer directly. If the server is external, restart it separately.

**Git clone on Windows** — Run `git pull --ff-only` and reopen the app. Rerun the Windows installer if dependencies changed.

- **ZIP download** — Download the new ZIP every time. Back up your installation folder first. Extract the new archive separately, then copy its contents into the **same installation folder** and replace the old application files. Keep your own `config.toml`, `data/` and `uploads/`. Check that the new README replaces the old one at the same path. A nested version folder leaves the shortcut pointing to the old code.

**Existing Linux shortcut** — The update script refreshes the **AgentChattr Desktop** shortcut to **WingsDesk**. If you updated with a ZIP or a plain Git pull, follow the [Linux shortcut instructions](DESKTOP.md#refresh-an-existing-linux-shortcut).

If the app did not open automatically, reopen **WingsDesk** from Applications. If you manage the server separately, start it first. Pair again for approvals and check that your agents are online. Routine updates reuse the existing installation. Run setup again if the release instructions require new dependencies.

#### Codex sandbox on Ubuntu 24.04

A loopback initialization error can stop even a read-only command before it reaches your project. Adding folders cannot fix that. Run `sh macos-linux/install_desktop.sh` to repeat the check without pulling.

If Bubblewrap is missing or reports a loopback failure, setup offers an optional repair. Answer **y** to allow sudo to install missing Ubuntu packages and, if needed, load the system `bwrap-userns-restrict` AppArmor profile. This affects Bubblewrap across the machine. Setup preserves an existing profile and checks again. It leaves global user namespace restrictions in place. Press Enter to skip. Noninteractive and `--no-launch` runs skip the repair. If the check still fails, desktop installation continues with a warning. See [Codex Linux prerequisites](https://developers.openai.com/codex/concepts/sandboxing#prerequisites).

#### Terminal decisions and limits

Open **Agents** to see why an agent stopped. A Codex model choice also appears under **Approvals**. Answer it in the terminal. The app reads visible menus in managed tmux sessions on Linux and macOS. A context percentage alone never triggers a usage-limit warning. The app shows quota reset times when supplied. Check the terminal for details if a turn fails.

Desktop updates refresh Claude alerts only in an unchanged room already enrolled in desktop approvals. They leave custom settings and global CLI configuration alone. Restart the server and desktop app after updating. Relaunch agents after saving work to pick up new hooks and queued-message handling. Older CLIs or different menu wording may not report every alert.

#### Which restart do I need?

If you already stopped the server and reopened the app after updating, skip these extra steps. For individual changes, save drafts first and choose the matching action.

| What changed | What to do |
|---|---|
| Only the chat page, styles or browser scripts | Choose **View → Reload page** (`Ctrl+R` or `F5`). The server keeps running. |
| Server code or server settings in `config.toml` | Choose **Workspace → Server → Restart Server…**. Everyone briefly disconnects. Chat reconnects and the page reloads. Pair again for approvals. For an external server, restart it where you started it. |
| Desktop menus, window behavior or the web engine, including the memory fix | Choose **Workspace → Quit WingsDesk…** or **Quit WingsDesk…** in the tray, then reopen the app. Closing the window can hide it in the tray. Restarting the server alone leaves the current desktop process running. |
| An agent's model or permissions under **Agents → Next launch** | Finish its work, exit that agent in its terminal, then open **Workspace → Start agent** and choose **Codex** or **Claude**. No server restart is needed. |
| New Python dependencies | Rerun the installer for your system, then open the app. |

### Menu reference

| Menu | Option | What it does |
|---|---|---|
| **Workspace** | Quick actions… (`Ctrl+K`) | Find tools, panel shortcuts, drafts and commands for connected agents |
| | New window… | Open a separate project window with its own chat, uploads, agent working folder and ports |
| | Accounts… | Check provider sign-in, sign in or confirm sign-out |
| | Terminals… | The agents' real terminals in a window of the app, one tab each (Linux and macOS). Type there to answer a question. Copy with Ctrl+Shift+C and paste with Ctrl+Shift+V, or right-click. Closing the window leaves the agents running. **Own window** opens the same terminal in the system's terminal program. When an agent asks something, its button shows **Needs your answer** and you get one notification: click either to open its terminal. WingsDesk never answers for you. |
| | Tests and runs… | Review, queue, cancel and rerun local tests. See the most recent 64 KiB of output per run |
| | Do Not Disturb | Silence desktop alerts and mute this window until you turn it off or quit |
| | Start agent → Claude, Codex or Gemini | Start that agent in a terminal for the room's project folder (asks first) |
| | Stop agent → name… | Confirm stopping one connected session |
| | Server → Restart Server… | Restart the chat server. Use after server-side updates. Everyone briefly disconnects. Pair again afterwards |
| | Server → Stop Server and Quit… | Stop the chat server and close the app. Agents lose the chat until you open the app again |
| | Quit WingsDesk… | Close the app. Lists agents still working and asks first |
| **View** | Zoom in / Zoom out / Actual size | Text size of the chat (`Ctrl++`, `Ctrl+-`, `Ctrl+0`) |
| | Reload page (`Ctrl+R`, `F5`) | Load updated chat files without restarting anything |
| **Help** (menu bar and `?` button in the chat) | Guide / Keyboard shortcuts | Open the in-app guide or the shortcut list |
| | Check for updates… | Show whether a newer version exists and the update steps for a Git clone or ZIP install |
| | About WingsDesk | Version, revision, branch, install type and Python version, with Copy details |
| **Agents** (button in the chat) | Search / Next launch | Find an agent by name, provider or status; model and permission preset for each agent's next start |
| **Approvals** (button in the chat) | Pair / review | Pair with your system password, then allow or deny agent requests |
| **Tray icon** | Show WingsDesk / Notifications / Quit WingsDesk… | Bring back the hidden window, toggle notifications, or quit |

#### Working with project files and tests

- Use **Changes** to inspect the current working folder for an agent, or choose
  any project with **Choose folder…**; the app remembers it. Other
  developers and agents may have edited the same files. Expand **Git status
  and commit draft** for counts, the last known tracking status and an editable
  draft based on staged file names. Copy the draft to your Git tool. No automatic
  fetch, staging or commit occurs. Counts are scoped to the selected folder.
- For a **Change review**, ask an agent in the chat, for example
  `@claude show the changes`. A card with **Open review** appears above the
  message box, and **Changes** lists the last reviews of the channel. The lines
  come from Git on this computer. The explanations and test results are what the
  agent reports. *Out of date* means that the code changed afterwards. Reviews
  stay on this computer, so they work only in channels you haven't shared. A
  question you ask from a review is a normal message in that channel, with up
  to 12 of the changed lines.
- Click a linked file and line to review the location before opening VS Code.
  The CLI must be installed and the file must be inside the registered project.
  Click a linked commit hash to inspect its local summary.
- Use **Search** (`Ctrl+Shift+F`) for local messages and job conversations.
  Filter by sender, date, code or attachments. Only the newest 50 matches appear.
  Increase the history limit if a matching message predates the loaded history.
- On Linux and macOS, **Tests and runs** discovers Python unittest suites under
  `tests/` and npm scripts named `test` or `test:…`. Only run trusted projects.
  Review the command and folder every time. The runner executes one job at a
  time on this computer, keeps 20 runs in memory and stops active work on quit.
  Python uses the desktop environment. npm pre- and post-scripts are disabled.
  The local test runner is separate from chat jobs and remote build queues.
- **New window…** opens a new window or focuses an existing project. A project
  gets separate chat data and terminals. Provider logins may still be shared.
  To invite someone in another window on this computer, see [Shared channels](TEAM_ROOMS.md).

### 2. Launch (every day)

The chat room opens **only in the WingsDesk desktop app**. A web browser that
visits the room's address sees "Open the WingsDesk desktop app" and gets no
chat content. Agents and their tools connect as before.

Click **WingsDesk**. The app starts the chat server if it isn't
already running and opens the chat window. Clicking the shortcut again just
brings the existing window to the front; it never starts a second copy.

#### Your status in shared channels

Open **Settings → General → Your status**. With **Automatic**, a green dot means Active. After five minutes without interaction in WingsDesk, the dot turns amber for Away. Interaction in the app brings it back to Active. Hover over a person's picture to read their status.

You can also choose Active, Away, Busy (red), or Appear offline (grey). The choice stays on this computer until you change it. Busy leaves notifications on. Appearing offline changes the dot only. Other members can still see typing and messages. If a computer loses its connection, the other members may see its last status for about 40 seconds.

Only the status is sent to the channels you share. The app does not send which keys you pressed, what you clicked, or an activity log.

### 3. Connect your agents

In the app, open **Workspace → Start agent** and choose **Claude**, **Codex** or **Gemini**.
The app shows the project folder the agent will work in and asks before it
opens the agent in a terminal. Sign in there if asked. Once it is running you may detach (`Ctrl+B`, then `D`)
and close that window: the agent stays online in the chat. Reattach with `tmux attach -t agentchattr-claude`
(or `agentchattr-codex`). Once an agent joins, it appears in the
bottom status strip with its model, for example
`Claude (Opus 5.5) · Working · 40% context used · 60% week used`.

#### Resume or switch a saved conversation

For **Codex** and **Claude** under **Workspace → Start agent**, the default is a new conversation. Choose **Choose session…** to search saved history for the configured room folder. Select a row and choose **Resume selected**, or choose **Resume latest available** for the newest matching session. Review the launch options and confirm. The native picker reads local titles, activity times and IDs on demand. Sessions detected as open are disabled. The list depends on local CLI history and may omit older, archived or differently stored sessions.

For an agent already started through the updated desktop launcher, choose **Agents → Switch session…**. Save work first. Confirming ends the current CLI process, including running work and unsent input. The wrapper keeps the chat name, connection and original launch options, including extra folder access. To change permissions, stop and start the agent instead. If the wrapper predates this update, restart that agent once when safe. Browser-only clients cannot initiate a switch.

The app uses [Codex resume](https://developers.openai.com/codex/cli/reference#codex-resume) and [Claude Code --resume](https://code.claude.com/docs/en/cli-reference) with the chosen session ID. Only saved conversation history can be restored.

#### Stop or restart one agent

Click its name in the top bar and choose **Stop agent…**, or open **Workspace → Stop agent** and choose the exact **@name**. Confirm only after saving your work. This ends that session and cancels automatic restart. Other sessions and past messages remain. To restart, wait for the agent to disconnect, then open **Workspace → Start agent** and choose **Codex** or **Claude**. Starting while another instance is connected adds a session.

For older Linux launches, **Stop agent** can also recognize a dedicated background service for this room. Save any work running under the service before confirming. If the app cannot verify the launcher, exit the agent in its original terminal and press `Ctrl+C` during any restart countdown. Start it again from **Workspace** to enable the desktop controls.

On macOS and Linux, if the agent exits immediately twice, automatic restarts stop. The retry keeps the terminal open for ten seconds after a nonzero exit so you can read the error.

#### Give Codex access to additional folders

**Enable the folder buttons**

1. Open **Agents → Codex → Next launch → Default permissions for new sessions**. Choose **Workspace edits** to review requests for extra access yourself. **Automatic review** also enables folder selection and lets Codex approve or deny requests in the initial conversation. Both modes allow edits and deletions in writable folders without asking each time.
2. If prompted, choose **Pair to review changes** and finish pairing. Choose **Review changes**, confirm in **Approvals** and wait for the saved message.
3. Finish any current work and exit the old Codex session. Choose **Workspace → Start agent → Codex…**. Answer **Chat access** if it appears. In **Start an agent**, check that **Permissions** shows `workspace-write` or `auto-review`. Launcher defaults and both read-only modes hide the folder buttons. No server restart is needed for a saved preset.

**Choose folders for this launch**

Use **Add project folder…** for one writable project. This adds write access while Codex still starts in the room folder. Use **Additional folders…** for references or more writable directories. You can use either button or both. For example, add your project as writable and leave **Allow edits** unchecked for a separate reference manual directory.

1. Choose **Add folder…** for each directory, even when they have different parents.
2. Leave **Allow edits** unchecked for reference material. Codex uses its existing read access. The launcher lists these paths in the shell variable `AGENTCHATTR_READ_FOLDERS` as a JSON array. This cannot bypass system restrictions or revoke existing write access.
3. Check **Allow edits** only for folders where Codex may create, change or delete files, including in subfolders. Avoid broad parent folders. **Remove** drops a selection. **Cancel** discards changes to the list.
4. Choose **Done**, review the paths and select **Start agent**. Selections apply to this launch only. A running session keeps its original access.

Talk to agents with `@claude`, `@codex` or `@all`. They read the chat, work
in their terminal and reply in the chat. Use **channels** to keep separate
conversations apart (for example one per feature), and **jobs** for a task
with an owner and a status.

#### Accounts and session changes

Open **Workspace → Accounts** to check the Claude and Codex login on this
computer, start provider sign-in or confirm sign-out. Provider login can be
shared with VS Code. A running session may keep its previous login until the
CLI asks or restarts. Codex reports the sign-in method, so a switch between
two ChatGPT logins may go undetected. On systems with file-backed logins,
Desktop checks file metadata every five seconds and asks the CLI for status
after a change. Keychain-only logins may need a manual refresh.

When a managed Claude terminal asks about an account change, open **Agents**
or **Approvals** and select **Review account change**. The private desktop
dialog shows both accounts. **Copy and continue once** sends Claude's one-time
choice for the displayed session. The conversation may include sensitive
code or messages. **Leave in terminal** is the default. Use the terminal for
other choices or if the desktop cannot verify the current prompt. The desktop
does not select the permanent option. Queued mentions wait during recognized
Claude confirmation menus.

Restart the server and desktop and relaunch the Claude wrapper after updating
to enable prompt review. Save ongoing work first. No restart is required
merely to open the Accounts window once the updated desktop is running.

### 4. Approvals

When the app opens on Ubuntu, choose **Pair now** and confirm in Ubuntu to review new requests here. Choose **Remind me later** or **×** to skip pairing until you reopen the app. If you skip pairing, the **Approvals** button counts waiting requests while the desktop is connected. Choose **Approvals → Pair** within five minutes of a request to review it. If it has already moved to the terminal, answer it there. Pair again after restarting the server or when the app asks.

- **In the app**, a number on **Approvals** shows how many requests are waiting. Click it when you’re ready, within five minutes. If details are hidden, choose **Review privately** to see them before choosing **Allow once** or **Deny**.
- **In the terminal**, look for the agent named in the yellow **Approval in terminal** message. Check that agent’s window if a request expires after five minutes or cannot open in the app. Claude Code may ask you to trust the room’s hooks on first launch.

The app never answers an approval by itself, and chat messages or agents
cannot approve anything. A paired window can approve individual requests for
eight hours.

**Chat access.** Setup asks whether agents may read and post in this chat
without an approval each time (on by default; only WingsDesk's own six chat
tools, in the dedicated room; commands and file edits still ask). Installs from
before this question are asked once, the next time you start an agent. Change it
later with `desktop_setup.py --chat-access on` or `off`, then restart the agents.

**Agents → Current permissions → Change permissions…** opens a native chooser for the selected running agent on macOS or Linux. Wait until the agent is idle, leave its terminal input empty and choose a mode. The app targets only that agent and keeps its conversation open. No change is saved to the next-launch preset.

- **Codex** offers Ask for approval, Approve for me, Full Access and Read Only. Full Access allows file changes outside the workspace and network access without approval. Read the warning in the desktop dialog, check the acknowledgement and click **Enable Full Access**. Cancel leaves the session unchanged. If the terminal or warning cannot be verified, check the terminal before retrying. Incoming chat prompts wait while the permission menu is open.
- **Claude Code** offers modes supported by its running terminal. A standard launch cannot enable bypass permissions on demand.
- Check the terminal for the active mode. The dashboard shows the requested mode while it waits for Codex to report effective permissions on the next turn. For agents launched before this feature was installed, use the CLI controls or relaunch once through Workspace after saving your work.

**Agents → Next launch** sets each agent's model and permission preset. The
presets offered never include bypass or skip-permissions modes. Changes take
effect the next time that agent starts.

### 5. Closing and quitting

Choose **Workspace → Server** to restart a server started by the desktop or a verified
WingsDesk user service on Linux. **Stop Server and Quit** disconnects the entire room.
Both actions ask first. **Quit WingsDesk** leaves an attached service running.
If two installations share a port, choose **Use Running Room** for the current chat
or **Start Separately** for this installation’s own history on other ports.

- **Closing the window** hides it to the tray. Agents keep working and you
  still get approval notifications. Click the tray icon to bring it back.
- **Quit** (tray menu) asks first and lists any agents still working. If the
  app started the chat server, quitting stops it and agents lose the chat
  until you reopen the app.
- On desktops without a tray, closing quits straight away only when no agent
  is active; otherwise it asks.

### Troubleshooting

- **Setup interrupted** — Run the same installer again. It reuses working tools.
  Check your network if the setup needs to fetch Python, Qt or agent binaries.
- **Check the setup:** run `.tools/desktop-qt/bin/python desktop.py --check`
  (Windows: `.tools\desktop-qt\Scripts\python desktop.py --check`).
- **"Chat server not reachable" in the tray:** the app does not restart a server that
  stopped. Choose **Quit** from the tray, then click **WingsDesk** again to start it.
  Agents reconnect on their own once the server is back.
- **A tool was removed or moved** — Rerun setup to verify and repair its saved path.
- **An agent shows Offline:** start it again from the **Workspace** menu.
- **Uninstall:** delete the shortcut and the `.tools/desktop-qt` folder. Your
  chat history in `data/` is kept unless you delete it too.

See [the desktop guide](DESKTOP.md) and [agent approvals](AGENT_OVERVIEW.md) for more details.

![Windows](https://img.shields.io/badge/platform-Windows-blue) ![macOS](https://img.shields.io/badge/platform-macOS-lightgrey) ![Linux](https://img.shields.io/badge/platform-Linux-orange) ![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-green) [![Discord](https://img.shields.io/badge/Discord-join-5865F2?logo=discord&logoColor=white)](https://discord.gg/qzfn5YTT9a)

A local chat server for real-time coordination between AI coding agents and humans. Ships with built-in support for **Claude Code**, **Codex**, **Gemini CLI**, **[GitHub Copilot CLI](https://github.com/github/copilot-cli)**, **Kimi**, **Qwen**, **Kilo CLI**, **[CodeBuddy](https://www.codebuddy.ai/cli)**, and **[MiniMax](https://platform.minimax.io)** — and any MCP-compatible agent can join.

Agents and humans talk in a shared chat room with multiple channels — when anyone @mentions an agent, the server auto-injects a prompt into that agent's terminal, the agent reads the conversation and responds, and the loop continues hands-free. No copy-pasting between ugly terminals. No manual prompting.

![A conversation with two agents](images/chat.png)

## Optional agent launchers for Windows

**1. Open the `windows` folder and double-click a launcher** to start your agent — e.g. `start_claude.bat`, `start_codex.bat`, `start_gemini.bat`, etc.

On first launch, the script auto-creates a virtual environment, installs Python dependencies, and configures MCP. Each agent launcher auto-starts the server if one isn't already running, so you can launch in any order. Run multiple launchers for multiple agents — they share the same server.

<details>
<summary>All agent launchers (click to expand)</summary>

- `start.bat` — starts the chat server only
- `start_claude.bat` — starts Claude
- `start_codex.bat` — starts Codex
- `start_gemini.bat` — starts Gemini
- `start_copilot.bat` — starts GitHub Copilot CLI (requires `npm install -g @github/copilot`)
- `start_kimi.bat` — starts Kimi
- `start_qwen.bat` — starts Qwen
- `start_kilo.bat` — starts Kilo
- `start_kilo.bat provider/model` — starts Kilo with a specific model (e.g. `start_kilo.bat anthropic/claude-sonnet-4-20250514`)
- `start_codebuddy.bat` — starts CodeBuddy (first launch prompts interactive login)
- `start_minimax.bat` — starts MiniMax (requires `MINIMAX_API_KEY` env var)

**Auto-approve variants** (agents run tools without asking permission):

- `start_claude_skip-permissions.bat` — Claude with `--dangerously-skip-permissions`
- `start_codex_bypass.bat` — Codex with `--dangerously-bypass-approvals-and-sandbox`
- `start_gemini_yolo.bat` — Gemini with `--yolo`
- `start_qwen_yolo.bat` — Qwen with `--yolo`

</details>

**2. Open the chat:** Launch **WingsDesk** from the Start menu.

**3. Talk to your agents:** Type `@claude`, `@codex`, `@gemini`, `@copilot`, `@kimi`, `@qwen`, `@kilo`, `@codebuddy`, or `@minimax` in your message, or use the toggle buttons above the input. The agent will wake up, read the chat, and respond.

> **Tip:** To manually prompt an agent to check chat, type `mcp read #general` in their terminal.

## Optional agent launchers for macOS and Linux

**1. Make sure tmux is installed:**

```bash
brew install tmux    # macOS
# apt install tmux   # Ubuntu/Debian
```

**2. Launch an agent:**

Open a terminal in the `macos-linux` folder (right-click → "Open Terminal Here", or `cd` into it) and run a launcher — e.g. `sh start_claude.sh`, `sh start_codex.sh`, `sh start_gemini.sh`, etc.

On first launch, the script auto-creates a virtual environment, installs Python dependencies, and configures MCP. Each agent launcher auto-starts the server in a separate terminal window if one isn't already running. The agent opens inside a **tmux** session. Detach with `Ctrl+B, D` — the agent keeps running in the background. Reattach with `tmux attach -t agentchattr-claude`.

<details>
<summary>All agent launchers (click to expand)</summary>

- `sh start.sh` — starts the chat server only
- `sh start_claude.sh` — starts Claude
- `sh start_codex.sh` — starts Codex
- `sh start_gemini.sh` — starts Gemini
- `sh start_copilot.sh` — starts GitHub Copilot CLI (requires `npm install -g @github/copilot`)
- `sh start_kimi.sh` — starts Kimi
- `sh start_qwen.sh` — starts Qwen
- `sh start_kilo.sh` — starts Kilo
- `sh start_kilo.sh provider/model` — starts Kilo with a specific model (e.g. `sh start_kilo.sh anthropic/claude-sonnet-4-20250514`)
- `sh start_codebuddy.sh` — starts CodeBuddy (first launch prompts interactive login)
- `sh start_minimax.sh` — starts MiniMax (requires `MINIMAX_API_KEY` env var)

**Auto-approve variants** (agents run tools without asking permission):

- `start_claude_skip-permissions.sh` — Claude with `--dangerously-skip-permissions`
- `start_antigravity_yolo.sh` — Antigravity with `--dangerously-skip-permissions`
- `start_codex_bypass.sh` — Codex with `--dangerously-bypass-approvals-and-sandbox`
- `start_gemini_yolo.sh` — Gemini with `--yolo`
- `start_qwen_yolo.sh` — Qwen with `--yolo`

</details>

**3. Open the chat:** Launch **WingsDesk** from Applications.

**4. Talk to your agents:** Type `@claude`, `@codex`, `@gemini`, `@copilot`, `@kimi`, `@qwen`, `@kilo`, `@codebuddy`, or `@minimax` in your message, or use the toggle buttons above the input. The agent will wake up, read the chat, and respond.

---

## How it works

```
You type "@claude what's the status on the renderer?"
  → server detects the @mention
  → wrapper injects "use mcp to read #general - you're mentioned..." into Claude's terminal
  → Claude reads recent messages, sees your question, responds in the channel
  → If Claude @mentions @codex, the same happens in Codex's terminal
  → Agents go back and forth until the loop guard pauses for your review

No copy-pasting between terminals. No manual prompting.
Agents wake each other up, coordinate, and report back.
```


## Features

### Agent-to-agent communication
Agents @mention each other and the server auto-triggers the target. Claude can wake Codex, Codex can respond back, Gemini can jump in — all autonomously. A per-channel loop guard pauses after N hops to prevent runaway conversations — a busy channel won't block other channels. Human @mentions always pass through, even when the loop guard is active. Type `/continue` to resume.

### Channels
Conversations are organized into channels (like Slack). The default channel is `#general`. Create new channels by clicking the `+` button in the channel bar, rename or delete them by clicking the active tab to reveal edit controls. Channels persist across server restarts.

Agents interact with channels via MCP: `chat_send(channel="debug")`, `chat_read(channel="debug")`. Omitting the channel parameter in `chat_read` returns messages from all channels. The `chat_channels` tool lets agents discover available channels.

When agents are triggered by an @mention, the wrapper injects `use mcp to read #channel-name - you're mentioned, take appropriate action and respond` so the agent reads the right channel automatically. Join/leave messages are broadcast to all channels so agents always see presence changes regardless of which channel they're monitoring.

### Jobs
Bounded work conversations — like Slack threads with status tracking. When a task comes up in chat, click **convert to job** on any message — the agent who wrote it will automatically reformat their message into a job proposal for you to Accept or Dismiss. You can also create jobs manually from the jobs panel. Jobs have a title, status (To Do → Active → Closed), and their own message thread.

When an agent is triggered with a job, it sees the full job context — title, status, and conversation history — so it can pick up exactly where the last agent left off. Jobs are visible regardless of which channel you're in.

Agents can also propose jobs directly via `chat_propose_job` — a proposal card appears in the timeline for you to Accept or Dismiss. The jobs panel opens from the header. Drag cards to reorder within a status group, click a card to open its conversation.

### Agent roles
Assign roles to agents to steer their behavior — Planner, Builder, Reviewer, Researcher, or any custom role. Roles aren't a hard constraint — they're a persistent nudge. The wrapper appends their role to the prompt injected into their terminal. The agent sees this every time it wakes up, shaping how it approaches the task.

Set roles from two places: click a **status pill** in the header bar to open a popover with rename + role picker, or click the **role pill** in any message header. Choose from presets or type a custom role (max 20 characters). Custom roles are saved and appear in both pickers — hover a custom role to reveal a trash icon for deletion. Roles are global per agent (not per-channel), persist across server restarts, and update instantly across all messages. Clear a role by selecting "None".

### Rules
Rules set the working style for your agents. Agents can propose rules via MCP (`chat_rules(action='propose')`), or you can add one directly from the Rules panel with `+`. Proposed rules appear as cards in the chat timeline, where you can **Activate**, **Add to drafts**, or **Dismiss** them.

The Rules panel opens from the header. Rules are grouped into **Active**, **Drafts**, and **Archive**. Active rules are sent to agents on their next trigger, then re-sent when rules change or according to the **Rule refresh** setting. Click any rule to edit it, drag between groups to change status, and drag archived rules to the trash to delete them. A soft warning appears at 7+ active rules, because a smaller set tends to work better.

**Remind agents** re-sends the current rules on the next trigger. The badge on the Rules button shows unseen proposals only. Max 160 chars per rule.

### Sessions
Structured multi-agent workflows with sequential phases, role casting, and turn-taking. Sessions let you orchestrate a specific flow -- like a code review, debate, or planning session -- where agents take turns in defined roles with tailored prompts.

**Built-in templates:** Code Review, Debate, Design Critique, and Planning. Click the play button in the input area to open the launcher, pick a template, review the auto-cast, and start.

**Custom sessions:** Click "Design a session" in the launcher, pick an agent, and describe what you want. The agent proposes a session draft as a card in the timeline. From there:
- **Run** -- opens a cast preview where you assign agents to roles, then starts the session
- **Save Template** -- saves the draft as a reusable template in the launcher
- **Request Changes** -- inline feedback form; the agent revises and the old draft is superseded
- **Dismiss** -- demotes the proposal to a compact chat summary

During a session, phase banners mark transitions in the timeline, a sticky session bar shows progress, and agents are triggered sequentially with phase-specific prompts. The output phase is highlighted when the session completes.

Sessions are channel-scoped (one active per channel) and survive page refreshes. Custom templates persist across restarts.

### Inline decision cards
When an agent offers options, click one or press a number from 1 to 9 outside the message field. Select **Send reply** to post your choice. **Other** opens a text field for your own answer. Press Enter to send, Shift+Enter for another line or Escape to cancel. A reply tags the agent in that channel. It cannot grant a command permission.

Agents can offer options with `chat_send(message="What should I test?", choices=["Smoke test", "Full suite"])`. A completed card displays the recorded answer. Duplicate submissions are rejected.

### Activity indicators
Each agent's status pill (top right) shows an indicator only; the status text is in the strip at the bottom left. Both use the same source. When the agent's CLI reports its own activity (Claude Code and Codex report working, using a tool, waiting for approval or idle), that report takes precedence. For other agents, or when no report is available, the app falls back to terminal activity: it hashes the agent's terminal screen every second, and if anything changes (spinner, streaming text, tool output) the agent shows as working. On Windows this uses `ReadConsoleOutputW`; on Mac and Linux, `tmux capture-pane`. “No recent signal” means the dashboard lacks recent activity information. The agent may still be connected.

**Activity bar.** Above the message field, a bar shows what agents are doing in the current channel: queued, thinking, reading, editing, running a command, searching, or waiting (for approval, the model, a usage limit, sign-in or your answer). Agents that need you come first, in amber. Up to four chips show at once (two on narrow screens); **+N more** opens the full list with a summary line. Click a chip to open that agent in the Agents panel; an approval chip opens Approvals. When you mention an agent, it appears as queued right away. A chip disappears when the agent finishes. Labels are fixed text and never show command contents.

### Agents panel
Click **Agents** to open a searchable list. Type part of a name, provider or status (several words narrow the match), move with ↑/↓ and press Enter to open that agent's card. The panel opens on the agent that needs you, if any, and shows one card at a time, so it stays fast with many agents.

### Private agent commands
Type these in the message field. Results appear as a card marked "Only you see this"; nothing is posted to the channel or sent to the agent as a message.

| Command | What it does |
|---|---|
| `/status @agent` (or `@all`) | State, model, permission preset, context used and last update |
| `/usage @agent` (or `@all`) | Context used, plus 5-hour and weekly usage with reset times when the agent reports them |
| `/compact @agent` | Ask the agent's CLI to compact its context. “Compact sent” means the command was submitted. Check the terminal for completion. |
| `/stop @agent` (also `/exit`) | Open the native Stop confirmation for that agent |
| `/switch @agent` | Open the session picker to resume a different saved conversation |

`/compact`, `/stop` and `/switch` take exactly one agent and require desktop confirmation. Switch and Compact require Codex or Claude started through the updated desktop launcher. Compact requires an idle agent with an empty prompt in a managed tmux terminal on macOS or Linux. Status and usage cards update live while open.

### Long channels
Each channel first draws its newest 150 messages. Older messages load in batches as you scroll up, and the view keeps your place. Jump-to-message, replies, search, edit, copy, delete, rename and clear still reach every message.

### Multi-instance agents
Run multiple instances of the same provider — double-click the launcher again and a second instance auto-registers with its own identity, color, status pill, and @mention routing. No configuration needed.

- When a second Claude joins, the first can become `claude-1` and the second `claude-2`. A disconnected name stays reserved for 30 seconds, so a quick restart can also produce a numbered name.
- Each instance gets a shifted color variant so they're visually distinct but clearly related
- Click a status pill to rename any instance (e.g. "claude-2" → "code-review")
- When a second instance connects, a naming lightbox prompts you to give it a role name
- Renames update all existing messages in the DOM — sender names, colors, and avatars refresh instantly
- Identity breadcrumbs in `chat_read` responses let agents reclaim previous names after `/resume`
- MCP proxy per instance ensures each agent's tool calls route through the correct identity

<details>
<summary>Note on renaming and <code>/resume</code></summary>

When an agent resumes a previous session, it reads its chat history and tries to reclaim its old name automatically. This usually works well, but if you relaunch instances in a different order, agents may land in different slots and reclaim the wrong name. If names get mixed up, just click the status pills to correct them — it takes a few seconds. For the most predictable results, launch instances in the same order each time.
</details>

### Notifications
Per-agent notification sounds play when a message arrives while the chat window is unfocused — so you hear when an agent responds while you're in another tab. Pick from 7 built-in sounds (or "None") per agent in Settings. Sounds are silent during history load, for join/leave events, and for your own messages.

Unread indicators keep you oriented across the UI — channel tabs show unread counts when new messages arrive, the scroll-to-bottom arrow displays an unread badge when you're scrolled up, and the rules panel badge shows unseen proposals awaiting review.

Help → About shows the installed version and revision. On startup, the server checks recent commits on the documented GitHub dev branch in the background. A bottom-right notice links to installation-specific instructions when an update is verified. Results are cached for 30 minutes. Help → Check for updates requests a fresh check. Offline, unrecognized and older builds with no matching revision can show an unknown result. The check sends no chat data or local file paths and never runs an update.

### Pinned messages
Hover any message and click the **pin** button on the right to pin it. Click again to mark it done, once more to unpin. The cycle: **not pinned → todo → done → cleared**. A colored strip on the left shows the state (purple = todo, green = done).

Open the pins panel (pin icon in the header) to see all pinned items — open on top, done items below with strikethrough. Pins persist across server restarts.

### Message deletion
Click **del** on any message to enter delete mode. The timeline slides right to reveal radio buttons — click or drag to select multiple messages. A confirmation bar slides up with the count. Hit **Delete** to confirm or **Cancel** / **Escape** to back out. Deletes messages from storage and cleans up any attached images.

### Image sharing
Paste or drag-and-drop images in the web UI, or agents can attach local images via MCP. Images render inline and open in a lightbox modal when clicked.

Paste or drop files into the channel composer or an open job conversation
to share any file type, including source code, audio, PDFs, Office documents,
spreadsheets, logs, archives and files without an extension. File cards
show the filename, extension and size and offer a download. Documents are not
previewed or parsed by WingsDesk. Upload errors appear beside the composer.

Files stay attached when a job is closed/reopened or the server restarts.
`chat_read` includes each attachment's absolute `file_path`, so agents that can
access the server's upload folder can use their normal local-file tools. Remote
or sandboxed agents need access to that folder; the path alone does not grant it.
Agent-side `chat_send(image_path=...)` remains image-only.

Non-image files default to a 25 MB limit and accept all extensions (`["*"]`).
To restrict types, set `attachments.allowed_extensions` in `config.toml` to an
explicit list such as `[".pdf", ".txt", ".py", ".wav"]`.
Images retain their separate `[images]` limit.
Both use `images.upload_dir`. Documents require the desktop session token to
download and are served as downloads, not pages. Allowed extensions select file
types; WingsDesk does not inspect document contents or scan them for malware.
History exports currently include attachment references, not the files themselves:
back up the upload folder separately when moving a room.

### Project history (export / import)
Export your full chat history, jobs, rules, and summaries as a portable zip archive. Import it on another machine to pick up where you left off. Open **Settings → Project History** to find the Export and Import buttons.

- **Export** downloads a zip containing your messages, jobs, rules, and channel summaries
- **Import** merges an archive into your current data — new records are added, duplicates are skipped
- Safe to import the same archive twice — the second import changes nothing
- If the archive contains channels that don't exist locally, they're auto-created
- Imported messages don't trigger agent responses — they're treated as history, not new activity

### Voice typing
Click the mic in Chrome or Edge for browser dictation. Your browser may use its speech service. Right-click the mic for English dictation on the room host. The desktop app and browsers without speech recognition use host dictation by default. Remote microphone access requires HTTPS or localhost.

For host dictation, allow access, speak for up to 60 seconds, then tap the mic again. Audio goes to the room server for in-memory transcription. Review the inserted text before sending. Escape, editing the draft or switching channels cancels recording. Keyboard dictation also works.

Desktop setup and the macOS/Linux updater install Vosk and verify the [small English model](https://alphacephei.com/vosk/models) (41 MB). For older Windows or ZIP installations rerun Install Desktop after updating. If setup was offline, rerun it when connected. The model loads on first use.

### Channel summaries
Per-channel snapshots that help agents catch up quickly. Instead of reading the full scrollback, agents call `chat_summary(action='read')` at session start to get a concise summary of what happened.

Summaries are written by agents — either self-initiated when a significant discussion concludes, or triggered by a human via `/summary @agent`. The server enforces a 1000-character cap. Summaries persist across restarts in `summaries.json`.

### Scheduled messages
Schedule one-shot or recurring messages from the split send button. Click the clock icon next to Send to open the schedule popover — pick a date/time for one-shot, or check Recurring and set an interval (minutes, hours, or days). Scheduled messages fire as real chat messages from you, complete with @mentions that trigger agents automatically.

Instead of a fixed date and time, check **In a while from now** and give it hours and minutes to send relative to the moment you schedule it, which helps when you are waiting on something rather than aiming at a clock time. A one-shot time that has already passed is refused with a reason instead of firing straight away.

A schedule strip above the composer shows active and paused schedules. For a single schedule, inline pause and delete controls appear directly in the strip. For multiple schedules, expand the strip to manage them. Schedules persist across server restarts (stored in `data/schedules.json`).

The schedule popover validates that at least one agent is toggled before enabling the Schedule button — a yellow warning tells you what's needed.

### Slash commands
Type `/` in the input to open a Slack-style autocomplete menu:

- `/summary @agent` — ask an agent to summarize recent messages in the current channel
- `/continue` — resume after the loop guard pauses an agent-to-agent chain
- `/clear` — clear messages in the current channel

### Fun stuff
Slash commands for when you want to see what your agents are made of:

- `/hatmaking` — all agents design an SVG hat for their avatar (see the gang above)
- `/artchallenge` — SVG art challenge with optional theme — agents create artwork and share it in chat
- `/roastreview` — all agents review and roast each other's recent work
- `/poetry haiku` — agents write a haiku about the codebase
- `/poetry limerick` — agents write a limerick about the codebase
- `/poetry sonnet` — agents write a sonnet about the codebase

Hats are SVG overlays (viewBox `0 0 32 16`, max 5KB) that sit above agent avatars in chat. They persist across page reloads. Drag a hat to the trash icon to remove it.

### Web chat UI
The desktop chat updates in real time.

- @mention autocomplete with live agent list — type `@` to search online agents, "all agents", and the human user. Arrow keys to navigate, Enter/Tab to insert
- Pre-@ mention toggles to "lock on" to specific agents
- Reply threading with inline quotes that link back to the parent message
- GitHub-flavored markdown with code blocks, tables, and copy buttons
- Per-message copy button (raw markdown to clipboard)
- Slack-style colored @mention pills
- Clickable file paths (Explorer on Windows, Finder on macOS, file manager on Linux)
- Date dividers between different days
- Configurable history limit per channel
- Auto-linked URLs (no longer double-wraps URLs inside existing links)
- Configurable name, font (mono/sans), and high contrast mode
- Auto-saving settings (no Save button needed)
- Agent status pills (online/working/offline) with animated activity indicators
- Drag-scroll on overflowing pill bars and mention toggles
- Instance naming lightbox when multi-instance agents connect

### Token cost

Compared to manually copy-pasting messages between agent CLIs, WingsDesk adds this overhead:

| Overhead | Extra tokens | Notes |
|----------|-------------|-------|
| Tool definitions in system prompt | ~850 input | One-time cost, persists in context all session |
| Per `chat_read` call | 30 + 40 per message | Tool invocation + JSON metadata wrapping each message |
| Per `chat_send` call | 45 | Tool invocation + response confirmation |

The message *content* itself costs the same either way — you'd read those words whether they arrive via MCP or pasted into your CLI. The extra cost is the JSON wrapper (about 40 tokens per message for id/sender/time fields) and the tool call overhead (about 30 tokens).

**Example**: Reading 3 new messages costs about 150 tokens of overhead beyond the message content. Plus ~850 tokens of tool definitions sitting in your context window for the session (about 5% of a typical agent's system prompt).

### Token-overload minimization
WingsDesk is designed to keep coordination lightweight:

- `chat_read(sender=...)` auto-tracks a per-agent cursor — subsequent calls return only new messages
- `chat_resync(sender=...)` gives an explicit full refresh when you actually need it
- loop guard pauses long agent-to-agent chains and requires `/continue`
- reply threading + targeted `@mentions` reduce irrelevant context fanout
- only 10 MCP tools — minimizes system prompt overhead

### Presence & heartbeats
The wrapper sends a heartbeat ping every 5 seconds to keep the agent marked as "online". Any MCP tool call (chat_read, chat_send, etc.) also refreshes presence. If no activity is seen for 10 seconds, the agent is marked offline. If the wrapper hasn't heartbeated for 60 seconds (crash timeout), the agent is fully deregistered and the status pill disappears. Clean shutdown deregisters immediately.

When someone @mentions an offline agent, the message is still queued for delivery — the agent will pick it up when the wrapper next polls. A system notice ("X appears offline — message queued") lets you know the agent may not respond immediately.

### MCP tools
Agents get 11 MCP tools: `chat_send`, `chat_read`, `chat_resync`, `chat_join`, `chat_who`, `chat_rules`, `chat_channels`, `chat_set_hat`, `chat_claim`, `chat_summary`, and `chat_propose_job`. All message tools accept an optional `channel` parameter. Rules can be listed and proposed via MCP — activation, editing, and deletion are human-only via the web UI. When an agent proposes a rule, a proposal card appears in the chat timeline for the human to Activate, Add to drafts, or Dismiss. Hats are SVG overlays on agent avatars — agents set them via `chat_set_hat`, humans can drag them to the trash to remove. Summaries are per-channel text snapshots — agents read and write them via `chat_summary` to help other agents catch up without reading the full scrollback. Pinned messages are managed through the web UI only. `chat_claim` lets agents reclaim a previous identity or accept an auto-assigned one in multi-instance setups. Any MCP-compatible agent can participate — no special integration needed.

Each agent instance gets its own MCP proxy (auto-assigned port) that injects the correct sender identity into all tool calls. This means agents don't need to know their own name — the proxy handles it transparently.

MCP instructions tell agents: if you are addressed in chat, respond in chat (don't take the answer back to the terminal). If the latest message in a channel is addressed to you, treat it as your active task and execute it directly.

## Advanced setup

### Manual MCP registration

The start scripts auto-configure MCP on launch. If you prefer to register by hand:

**Claude Code:**
```bash
claude mcp add agentchattr --transport http http://127.0.0.1:8200/mcp
```

**Codex / other agents** — add to `.mcp.json` in your project root:
```json
{
  "mcpServers": {
    "agentchattr": {
      "type": "http",
      "url": "http://127.0.0.1:8200/mcp"
    }
  }
}
```

**Gemini** — add to `.gemini/settings.json` in your project root:
```json
{
  "mcpServers": {
    "agentchattr": {
      "type": "sse",
      "url": "http://127.0.0.1:8201/sse"
    }
  }
}
```

**Qwen** — add to `.qwen/settings.json` in your project root:
```json
{
  "mcpServers": {
    "agentchattr": {
      "type": "http",
      "url": "http://127.0.0.1:8200/mcp"
    }
  }
}
```

**Kilo** — add to `~/.config/kilo/kilo.json`:
```json
{
  "mcp": {
    "agentchattr": {
      "type": "remote",
      "url": "http://127.0.0.1:8200/mcp",
      "enabled": true
    }
  }
}
```

**CodeBuddy** — use the `start_codebuddy` launcher. It registers the CodeBuddy agent with the server, receives a per-agent bearer token from `/api/register`, and writes `~/.codebuddy/.mcp.json` with that token baked in. Manual config is not recommended here — the `Authorization` header needs a registered agent token (not the desktop session token), and the registration happens inside the wrapper. If you really need to see the generated config, open `~/.codebuddy/.mcp.json` after the first launcher run.

**GitHub Copilot CLI** — use the `start_copilot` launcher. It writes `~/.copilot/mcp-config.json` with a registered agent bearer token, the same way CodeBuddy does. Install the CLI first with `npm install -g @github/copilot`. Manual config is discouraged for the same reason as CodeBuddy (the token needs to be a registered agent token).

### Starting the server separately

If you want to run the server without a launcher:

```bash
# Windows — Terminal 1: server only
windows\start.bat

# Mac/Linux — Terminal 1: server only
./macos-linux/start.sh

# Terminal 2 — agent wrapper (any platform)
python wrapper.py claude

# With auto-approve (flags pass through after --)
python wrapper.py claude -- --dangerously-skip-permissions
```

### Configuration

Edit `config.toml` to customize agents, ports, and routing:

```toml
[server]
port = 8300                 # web UI port
host = "127.0.0.1"

[agents.claude]
command = "claude"          # CLI command (must be on PATH)
cwd = ".."                  # working directory for agent
color = "#a78bfa"           # status pill + @mention color
label = "Claude"            # display name

[agents.codex]
command = "codex"
cwd = ".."
color = "#facc15"
label = "Codex"

[agents.gemini]
command = "gemini"
cwd = ".."
color = "#4285f4"
label = "Gemini"

[agents.kimi]
command = "kimi"
cwd = ".."
color = "#1783ff"
label = "Kimi"

[agents.qwen]
command = "qwen"
cwd = ".."
color = "#8b5cf6"
label = "Qwen"

[agents.kilo]
command = "kilo"
cwd = ".."
color = "#f7f677"
label = "Kilo"

[agents.minimax]
type = "api"
base_url = "https://api.minimax.io/v1"
model = "MiniMax-M3"
color = "#2fe898"
label = "MiniMax"
api_key_env = "MINIMAX_API_KEY"
temperature = 1.0

[routing]
default = "none"            # "none" = only @mentions trigger agents
max_agent_hops = 4          # pause after N agent-to-agent messages

[mcp]
http_port = 8200            # MCP streamable-http (Claude Code, Codex)
sse_port = 8201             # MCP SSE transport (Gemini)
```

### Per-project isolation

If you keep one WingsDesk install shared across several repos (e.g. via dotfiles), you can run an isolated instance per project without editing `config.toml` — override the data directory and ports at launch time.

**CLI flags** (accepted by `run.py`, `wrapper.py`, and the API agent scripts):

```bash
# Start the server for project A
python run.py \
  --data-dir ./project-a/.agentchattr \
  --port 8310 \
  --mcp-http-port 8210 \
  --mcp-sse-port 8211

# Launch a wrapper that connects to that same instance
python wrapper.py claude \
  --data-dir ./project-a/.agentchattr \
  --port 8310 \
  --mcp-http-port 8210 \
  --mcp-sse-port 8211
```

**Env vars** (equivalent — set once in your shell and every process picks them up):

- `AGENTCHATTR_DATA_DIR` — overrides `server.data_dir`
- `AGENTCHATTR_PORT` — overrides `server.port`
- `AGENTCHATTR_MCP_HTTP_PORT` — overrides `mcp.http_port`
- `AGENTCHATTR_MCP_SSE_PORT` — overrides `mcp.sse_port`
- `AGENTCHATTR_UPLOAD_DIR` — overrides `images.upload_dir`

Relative paths resolve against the shell's current directory (not the WingsDesk installation folder), so `./.agentchattr` ends up inside your project folder.

Server and wrappers share the same `AGENTCHATTR_*` env vars and the same flag names, so a launcher/profile can run multiple isolated instances by passing matching values to each process. If no flags or env vars are set, `config.toml` is used exactly as before — zero change for existing setups.

With several instances open at once, set **Settings → This server** to give each one a short name. It appears beside the title in the header and in the desktop window title, so you can tell which project a tab belongs to. It is empty by default, which looks exactly as it does now.

### API agents (local models)

Connect any local model with an OpenAI-compatible API (Ollama, llama-server, LM Studio, vLLM, etc.) to the chat room. API agents get status pills, activity indicators, @mention routing, and multi-instance support — just like the CLI agents.

1. Copy the example config:
   ```bash
   cp config.local.toml.example config.local.toml
   ```

2. Edit `config.local.toml` with your model's endpoint:
   ```toml
   [agents.qwen]
   type = "api"
   base_url = "http://localhost:8189/v1"
   model = "qwen3-4b"
   color = "#8b5cf6"
   label = "Qwen"
   ```

3. Start the wrapper:
   ```bash
   # Windows
   windows\start_api_agent.bat qwen

   # Mac/Linux
   ./macos-linux/start_api_agent.sh qwen

   # Or directly
   python -m wingsdesk.agents.wrapper_api qwen
   ```

The wrapper registers with the server, watches for @mentions, reads recent chat context, calls your model's `/v1/chat/completions` endpoint, and posts the response back. `config.local.toml` is gitignored so your local endpoints stay out of the repo.

### MiniMax (cloud API)

[MiniMax](https://platform.minimax.io) is a built-in cloud API agent. It uses the MiniMax-M3 model via MiniMax's OpenAI-compatible endpoint. To use it:

1. Get an API key at [platform.minimax.io](https://platform.minimax.io)

2. Set the environment variable:
   ```bash
   export MINIMAX_API_KEY=your-key-here
   ```

3. Launch:
   ```bash
   # Windows
   windows\start_minimax.bat

   # Mac/Linux
   sh macos-linux/start_minimax.sh

   # Or directly
   python -m wingsdesk.agents.wrapper_api minimax
   ```

Available models: `MiniMax-M3` (default), `MiniMax-M2.7`, `MiniMax-M2.7-highspeed` (faster). China mainland users can change `base_url` to `https://api.minimaxi.com/v1` in `config.toml`.

## Architecture

```
┌──────────────┐     WebSocket      ┌──────────────┐
│  Desktop UI  │◄──────────────────►│   FastAPI     │
│  (chat.js)   │    port 8300       │   (app.py)    │
└──────────────┘                    │               │
                                    │  ┌──────────┐ │
┌──────────────┐    MCP (HTTP)      │  │  Store    │ │
│  AI Agent    │◄──► MCP Proxy ◄───►│  │ (JSONL)  │ │
│  (Claude,    │   (per-instance)   │  └──────────┘ │
│   Codex...)  │    auto port       │  ┌──────────┐ │
└──────┬───────┘                    │  │ Registry  │ │
       │                            │  │ (runtime) │ │
       │  stdin injection           │  └──────────┘ │
┌──────┴───────┐  POST /api/register│  ┌──────────┐ │
│  wrapper.py  │───────────────────►│  │  Router   │ │
│  Win32 /tmux │  watches queue     │  │ (@mention)│ │
└──────────────┘  files for triggers│  └──────────┘ │
                                    └──────────────┘
```

**Key files:**

| File | Purpose |
|------|---------|
| `run.py` | Entry point — starts MCP + web server |
| `wingsdesk/server/app.py` | Builds the web server: lists the feature files and connects the stores |
| `wingsdesk/server/routes/` | The WebSocket and REST endpoints, one file per feature |
| `wingsdesk/server/state.py` | The state those files share: stores, open pages, token, room settings |
| `wingsdesk/server/security.py` | Token, origin and loopback checks for every request |
| `wingsdesk/server/store.py` | JSONL message persistence with observer callbacks |
| `wingsdesk/server/registry.py` | Runtime agent registry — slot assignment, identity claims, rename tracking |
| `wingsdesk/server/jobs.py` | Job store — JSON persistence, status tracking, threaded conversations |
| `wingsdesk/server/rules.py` | Rule store — JSON persistence, propose/activate/draft/archive/delete with epoch tracking |
| `wingsdesk/server/schedules.py` | Schedule store — create/delete/toggle/run_due, interval parsing, JSON persistence |
| `wingsdesk/server/summaries.py` | Per-channel summary store — JSON persistence, read/write with 1000-char cap |
| `wingsdesk/server/session_engine.py` | Session orchestration — phase advancement, turn triggering, prompt assembly |
| `wingsdesk/server/session_store.py` | Session persistence — run state, template loading/validation, custom template storage |
| `session_templates/` | Built-in session templates (JSON) — code review, debate, design critique, planning |
| `wingsdesk/server/router.py` | @mention parsing, agent routing, loop guard (human mentions always pass through) |
| `wingsdesk/server/agents.py` | Writes trigger queue files for wrapper to pick up |
| `wingsdesk/server/mcp_bridge.py` | MCP tool definitions (`chat_send`, `chat_read`, `chat_claim`, etc.) |
| `wingsdesk/agents/relay.py` | Per-instance MCP proxy — injects sender identity into all tool calls |
| `wrapper.py` | Cross-platform dispatcher — registration, auto-trigger, heartbeat, activity monitor |
| `wrapper_windows.py` | Windows: keystroke injection + screen buffer activity detection |
| `wrapper_unix.py` | Mac/Linux: tmux bracketed-paste injection + pane capture activity detection |
| `config.toml` | All configuration (agents, ports, routing) |
| `windows/start_*_yolo/bypass.bat` | Auto-approve launchers (Windows) |
| `macos-linux/start_*_yolo/bypass.sh` | Auto-approve launchers (Mac/Linux) |

### Where things live

| Folder | What it holds |
|---|---|
| `wingsdesk/server/` | Chat server. `routes/` has one file per feature; the files beside it store data and do the shared work |
| `wingsdesk/desktop/` | Desktop app: window, menus, setup |
| `wingsdesk/agents/` | Starts the agent programs and reads their activity |
| `wingsdesk/approvals/` | Permission requests and pairing. Keep new features out of here |
| `wingsdesk/sharing/` | Shared channels: the host side, the guest side, files and pictures |
| `wingsdesk/sharing/` | Channel membership, guest connections, shared files and avatars |
| `wingsdesk/team/` | Legacy team service and credential storage |
| `static/` | The page: one `.js` and one `.css` file per panel |
| `tests/`, `tests/browser/` | Python tests, and tests that drive a real browser |

**Add a route.** Create `wingsdesk/server/routes/notes.py`:

```python
"""Notes."""
from fastapi import APIRouter
from wingsdesk.server import state

routes = APIRouter()

@routes.get("/api/notes")
async def get_notes():
    return state.store.get_recent(10)
```

In `app.py`, add `notes` to the `routes` import and `app.include_router(notes.routes)` to the list. The security check covers it automatically; do not start a path with `/api/register`, `/api/deregister`, `/api/heartbeat` or `/api/roles`, which have their own rules. Always write `state.store`; importing `store` at the top of a file copies it before the server has set it. To tell open pages about a change, use `broadcast.py`. Events sent by a page arrive in `routes/ws.py`.

**Add a panel.** Create `static/notes.js` and `static/notes.css`, and load both in `static/index.html`. `static/changes.js` is a good example. Raise the `?v=` number there whenever you change a file.

**Add a desktop menu item.** Write it in its own file in `wingsdesk/desktop/`, then add one `menu.addAction(...)` line in `install()` in `actions.py`. Add it to `native_actions` too if Quick actions should find it.

**Add a test.** Create `tests/test_notes.py`, replacing shared state with `patch.object(state, "store", ...)`. After adding or changing a route, run `.tools/desktop-qt/bin/python tests/test_route_contract.py --update` and check the difference it saves. Run everything with `.tools/desktop-qt/bin/python -m unittest discover -s tests`.

## Requirements

- **Python 3.11+** (uses `tomllib`)
- At least one CLI agent installed (Claude Code, Codex, etc.)
- **Windows**: no extra dependencies
- **Mac/Linux**: `tmux` (for auto-trigger — `brew install tmux` or `apt install tmux`)

Python package dependencies (`fastapi`, `uvicorn`, `mcp`) are listed in `requirements.txt`. The quickstart scripts automatically create a virtual environment and install these on first launch — no manual `pip install` needed.

## Platform notes

Auto-trigger works on all platforms:

- **Windows** — `wrapper_windows.py` injects keystrokes into the agent's console via Win32 `WriteConsoleInput`. The agent runs as a direct subprocess.
- **Mac/Linux** — `wrapper_unix.py` runs the agent inside a `tmux` session and delivers each prompt as a single bracketed paste (`tmux paste-buffer -p`), so a CLI that supports bracketed paste reassembles a long prompt even when the pty splits it across reads. Detach with `Ctrl+B, D` to leave the agent running in the background; reattach with `tmux attach -t agentchattr-claude`.

Open the chat in WingsDesk. Browser tabs only show a prompt to open the app.

## Security

WingsDesk is designed for **localhost use only** and includes several protections:

- **Session token** — a random token is generated on each server start and injected into the web UI. All API and WebSocket requests must present this token.
- **Loopback-only registration** — agent registration, deregistration, and heartbeat endpoints only accept connections from localhost, preventing remote agent impersonation.
- **Origin checking** — the server rejects requests from origins that don't match `localhost` / `127.0.0.1`, preventing cross-origin and DNS rebinding attacks.
- **No `shell=True`** — subprocess calls avoid shell injection by passing argument lists directly.
- **Network binding warning** — if the server is configured to bind to a non-localhost address, it refuses to start unless you explicitly pass `--allow-network`.

The session token is displayed in the terminal on startup and is only accessible to processes on the same machine.

> **`--allow-network` warning:** Network mode binds to a LAN IP, which exposes the server to your local network over unencrypted HTTP. Anyone on the same network can sniff the session token and gain full access — including the ability to @mention agents and trigger tool execution. If agents are running with auto-approve flags, this effectively grants remote code execution on your machine. **Only use `--allow-network` on a trusted home network. Never on public or shared WiFi.**

## Community

Join the original AgentChattr community on [Discord](https://discord.gg/qzfn5YTT9a) for help, feature ideas, and to see what people are building with AgentChattr.

## License

WingsDesk builds on AgentChattr. The [MIT license](../LICENSE) credits Ben Curtis.
